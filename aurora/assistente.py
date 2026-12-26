"""Liga a API ao Runner do ADK."""

from dataclasses import dataclass, field

from google.adk.apps import App
from google.adk.events.event import Event
from google.adk.runners import Runner
from google.adk.sessions.base_session_service import BaseSessionService
from google.genai import types

USUARIO = "morador"


class SessaoInexistente(Exception):
    pass


@dataclass(frozen=True)
class Resposta:
    texto: str
    pendentes: list = field(default_factory=list)


def _texto_final(eventos: list[Event]) -> str:
    textos = [
        parte.text
        for evento in eventos
        if evento.is_final_response() and evento.content
        for parte in evento.content.parts or []
        if parte.text and not parte.thought
    ]
    return "\n".join(textos).strip()


class Assistente:
    def __init__(self, app: App, sessoes: BaseSessionService):
        self._app = app
        self._sessoes = sessoes
        self._runner = Runner(app=app, session_service=sessoes)

    async def criar_sessao(self, apartamento: str) -> str:
        sessao = await self._sessoes.create_session(
            app_name=self._app.name, user_id=USUARIO, state={"apartamento": apartamento}
        )
        return sessao.id

    async def eventos(self, session_id: str) -> list[Event]:
        sessao = await self._sessoes.get_session(
            app_name=self._app.name, user_id=USUARIO, session_id=session_id
        )
        if sessao is None:
            raise SessaoInexistente
        return sessao.events

    async def enviar(self, session_id: str, texto: str) -> Resposta:
        await self.eventos(session_id)
        mensagem = types.Content(role="user", parts=[types.Part(text=texto)])
        return await self._executar(session_id, mensagem)

    async def _executar(self, session_id: str, mensagem: types.Content) -> Resposta:
        novos = [
            evento
            async for evento in self._runner.run_async(
                user_id=USUARIO, session_id=session_id, new_message=mensagem
            )
        ]
        return Resposta(_texto_final(novos))

    async def encerrar(self) -> None:
        await self._runner.close()
