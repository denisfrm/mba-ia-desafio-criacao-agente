"""Liga a API ao Runner do ADK."""

import asyncio
import logging
from contextlib import aclosing
from dataclasses import dataclass, field
from weakref import WeakValueDictionary

from google.adk.apps import App
from google.adk.events.event import Event
from google.adk.runners import Runner
from google.adk.sessions.base_session_service import BaseSessionService
from google.genai import types

from aurora.condominio import Condominio

registro = logging.getLogger(__name__)

NOME_DO_APP = "aurora"
USUARIO = "morador"
# Nome da chamada com que o ADK registra, nos eventos, um pedido de confirmação.
PEDIDO_DE_CONFIRMACAO = "adk_request_confirmation"
LIMITE_DO_TURNO = 90  # segundos


class SessaoInexistente(Exception):
    pass


class ConfirmacaoNaoPendente(Exception):
    pass


class ModeloIndisponivel(Exception):
    """O modelo falhou e nenhuma ação do turno foi gravada."""


@dataclass(frozen=True)
class Confirmacao:
    id: str
    acao: str
    detalhes: dict
    chamada_id: str  # a chamada de tool que ficou esperando


@dataclass(frozen=True)
class Resposta:
    texto: str
    pendentes: list[Confirmacao] = field(default_factory=list)


def pendentes(eventos: list[Event]) -> list[Confirmacao]:
    """Pedidos de confirmação que o morador ainda não respondeu.

    Os eventos são a única fonte. `detalhes` é o que a tool registrou, não o texto do modelo.
    """
    respondidas = {
        resposta.id
        for evento in eventos
        if evento.author == "user"
        for resposta in evento.get_function_responses()
    }
    return [
        Confirmacao(
            id=chamada.id,
            acao=chamada.args["originalFunctionCall"]["name"],
            detalhes=chamada.args["toolConfirmation"]["payload"],
            chamada_id=chamada.args["originalFunctionCall"]["id"],
        )
        for evento in eventos
        for chamada in evento.get_function_calls()
        if chamada.name == PEDIDO_DE_CONFIRMACAO and chamada.id not in respondidas
    ]


def _texto_final(eventos: list[Event]) -> str:
    textos = [
        parte.text
        for evento in eventos
        if evento.is_final_response() and evento.content
        for parte in evento.content.parts or []
        if parte.text and not parte.thought
    ]
    return "\n".join(textos).strip()


async def apagar_sessoes(sessoes: BaseSessionService) -> None:
    existentes = await sessoes.list_sessions(app_name=NOME_DO_APP, user_id=USUARIO)
    for sessao in existentes.sessions:
        await sessoes.delete_session(app_name=NOME_DO_APP, user_id=USUARIO, session_id=sessao.id)


class Assistente:
    def __init__(self, app: App, sessoes: BaseSessionService, condominio: Condominio):
        self._condominio = condominio
        self._sessoes = sessoes
        self._runner = Runner(app=app, session_service=sessoes)
        self._travas: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    async def criar_sessao(self, apartamento: str) -> str:
        sessao = await self._sessoes.create_session(
            app_name=NOME_DO_APP, user_id=USUARIO, state={"apartamento": apartamento}
        )
        return sessao.id

    async def eventos(self, session_id: str) -> list[Event]:
        sessao = await self._sessoes.get_session(
            app_name=NOME_DO_APP, user_id=USUARIO, session_id=session_id
        )
        if sessao is None:
            raise SessaoInexistente
        return sessao.events

    async def enviar(self, session_id: str, texto: str) -> Resposta:
        async with self._trava(session_id):
            antes = await self.eventos(session_id)
            # Só parte de texto: o que o morador escreve nunca vira resposta de confirmação.
            return await self._executar(session_id, antes, types.Part(text=texto))

    async def confirmar(self, session_id: str, id: str, confirmado: bool) -> Resposta:
        async with self._trava(session_id):
            antes = await self.eventos(session_id)
            # O ADK aceita em silêncio uma confirmação repetida; quem recusa é esta checagem.
            pedido = next((p for p in pendentes(antes) if p.id == id), None)
            if pedido is None:
                raise ConfirmacaoNaoPendente
            resposta = types.FunctionResponse(
                id=id, name=PEDIDO_DE_CONFIRMACAO, response={"confirmed": confirmado}
            )
            parte = types.Part(function_response=resposta)
            return await self._executar(session_id, antes, parte, pedido)

    def _trava(self, session_id: str) -> asyncio.Lock:
        """Um turno por vez em cada sessão."""
        return self._travas.setdefault(session_id, asyncio.Lock())

    async def _executar(
        self,
        session_id: str,
        antes: list[Event],
        parte: types.Part,
        pedido: Confirmacao | None = None,
    ) -> Resposta:
        texto = await self._conversar(session_id, parte)
        eventos = await self.eventos(session_id)
        abertas = pendentes(eventos)
        ja_abertas = {p.id for p in pendentes(antes)}
        parou_esperando = any(p.id not in ja_abertas for p in abertas)
        if not texto:
            novos = eventos[len(antes) :]
            texto = self._relato_do_sistema(session_id, novos, pedido, parou_esperando)
            # Sem texto só é normal quando o turno parou esperando uma confirmação nova.
            if not texto and not parou_esperando:
                raise ModeloIndisponivel
        return Resposta(texto, abertas)

    async def _conversar(self, session_id: str, parte: types.Part) -> str:
        """Roda o turno. Devolve vazio quando o modelo falha ou não escreve nada."""
        novos: list[Event] = []
        turno = self._runner.run_async(
            user_id=USUARIO,
            session_id=session_id,
            new_message=types.Content(role="user", parts=[parte]),
        )
        try:
            # As tools são síncronas: o limite nunca corta uma gravação pela metade.
            async with asyncio.timeout(LIMITE_DO_TURNO), aclosing(turno):
                async for evento in turno:
                    novos.append(evento)
        except Exception:
            registro.exception("O turno da sessão %s falhou.", session_id)
            return ""
        if erro := next((e for e in novos if e.error_code), None):
            registro.error("O modelo falhou: %s %s", erro.error_code, erro.error_message)
            return ""
        return _texto_final(novos)

    def _relato_do_sistema(
        self,
        session_id: str,
        novos: list[Event],
        pedido: Confirmacao | None,
        parou_esperando: bool,
    ) -> str:
        """Conta o que o turno fez quando o modelo não contou."""
        do_turno = [c.id for evento in novos for c in evento.get_function_calls()]
        respondida = [pedido.chamada_id] if pedido else []
        # O banco do condomínio diz o que foi gravado, mesmo se o evento da tool se perdeu.
        acoes = self._condominio.acoes_gravadas(session_id, respondida + do_turno)
        # Só com recusas, um turno sem resposta do modelo é uma falha dele, e não um relato.
        relatar = respondida + (do_turno if parou_esperando else [])
        motivos = [
            f"Um pedido não foi executado. {resposta.response['motivo']}"
            for evento in novos
            for resposta in evento.get_function_responses()
            if resposta.id in relatar and "motivo" in (resposta.response or {})
        ]
        return " ".join([*map(self._descrever, acoes), *motivos])

    def _descrever(self, acao: dict) -> str:
        if acao["status"] == "autorizado":
            return f"Entrada de {acao['nome']} autorizada para {acao['data']}."
        area = self._condominio.buscar_area(acao["area"]).nome
        verbo = {"reservado": "confirmada", "cancelado": "cancelada"}[acao["status"]]
        return f"Reserva {verbo}: {area} em {acao['data']}, código {acao['codigo']}."

    async def encerrar(self) -> None:
        await self._runner.close()
