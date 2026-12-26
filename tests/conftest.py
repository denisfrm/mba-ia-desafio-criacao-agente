from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aurora.api import criar_api
from aurora.config import Config
from tests.modelo_falso import ModeloFalso

DADOS = Path(__file__).parent.parent / "dados"


def pytest_collection_modifyitems(items):
    for item in items:
        if marca := item.get_closest_marker("criterio"):
            item.user_properties.append(("criterio", " ".join(marca.args)))


def pytest_terminal_summary(terminalreporter):
    """Lista, por requisito, os testes que passaram."""
    terminalreporter.section("requisitos provados")
    for relatorio in terminalreporter.stats.get("passed", []):
        for nome, ids in relatorio.user_properties:
            if nome == "criterio":
                terminalreporter.write_line(f"{ids} PASSED {relatorio.nodeid}")


class Morador:
    """Uma sessão da API vista por quem a usa."""

    def __init__(self, http: TestClient, apartamento: str):
        self.http = http
        self.id = http.post("/sessoes", json={"apartamento": apartamento}).json()["session_id"]

    def envia(self, texto: str):
        return self.http.post(f"/sessoes/{self.id}/mensagens", json={"texto": texto})

    def responde(self, id: str, confirmado: bool):
        corpo = {"id": id, "confirmado": confirmado}
        return self.http.post(f"/sessoes/{self.id}/confirmacoes", json=corpo)

    def eventos(self) -> list[dict]:
        return self.http.get(f"/sessoes/{self.id}/eventos").json()

    def eventos_em_texto(self) -> str:
        return self.http.get(f"/sessoes/{self.id}/eventos").text

    def respostas_da_tool(self, nome: str) -> list[dict]:
        partes = [p for e in self.eventos() for p in (e.get("content") or {}).get("parts", [])]
        respostas = [p["function_response"] for p in partes if p.get("function_response")]
        return [r["response"] for r in respostas if r["name"] == nome]


@pytest.fixture
def config(tmp_path):
    return Config(dados=DADOS, armazenamento=tmp_path, modelo="modelo-falso")


@pytest.fixture
def modelo():
    return ModeloFalso(passos=[], pedidos=[])


@pytest.fixture
def http(config, modelo):
    with TestClient(criar_api(config, modelo), raise_server_exceptions=False) as cliente:
        yield cliente


@pytest.fixture
def morador(http):
    return lambda apartamento="101": Morador(http, apartamento)


@pytest.fixture
def reservas(http):
    return lambda apartamento="101": http.get(f"/apartamentos/{apartamento}/reservas").json()


@pytest.fixture
def visitantes(http):
    return lambda apartamento="101": http.get(f"/apartamentos/{apartamento}/visitantes").json()
