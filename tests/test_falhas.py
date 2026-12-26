import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from google.adk.models.llm_response import LlmResponse

from tests.modelo_falso import chamar, transferir

RESERVAS = transferir("reservas")
QUADRA = chamar("reservar_area", area="quadra", data="2030-04-06")
SALAO = chamar("reservar_area", area="salao-de-festas", data="2030-04-20")


async def travar():
    await asyncio.sleep(30)


# As quatro formas de o Gemini falhar: exceção, bloqueio sem exceção, silêncio e demora.
FALHAS = {
    "excecao": lambda: RuntimeError("429 RESOURCE_EXHAUSTED"),
    "erro_no_evento": lambda: LlmResponse(error_code="SAFETY", error_message="bloqueado"),
    "resposta_vazia": lambda: "",
    "demora": lambda: travar,
}


@pytest.fixture(params=FALHAS)
def falha(request, monkeypatch):
    if request.param == "demora":
        monkeypatch.setattr("aurora.assistente.LIMITE_DO_TURNO", 0.3)
    return FALHAS[request.param]()


@pytest.mark.criterio("API-07")
@pytest.mark.parametrize(
    "corpo",
    [{}, {"texto": 1}, {"texto": None}, {"texto": ""}, {"texto": " \n "}, {"texto": "a" * 4001}],
)
def test_mensagem_invalida_recebe_422_sem_gravar_evento(http, morador, corpo):
    sessao = morador()
    assert http.post(f"/sessoes/{sessao.id}/mensagens", json=corpo).status_code == 422
    assert sessao.eventos() == []


@pytest.mark.criterio("API-07")
def test_texto_que_nao_e_unicode_valido_recebe_422(http, morador):
    sessao = morador()
    resposta = http.post(
        f"/sessoes/{sessao.id}/mensagens",
        content=b'{"texto": "\\ud800"}',
        headers={"content-type": "application/json"},
    )
    assert resposta.status_code == 422
    assert resposta.json()["detail"][0]["campo"] == "texto"
    assert sessao.eventos() == []


@pytest.mark.criterio("API-07")
def test_mensagem_de_4000_caracteres_e_aceita(modelo, morador):
    modelo.roteiro("ok")
    assert morador().envia("a" * 4000).status_code == 200


@pytest.mark.criterio("API-07")
@pytest.mark.parametrize(
    "corpo", [{}, {"id": "x"}, {"id": "x", "confirmado": "true"}, {"id": 1, "confirmado": True}]
)
def test_confirmacao_e_sessao_invalidas_recebem_422(http, morador, corpo):
    sessao = morador()
    assert http.post(f"/sessoes/{sessao.id}/confirmacoes", json=corpo).status_code == 422
    assert http.post("/sessoes", json={"apartamento": 101}).status_code == 422
    assert http.post("/sessoes", json={}).status_code == 422
    assert sessao.eventos() == []


@pytest.mark.criterio("API-09")
def test_falha_sem_acao_gravada_recebe_503_e_a_sessao_continua(modelo, morador, falha):
    modelo.roteiro(falha)
    sessao = morador()
    resposta = sessao.envia("oi")
    assert resposta.status_code == 503
    assert "tente de novo" in resposta.json()["detail"]
    modelo.roteiro("Olá!")
    seguinte = sessao.envia("oi")
    assert (seguinte.status_code, seguinte.json()["resposta"]) == (200, "Olá!")


@pytest.mark.criterio("CONF-11")
def test_falha_depois_de_aprovar_informa_a_reserva_gravada(modelo, morador, reservas, falha):
    modelo.roteiro(RESERVAS, SALAO)
    sessao = morador("101")
    (pendente,) = sessao.envia("reserve o salão").json()["confirmacoes_pendentes"]
    modelo.roteiro(falha)
    resposta = sessao.responde(pendente["id"], True)
    assert resposta.status_code == 200
    gravada = next(r for r in reservas("101") if r["area"] == "salao-de-festas")
    for trecho in ("Salão de festas", "2030-04-20", gravada["codigo"]):
        assert trecho in resposta.json()["resposta"]
    assert resposta.json()["confirmacoes_pendentes"] == []


@pytest.mark.criterio("CONF-11")
def test_falha_depois_de_reserva_sem_taxa_ou_cancelamento(modelo, morador, reservas, falha):
    sessao = morador("101")
    modelo.roteiro(RESERVAS, QUADRA, falha)
    resposta = sessao.envia("reserve a quadra")
    assert resposta.status_code == 200
    assert "2030-04-06" in resposta.json()["resposta"]
    cancelar = chamar("cancelar_reserva", area="quadra", data="2030-04-06")
    modelo.roteiro(RESERVAS, cancelar, falha)
    resposta = sessao.envia("cancele a quadra")
    assert resposta.status_code == 200
    assert "cancelada" in resposta.json()["resposta"]
    assert [r["codigo"] for r in reservas("101")] == ["RSV-1377"]


@pytest.mark.criterio("CONF-11")
def test_falha_depois_de_autorizar_visitante(modelo, morador, visitantes, falha):
    autorizar = chamar("autorizar_visitante", nome="Joana Ribeiro", data="2030-04-21")
    modelo.roteiro(transferir("visitantes"), autorizar)
    sessao = morador("101")
    (pendente,) = sessao.envia("libera a Joana").json()["confirmacoes_pendentes"]
    modelo.roteiro(falha)
    resposta = sessao.responde(pendente["id"], True)
    assert resposta.status_code == 200
    assert "Joana Ribeiro" in resposta.json()["resposta"]
    assert visitantes("101") == [{"nome": "Joana Ribeiro", "data": "2030-04-21"}]


@pytest.mark.criterio("CONF-05", "EXCL-03")
def test_falha_depois_de_negar_ou_perder_a_disputa_conta_o_motivo(modelo, morador, falha):
    primeira, segunda = morador("101"), morador("201")
    ids = {}
    for sessao in (primeira, segunda):
        modelo.roteiro(RESERVAS, [SALAO, SALAO])
        pendentes = sessao.envia("reserve o salão").json()["confirmacoes_pendentes"]
        ids[sessao] = [p["id"] for p in pendentes]
    modelo.roteiro(falha)
    negada = primeira.responde(ids[primeira][0], False)
    assert (negada.status_code, "não aprovou" in negada.json()["resposta"]) == (200, True)
    modelo.roteiro("ok")
    primeira.responde(ids[primeira][1], True)
    modelo.roteiro(falha)
    perdida = segunda.responde(ids[segunda][0], True)
    assert perdida.status_code == 200
    assert "já está reservada" in perdida.json()["resposta"]
    assert "101" not in perdida.json()["resposta"]


@pytest.mark.criterio("CONF-11")
def test_acao_gravada_vale_mesmo_se_o_evento_da_tool_nao_foi_gravado(
    modelo, morador, reservas, monkeypatch
):
    from google.adk.sessions.sqlite_session_service import SqliteSessionService

    modelo.roteiro(RESERVAS, SALAO)
    sessao = morador("101")
    (pendente,) = sessao.envia("reserve o salão").json()["confirmacoes_pendentes"]
    original = SqliteSessionService.append_event

    async def falhar_na_tool(self, session, event):
        if any(r.name == "reservar_area" for r in event.get_function_responses()):
            raise RuntimeError("disco cheio")
        return await original(self, session, event)

    monkeypatch.setattr(SqliteSessionService, "append_event", falhar_na_tool)
    resposta = sessao.responde(pendente["id"], True)
    assert resposta.status_code == 200
    assert "2030-04-20" in resposta.json()["resposta"]
    assert "2030-04-20" in [r["data"] for r in reservas("101")]


@pytest.mark.criterio("API-10")
def test_mensagens_simultaneas_na_mesma_sessao_rodam_uma_por_vez(modelo, morador):
    em_curso, maximo = 0, 0

    async def devagar():
        nonlocal em_curso, maximo
        em_curso += 1
        maximo = max(maximo, em_curso)
        await asyncio.sleep(0.1)
        em_curso -= 1
        return "ok"

    modelo.roteiro(devagar, devagar, devagar)
    sessao = morador()
    with ThreadPoolExecutor(3) as executor:
        respostas = list(executor.map(sessao.envia, ["um", "dois", "três"]))
    assert [r.status_code for r in respostas] == [200, 200, 200]
    assert maximo == 1
    eventos = sessao.eventos()
    assert [e["author"] for e in eventos] == ["user", "principal"] * 3
    textos = {e["content"]["parts"][0]["text"] for e in eventos if e["author"] == "user"}
    assert textos == {"um", "dois", "três"}


@pytest.mark.criterio("CONF-11", "RES-01")
def test_turno_que_para_em_uma_pendencia_conta_o_que_ja_gravou(modelo, morador):
    modelo.roteiro(RESERVAS, [QUADRA, SALAO])
    resposta = morador("101").envia("reserve a quadra e o salão").json()
    assert "Reserva confirmada: Quadra poliesportiva em 2030-04-06" in resposta["resposta"]
    assert [p["detalhes"]["area"] for p in resposta["confirmacoes_pendentes"]] == [
        "salao-de-festas"
    ]


@pytest.mark.criterio("RES-05")
def test_turno_que_para_em_uma_pendencia_conta_a_recusa(modelo, morador):
    ocupado = chamar("reservar_area", area="salao-de-festas", data="2030-03-16")
    churrasqueira = chamar("reservar_area", area="churrasqueira", data="2030-04-21")
    modelo.roteiro(RESERVAS, [ocupado, churrasqueira])
    resposta = morador("101").envia("reserve os dois").json()
    assert "A área já está reservada nessa data." in resposta["resposta"]
    assert len(resposta["confirmacoes_pendentes"]) == 1


@pytest.mark.criterio("CONF-11")
def test_aprovacao_seguida_de_nova_pendencia_conta_a_reserva_gravada(modelo, morador, reservas):
    churrasqueira = chamar("reservar_area", area="churrasqueira", data="2030-04-21")
    modelo.roteiro(RESERVAS, churrasqueira)
    sessao = morador("101")
    (pendente,) = sessao.envia("reserve a churrasqueira").json()["confirmacoes_pendentes"]
    modelo.roteiro(SALAO)
    resposta = sessao.responde(pendente["id"], True).json()
    assert "Reserva confirmada: Churrasqueira em 2030-04-21" in resposta["resposta"]
    assert len(resposta["confirmacoes_pendentes"]) == 1
    assert "churrasqueira" in [r["area"] for r in reservas("101")]


@pytest.mark.criterio("CONF-01")
def test_so_a_pendencia_deixa_a_resposta_vazia(modelo, morador):
    modelo.roteiro(RESERVAS, SALAO)
    assert morador("101").envia("reserve o salão").json()["resposta"] == ""
