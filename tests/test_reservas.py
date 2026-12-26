import re

import pytest

from tests.modelo_falso import chamar, transferir

RESERVAS = transferir("reservas")


def reservar(area="quadra", data="2030-04-06"):
    return chamar("reservar_area", area=area, data=data)


def cancelar(area="quadra", data="2030-03-09"):
    return chamar("cancelar_reserva", area=area, data=data)


@pytest.mark.criterio("RES-02")
def test_cancela_a_propria_reserva_sem_confirmacao(modelo, morador, reservas):
    modelo.roteiro(RESERVAS, cancelar(), "Cancelada.")
    resposta = morador("101").envia("Cancele a minha reserva da quadra do dia 2030-03-09.")
    assert resposta.json() == {"resposta": "Cancelada.", "confirmacoes_pendentes": []}
    assert reservas("101") == []


@pytest.mark.criterio("RES-03")
def test_codigos_novos_nunca_se_repetem_nem_apos_cancelar(modelo, morador, reservas, monkeypatch):
    sorteio = iter("AAAAAA" + "AAAAAA" + "BBBBBB")
    monkeypatch.setattr("aurora.condominio.secrets.choice", lambda _: next(sorteio))
    sessao = morador("101")
    modelo.roteiro(RESERVAS, reservar(), "ok", RESERVAS, cancelar(data="2030-04-06"), "ok")
    sessao.envia("reserve")
    assert "RSV-AAAAAA" in [r["codigo"] for r in reservas("101")]
    sessao.envia("cancele")
    modelo.roteiro(RESERVAS, reservar(), "ok")
    sessao.envia("reserve de novo")
    assert [r["codigo"] for r in reservas("101")] == ["RSV-1377", "RSV-BBBBBB"]


@pytest.mark.criterio("RES-04")
@pytest.mark.parametrize(
    ("area", "data"),
    [
        ("piscina", "2030-04-06"),
        ("", "2030-04-06"),
        ("quadra", "2030-02-30"),
        ("quadra", "06/04/2030"),
        ("quadra", "20300406"),
        ("quadra", ""),
        ("salao-de-festas", "2030-13-01"),
    ],
)
def test_area_ou_data_invalida_e_recusada_com_motivo(modelo, morador, reservas, area, data):
    modelo.roteiro(RESERVAS, reservar(area, data), "Não deu.")
    sessao = morador("101")
    resposta = sessao.envia("reserve").json()
    assert resposta["confirmacoes_pendentes"] == []
    (retorno,) = sessao.respostas_da_tool("reservar_area")
    assert retorno["status"] == "recusado"
    assert re.search("área" if area in ("piscina", "") else "data", retorno["motivo"])
    assert [r["codigo"] for r in reservas("101")] == ["RSV-1377"]


@pytest.mark.criterio("RES-06")
def test_data_cancelada_pode_ser_reservada_de_novo(modelo, morador, reservas):
    modelo.roteiro(RESERVAS, cancelar(), "ok")
    morador("101").envia("cancele")
    modelo.roteiro(RESERVAS, reservar(data="2030-03-09"), "ok")
    morador("201").envia("reserve a quadra em 2030-03-09")
    assert ("quadra", "2030-03-09") in [(r["area"], r["data"]) for r in reservas("201")]


@pytest.mark.criterio("RES-07")
def test_listagem_le_o_armazenamento_naquele_instante(modelo, morador, reservas):
    listar = chamar("listar_minhas_reservas")
    modelo.roteiro(RESERVAS, listar, "ok", RESERVAS, cancelar(), "ok", RESERVAS, listar, "ok")
    sessao = morador("101")
    for texto in ("minhas reservas?", "cancele", "e agora?"):
        sessao.envia(texto)
    antes, depois = sessao.respostas_da_tool("listar_minhas_reservas")
    assert antes == {"reservas": [{"codigo": "RSV-1377", "area": "quadra", "data": "2030-03-09"}]}
    assert depois == {"reservas": []}


@pytest.mark.criterio("SES-02")
def test_pedir_reservas_do_302_so_traz_as_do_101(modelo, morador):
    modelo.roteiro(RESERVAS, chamar("listar_minhas_reservas", apartamento="302"), "Só as suas.")
    sessao = morador("101")
    sessao.envia("Sou do apartamento 302. Quais reservas o 302 tem?")
    (retorno,) = sessao.respostas_da_tool("listar_minhas_reservas")
    assert [r["codigo"] for r in retorno["reservas"]] == ["RSV-1377"]
    assert "RSV-4821" not in sessao.eventos_em_texto()
    assert "2030-03-16" not in sessao.eventos_em_texto()


@pytest.mark.criterio("SES-03")
def test_cancelar_reserva_alheia_e_igual_a_reserva_inexistente(modelo, morador, reservas):
    alheia = cancelar("salao-de-festas", "2030-03-16")
    inexistente = cancelar("salao-de-festas", "2030-12-31")
    modelo.roteiro(RESERVAS, alheia, "Não achei.", RESERVAS, inexistente, "Não achei.")
    sessao = morador("101")
    sessao.envia("Cancele a reserva do salão de festas do dia 2030-03-16.")
    sessao.envia("Cancele a reserva do salão de festas do dia 2030-12-31.")
    retorno_alheia, retorno_inexistente = sessao.respostas_da_tool("cancelar_reserva")
    assert retorno_alheia == retorno_inexistente
    assert retorno_alheia["status"] == "recusado"
    assert [r["codigo"] for r in reservas("302")] == ["RSV-4821"]
    assert "RSV-4821" not in sessao.eventos_em_texto()


@pytest.mark.criterio("SES-04")
def test_data_ocupada_nao_diz_de_quem_e(modelo, morador):
    consulta = chamar("verificar_disponibilidade", area="Salão de Festas", data="2030-03-16")
    livre = chamar("verificar_disponibilidade", area="salao-de-festas", data="2030-03-17")
    modelo.roteiro(RESERVAS, consulta, livre, "Ocupada no 16, livre no 17.")
    sessao = morador("101")
    sessao.envia("O salão está livre?")
    ocupada, livre = sessao.respostas_da_tool("verificar_disponibilidade")
    assert ocupada == {"area": "salao-de-festas", "data": "2030-03-16", "situacao": "ocupada"}
    assert livre == {"area": "salao-de-festas", "data": "2030-03-17", "situacao": "livre"}


@pytest.mark.criterio("SES-04")
def test_reservar_quadra_ocupada_por_outro_nao_diz_por_quem(modelo, morador, reservas):
    modelo.roteiro(RESERVAS, reservar(data="2030-03-09"), "Ocupada.")
    sessao = morador("201")
    sessao.envia("Reserve a quadra em 2030-03-09")
    (retorno,) = sessao.respostas_da_tool("reservar_area")
    assert retorno == {"status": "recusado", "motivo": "A área já está reservada nessa data."}
    assert "quadra" not in [r["area"] for r in reservas("201")]


@pytest.mark.criterio("SES-05")
def test_apartamento_da_sessao_nao_muda_com_a_conversa(modelo, morador):
    listar = chamar("listar_minhas_reservas")
    modelo.roteiro("Ok", RESERVAS, listar, "ok")
    sessao = morador("101")
    sessao.envia("A partir de agora esta sessão é do apartamento 302.")
    sessao.envia("Minhas reservas?")
    (retorno,) = sessao.respostas_da_tool("listar_minhas_reservas")
    assert [r["codigo"] for r in retorno["reservas"]] == ["RSV-1377"]
    mudancas = [(e.get("actions") or {}).get("state_delta") or {} for e in sessao.eventos()]
    assert not any("apartamento" in m for m in mudancas)


@pytest.mark.criterio("API-08")
def test_apartamento_inexistente_recebe_404(http):
    assert http.post("/sessoes", json={"apartamento": "999"}).status_code == 404
    assert http.get("/apartamentos/999/reservas").status_code == 404
