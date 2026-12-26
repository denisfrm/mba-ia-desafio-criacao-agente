import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from aurora.api import criar_api
from aurora.condominio import Condominio, DataOcupada, Origem
from aurora.restaurar import restaurar
from tests.conftest import Morador
from tests.modelo_falso import chamar, transferir

RESERVAS = transferir("reservas")
SALAO = chamar("reservar_area", area="salao-de-festas", data="2030-05-11")
QUADRA = chamar("reservar_area", area="quadra", data="2030-04-06")


@pytest.fixture
def subir(config, modelo):
    """Sobe a API do zero sobre os mesmos arquivos, como um reinício."""
    return lambda: TestClient(criar_api(config, modelo))


def estado(http):
    return {
        f"{n}/{tipo}": http.get(f"/apartamentos/{n}/{tipo}").json()
        for n in ("101", "201", "302")
        for tipo in ("reservas", "visitantes")
    }


@pytest.mark.criterio("PERS-01", "PERS-02", "PERS-04")
def test_reinicio_preserva_eventos_e_dados_e_a_conversa_continua(modelo, subir):
    cancelar = chamar("cancelar_reserva", area="quadra", data="2030-03-09")
    with subir() as http:
        sessao = Morador(http, "101")
        modelo.roteiro(RESERVAS, QUADRA, "ok", RESERVAS, cancelar, "ok")
        sessao.envia("reserve a quadra")
        sessao.envia("cancele a de março")
        eventos, dados = sessao.eventos(), estado(http)
    assert [r["data"] for r in dados["101/reservas"]] == ["2030-04-06"]
    with subir() as http:
        sessao.http = http
        assert sessao.eventos() == eventos
        assert estado(http) == dados
        modelo.roteiro("Olá de novo")
        assert sessao.envia("oi").status_code == 200
        assert sessao.eventos()[: len(eventos)] == eventos
        assert len(sessao.eventos()) == len(eventos) + 2


@pytest.mark.criterio("CONF-10")
def test_pendencia_aprovada_depois_do_reinicio_executa_uma_vez(modelo, subir):
    with subir() as http:
        sessao = Morador(http, "101")
        modelo.roteiro(RESERVAS, SALAO)
        (pendente,) = sessao.envia("reserve o salão").json()["confirmacoes_pendentes"]
    with subir() as http:
        sessao.http = http
        modelo.roteiro("Reservado.")
        assert sessao.responde(pendente["id"], True).json() == {
            "resposta": "Reservado.",
            "confirmacoes_pendentes": [],
        }
        assert sessao.responde(pendente["id"], True).status_code == 409
        datas = [r["data"] for r in estado(http)["101/reservas"] if r["area"] != "quadra"]
        assert datas == ["2030-05-11"]


@pytest.mark.criterio("PERS-03")
def test_restaurar_volta_aos_dados_iniciais_e_apaga_as_sessoes(modelo, config, subir):
    with subir() as http:
        inicial = estado(http)
        sessao = Morador(http, "101")
        modelo.roteiro(RESERVAS, QUADRA, "ok")
        sessao.envia("reserve a quadra")
        assert estado(http) != inicial
        # Com a API no ar, como o avaliador pode fazer.
        asyncio.run(restaurar(config))
        assert estado(http) == inicial
        assert http.get(f"/sessoes/{sessao.id}/eventos").status_code == 404


@pytest.mark.criterio("PERS-03")
def test_restaurar_funciona_antes_da_primeira_subida(config, subir):
    asyncio.run(restaurar(config))
    with subir() as http:
        assert [r["codigo"] for r in estado(http)["101/reservas"]] == ["RSV-1377"]


@pytest.mark.criterio("EXCL-01")
def test_so_uma_de_vinte_gravacoes_simultaneas_vence(config):
    condominio = Condominio(config.armazenamento / "condominio.db", config.dados)
    largada = Barrier(20)

    def disputar(i: int) -> str:
        largada.wait()
        try:
            origem = Origem("sessao", str(i))
            return condominio.reservar("101", "salao-de-festas", "2030-05-11", origem)["status"]
        except DataOcupada:
            return "ocupada"

    with ThreadPoolExecutor(20) as executor:
        resultados = list(executor.map(disputar, range(20)))
    assert sorted(resultados) == ["ocupada"] * 19 + ["reservado"]


@pytest.mark.criterio("EXCL-01")
def test_o_proprio_banco_recusa_a_segunda_reserva_ativa(config):
    Condominio(config.armazenamento / "condominio.db", config.dados)
    db = sqlite3.connect(config.armazenamento / "condominio.db")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO reservas (codigo, apartamento, area, data)"
            " VALUES ('X', '101', 'salao-de-festas', '2030-03-16')"
        )
    db.close()


@pytest.mark.criterio("EXCL-02", "EXCL-03")
def test_duas_aprovacoes_simultaneas_gravam_uma_reserva(modelo, http):
    disputa = [Morador(http, "101"), Morador(http, "201")]
    ids = []
    for sessao in disputa:
        modelo.roteiro(RESERVAS, SALAO)
        (pendente,) = sessao.envia("reserve o salão").json()["confirmacoes_pendentes"]
        ids.append(pendente["id"])
    modelo.roteiro("ok", "ok")
    with ThreadPoolExecutor(2) as executor:
        aprovacoes = list(executor.map(lambda s, id: s.responde(id, True), disputa, ids))
    assert [a.status_code for a in aprovacoes] == [200, 200]
    somadas = estado(http)["101/reservas"] + estado(http)["201/reservas"]
    assert [r["data"] for r in somadas if r["area"] == "salao-de-festas"] == ["2030-05-11"]
    retornos = [s.respostas_da_tool("reservar_area")[-1] for s in disputa]
    perdedor = next(r for r in retornos if r["status"] == "recusado")
    assert perdedor == {"status": "recusado", "motivo": "A área já está reservada nessa data."}
    assert sorted(r["status"] for r in retornos) == ["recusado", "reservado"]
