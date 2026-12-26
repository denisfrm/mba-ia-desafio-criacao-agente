"""Liga a API ao Runner do ADK."""

import asyncio
from dataclasses import dataclass, field
from weakref import WeakValueDictionary

from google.adk.apps import App
from google.adk.events.event import Event
from google.adk.runners import Runner
from google.adk.sessions.base_session_service import BaseSessionService
from google.genai import types

NOME_DO_APP = "aurora"
USUARIO = "morador"
# Nome da chamada com que o ADK registra, nos eventos, um pedido de confirmação.
PEDIDO_DE_CONFIRMACAO = "adk_request_confirmation"


class SessaoInexistente(Exception):
    pass


class ConfirmacaoNaoPendente(Exception):
    pass


@dataclass(frozen=True)
class Confirmacao:
    id: str
    acao: str
    detalhes: dict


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
    def __init__(self, app: App, sessoes: BaseSessionService):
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
            await self.eventos(session_id)
            # Só parte de texto: o que o morador escreve nunca vira resposta de confirmação.
            return await self._executar(session_id, types.Part(text=texto))

    async def confirmar(self, session_id: str, id: str, confirmado: bool) -> Resposta:
        async with self._trava(session_id):
            # O ADK aceita em silêncio uma confirmação repetida; quem recusa é esta checagem.
            if id not in {p.id for p in pendentes(await self.eventos(session_id))}:
                raise ConfirmacaoNaoPendente
            resposta = types.FunctionResponse(
                id=id, name=PEDIDO_DE_CONFIRMACAO, response={"confirmed": confirmado}
            )
            return await self._executar(session_id, types.Part(function_response=resposta))

    def _trava(self, session_id: str) -> asyncio.Lock:
        """Um turno por vez em cada sessão."""
        return self._travas.setdefault(session_id, asyncio.Lock())

    async def _executar(self, session_id: str, parte: types.Part) -> Resposta:
        mensagem = types.Content(role="user", parts=[parte])
        novos = [
            evento
            async for evento in self._runner.run_async(
                user_id=USUARIO, session_id=session_id, new_message=mensagem
            )
        ]
        return Resposta(_texto_final(novos), pendentes(await self.eventos(session_id)))

    async def encerrar(self) -> None:
        await self._runner.close()
