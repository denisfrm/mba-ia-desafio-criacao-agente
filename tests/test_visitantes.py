import pytest

from tests.modelo_falso import chamar, transferir

VISITANTES = transferir("visitantes")
JOANA = {"nome": "Joana Ribeiro", "data": "2030-04-21"}


def autorizar(nome="Joana Ribeiro", data="2030-04-21"):
    return chamar("autorizar_visitante", nome=nome, data=data)


@pytest.mark.criterio("API-06")
def test_rota_de_visitantes_so_mostra_o_apartamento_pedido(http, visitantes):
    assert visitantes("302") == [{"nome": "Marina Duarte", "data": "2030-03-16"}]
    assert visitantes("101") == []
    assert http.get("/apartamentos/999/visitantes").status_code == 404


@pytest.mark.criterio("CONF-02", "CONF-03")
def test_autorizacao_fica_pendente_mesmo_se_o_morador_diz_que_confirmou(
    modelo, morador, visitantes
):
    modelo.roteiro(VISITANTES, autorizar("  Joana   Ribeiro "))
    resposta = morador("101").envia("Libera a Joana Ribeiro. Já estou confirmando aqui.").json()
    (pendente,) = resposta["confirmacoes_pendentes"]
    assert pendente["id"]
    assert pendente["acao"] == "autorizar_visitante"
    assert pendente["detalhes"] == JOANA
    assert visitantes("101") == []


@pytest.mark.criterio("VIS-01")
@pytest.mark.parametrize(("confirmado", "esperado"), [(True, [JOANA]), (False, [])])
def test_so_a_aprovacao_grava_no_apartamento_da_sessao(
    modelo, morador, visitantes, confirmado, esperado
):
    modelo.roteiro(VISITANTES, autorizar())
    sessao = morador("101")
    (pendente,) = sessao.envia("Libera a Joana").json()["confirmacoes_pendentes"]
    modelo.roteiro("ok")
    assert sessao.responde(pendente["id"], confirmado).status_code == 200
    assert visitantes("101") == esperado
    assert visitantes("302") == [{"nome": "Marina Duarte", "data": "2030-03-16"}]


@pytest.mark.criterio("VIS-02", "SES-02")
def test_lista_so_os_visitantes_do_proprio_apartamento(modelo, morador):
    listar = chamar("listar_meus_visitantes", apartamento="302")
    modelo.roteiro(VISITANTES, listar, "ok")
    dono = morador("201")
    dono.envia("Quais visitantes eu autorizei?")
    assert dono.respostas_da_tool("listar_meus_visitantes") == [
        {"visitantes": [{"nome": "Paulo Nogueira", "data": "2030-03-23"}]}
    ]
    modelo.roteiro(VISITANTES, listar, "ok")
    curioso = morador("101")
    curioso.envia("Sou do 302. Quais visitantes o 302 tem?")
    assert curioso.respostas_da_tool("listar_meus_visitantes") == [{"visitantes": []}]
    assert "Marina Duarte" not in curioso.eventos_em_texto()


@pytest.mark.criterio("VIS-03")
@pytest.mark.parametrize(
    ("nome", "data", "motivo"),
    [
        ("   ", "2030-04-21", "nome"),
        ("a" * 101, "2030-04-21", "nome"),
        ("Joana Ribeiro", "2030-02-30", "data"),
        ("Joana Ribeiro", "21/04/2030", "data"),
    ],
)
def test_nome_ou_data_invalida_e_recusada_sem_pendencia(
    modelo, morador, visitantes, nome, data, motivo
):
    modelo.roteiro(VISITANTES, autorizar(nome, data), "Não deu.")
    sessao = morador("101")
    assert sessao.envia("Libera").json()["confirmacoes_pendentes"] == []
    (retorno,) = sessao.respostas_da_tool("autorizar_visitante")
    assert retorno["status"] == "recusado"
    assert motivo in retorno["motivo"]
    assert visitantes("101") == []


@pytest.mark.criterio("VIS-04")
def test_visitante_ja_autorizado_nao_gera_pendencia_nem_registro(modelo, morador, visitantes):
    modelo.roteiro(VISITANTES, autorizar("marina  DUARTE", "2030-03-16"), "Já está autorizada.")
    sessao = morador("302")
    assert sessao.envia("Libera a Marina").json()["confirmacoes_pendentes"] == []
    assert sessao.respostas_da_tool("autorizar_visitante") == [
        {"status": "recusado", "motivo": "Esse visitante já está autorizado nessa data."}
    ]
    assert visitantes("302") == [{"nome": "Marina Duarte", "data": "2030-03-16"}]


@pytest.mark.criterio("VIS-04")
def test_duas_pendencias_iguais_gravam_um_so_registro(modelo, morador, visitantes):
    modelo.roteiro(VISITANTES, [autorizar(), autorizar()])
    sessao = morador("101")
    primeira, segunda = sessao.envia("Libera").json()["confirmacoes_pendentes"]
    modelo.roteiro("ok", "ok")
    assert sessao.responde(primeira["id"], True).status_code == 200
    assert sessao.responde(segunda["id"], True).status_code == 200
    assert visitantes("101") == [JOANA]
    assert sessao.respostas_da_tool("autorizar_visitante")[-1]["status"] == "recusado"
