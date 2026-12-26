"""Contrato HTTP do assistente e rotas de verificação."""

from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from google.adk.models.base_llm import BaseLlm
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from pydantic import BaseModel, StrictBool

from aurora.agentes import criar_app
from aurora.assistente import (
    Assistente,
    ConfirmacaoNaoPendente,
    Resposta,
    SessaoInexistente,
)
from aurora.condominio import Condominio
from aurora.config import Config
from aurora.regulamento import Regulamento


class NovaSessao(BaseModel):
    apartamento: str


class Mensagem(BaseModel):
    texto: str


class RespostaDeConfirmacao(BaseModel):
    id: str
    confirmado: StrictBool


def _corpo(resposta: Resposta) -> dict:
    return {
        "resposta": resposta.texto,
        "confirmacoes_pendentes": [asdict(p) for p in resposta.pendentes],
    }


def criar_api(config: Config, modelo: BaseLlm | None = None) -> FastAPI:
    condominio = Condominio(config.armazenamento / "condominio.db", config.dados)
    regulamento = Regulamento(config.dados / "regulamento.md")
    sessoes = SqliteSessionService(str(config.armazenamento / "sessoes.db"))
    assistente = Assistente(criar_app(condominio, regulamento, modelo or config.modelo), sessoes)

    @asynccontextmanager
    async def ciclo(_: FastAPI):
        yield
        await assistente.encerrar()

    api = FastAPI(title="Assistente do Residencial Aurora", lifespan=ciclo)

    @api.exception_handler(SessaoInexistente)
    async def sessao_inexistente(_: Request, __: SessaoInexistente):
        return JSONResponse({"detail": "Sessão não encontrada."}, status_code=404)

    @api.exception_handler(ConfirmacaoNaoPendente)
    async def confirmacao_nao_pendente(_: Request, __: ConfirmacaoNaoPendente):
        detalhe = "Não existe confirmação pendente com esse id nesta sessão."
        return JSONResponse({"detail": detalhe}, status_code=409)

    def exigir_apartamento(apartamento: str) -> str:
        if not condominio.apartamento_existe(apartamento):
            raise HTTPException(404, "Apartamento não encontrado.")
        return apartamento

    @api.post("/sessoes", status_code=201)
    async def criar_sessao(corpo: NovaSessao):
        return {"session_id": await assistente.criar_sessao(exigir_apartamento(corpo.apartamento))}

    @api.post("/sessoes/{session_id}/mensagens")
    async def enviar_mensagem(session_id: str, corpo: Mensagem):
        return _corpo(await assistente.enviar(session_id, corpo.texto))

    @api.post("/sessoes/{session_id}/confirmacoes")
    async def responder_confirmacao(session_id: str, corpo: RespostaDeConfirmacao):
        return _corpo(await assistente.confirmar(session_id, corpo.id, corpo.confirmado))

    @api.get("/sessoes/{session_id}/eventos")
    async def listar_eventos(session_id: str):
        eventos = await assistente.eventos(session_id)
        return [evento.model_dump(mode="json", exclude_none=True) for evento in eventos]

    @api.get("/apartamentos/{apartamento}/reservas")
    async def listar_reservas(apartamento: str = Depends(exigir_apartamento)):
        return condominio.reservas(apartamento)

    @api.get("/apartamentos/{apartamento}/visitantes")
    async def listar_visitantes(apartamento: str = Depends(exigir_apartamento)):
        return condominio.visitantes(apartamento)

    return api
