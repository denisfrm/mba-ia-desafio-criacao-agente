"""Modelo roteirizado: cada passo é a próxima resposta do "Gemini", na ordem em que é chamado."""

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types


def chamar(tool: str, **argumentos) -> types.Part:
    return types.Part(function_call=types.FunctionCall(name=tool, args=argumentos))


def transferir(agente: str) -> types.Part:
    return chamar("transfer_to_agent", agent_name=agente)


class ModeloFalso(BaseLlm):
    model: str = "modelo-falso"
    passos: list = []
    pedidos: list = []

    def roteiro(self, *passos) -> None:
        assert not self.passos, f"passos que o teste anterior não consumiu: {self.passos}"
        self.passos.extend(passos)

    async def generate_content_async(self, llm_request, stream=False):
        self.pedidos.append(llm_request)
        passo = self.passos.pop(0)
        if isinstance(passo, Exception):
            raise passo
        if callable(passo):
            passo = await passo()
        if isinstance(passo, LlmResponse):
            yield passo
            return
        partes = passo if isinstance(passo, list) else [passo]
        # Cópia: o ADK grava o id da chamada na própria parte, e cada chamada tem o seu.
        partes = [types.Part(text=p) if isinstance(p, str) else p.model_copy() for p in partes]
        for parte in partes:
            if parte.function_call:
                parte.function_call = parte.function_call.model_copy()
        yield LlmResponse(content=types.Content(role="model", parts=partes))
