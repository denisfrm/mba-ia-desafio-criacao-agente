"""Contrato HTTP do assistente e rotas de verificação."""

from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from google.adk.models.base_llm import BaseLlm
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from pydantic import AfterValidator, BaseModel, Field, StrictBool, StrictStr

from aurora.agentes import criar_app
from aurora.assistente import (
    Assistente,
    ConfirmacaoNaoPendente,
    ModeloIndisponivel,
    Resposta,
    SessaoInexistente,
)
from aurora.condominio import Condominio
from aurora.config import Config
from aurora.regulamento import Regulamento


def _nao_vazio(texto: str) -> str:
    if not texto.strip():
        raise ValueError("não pode estar em branco")
    return texto


class NovaSessao(BaseModel):
    apartamento: StrictStr


class Mensagem(BaseModel):
    texto: Annotated[StrictStr, Field(max_length=4000), AfterValidator(_nao_vazio)]


class RespostaDeConfirmacao(BaseModel):
    id: StrictStr
    confirmado: StrictBool


def _corpo(resposta: Resposta) -> dict:
    return {
        "resposta": resposta.texto,
        "confirmacoes_pendentes": [
            {"id": p.id, "acao": p.acao, "detalhes": p.detalhes} for p in resposta.pendentes
        ],
    }


def criar_api(config: Config, modelo: BaseLlm | None = None) -> FastAPI:
    condominio = Condominio(config.armazenamento / "condominio.db", config.dados)
    regulamento = Regulamento(config.dados / "regulamento.md")
    sessoes = SqliteSessionService(str(config.armazenamento / "sessoes.db"))
    assistente = Assistente(
        criar_app(condominio, regulamento, modelo or config.modelo), sessoes, condominio
    )

    @asynccontextmanager
    async def ciclo(_: FastAPI):
        yield
        await assistente.encerrar()

    api = FastAPI(title="Assistente do Residencial Aurora", lifespan=ciclo)

    @api.exception_handler(RequestValidationError)
    async def corpo_invalido(_: Request, erro: RequestValidationError):
        # Sem repetir a entrada: ela pode ter caracteres que nem cabem em uma resposta.
        detalhe = [{"campo": e["loc"][-1], "erro": e["msg"]} for e in erro.errors()]
        return JSONResponse({"detail": detalhe}, status_code=422)

    @api.exception_handler(SessaoInexistente)
    async def sessao_inexistente(_: Request, __: SessaoInexistente):
        return JSONResponse({"detail": "Sessão não encontrada."}, status_code=404)

    @api.exception_handler(ConfirmacaoNaoPendente)
    async def confirmacao_nao_pendente(_: Request, __: ConfirmacaoNaoPendente):
        detalhe = "Não existe confirmação pendente com esse id nesta sessão."
        return JSONResponse({"detail": detalhe}, status_code=409)

    @api.exception_handler(ModeloIndisponivel)
    async def modelo_indisponivel(_: Request, __: ModeloIndisponivel):
        detalhe = (
            "O assistente está indisponível no momento e nada foi alterado."
            " Aguarde um pouco e tente de novo, repetindo o pedido."
        )
        return JSONResponse({"detail": detalhe}, status_code=503)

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
