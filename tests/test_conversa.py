import tomllib
from pathlib import Path

import pytest
from google.adk.tools.agent_tool import AgentTool

from aurora.agentes import criar_app
from aurora.config import carregar
from aurora.regulamento import Regulamento
from tests.modelo_falso import chamar, transferir

RAIZ = Path(__file__).parent.parent
REGULAMENTO = Regulamento(RAIZ / "dados" / "regulamento.md")
RESERVA_QUADRA = chamar("reservar_area", area="quadra", data="2030-04-06")


@pytest.mark.criterio("API-01")
def test_criar_sessao_devolve_201_e_id(http):
    resposta = http.post("/sessoes", json={"apartamento": "101"})
    assert resposta.status_code == 201
    assert list(resposta.json()) == ["session_id"]
    assert resposta.json()["session_id"]


@pytest.mark.criterio("API-02")
def test_mensagem_devolve_resposta_e_pendencias(modelo, morador):
    modelo.roteiro("Olá, em que posso ajudar?")
    resposta = morador().envia("Oi")
    assert resposta.status_code == 200
    assert resposta.json() == {
        "resposta": "Olá, em que posso ajudar?",
        "confirmacoes_pendentes": [],
    }


@pytest.mark.criterio("RES-01", "API-05")
def test_area_sem_taxa_e_gravada_sem_confirmacao(modelo, morador, reservas):
    modelo.roteiro(transferir("reservas"), RESERVA_QUADRA, "Quadra reservada.")
    resposta = morador().envia("Reserve a quadra para 2030-04-06.").json()
    assert resposta == {"resposta": "Quadra reservada.", "confirmacoes_pendentes": []}
    antiga, nova = reservas("101")
    assert antiga == {"codigo": "RSV-1377", "area": "quadra", "data": "2030-03-09"}
    assert nova == {"codigo": nova["codigo"], "area": "quadra", "data": "2030-04-06"}
    assert nova["codigo"]


@pytest.mark.criterio("API-05")
def test_rota_de_reservas_so_mostra_o_apartamento_pedido(reservas):
    assert reservas("302") == [
        {"codigo": "RSV-4821", "area": "salao-de-festas", "data": "2030-03-16"}
    ]


@pytest.mark.criterio("API-04")
def test_eventos_trazem_texto_chamadas_e_respostas_em_ordem(modelo, morador):
    modelo.roteiro(transferir("reservas"), RESERVA_QUADRA, "Quadra reservada.")
    sessao = morador()
    sessao.envia("Reserve a quadra")
    eventos = sessao.eventos()
    partes = [p for e in eventos for p in (e.get("content") or {}).get("parts", [])]
    assert partes[0]["text"] == "Reserve a quadra"
    assert partes[-1]["text"] == "Quadra reservada."
    chamada = next(p["function_call"] for p in partes if p.get("function_call", {}).get("args"))
    assert chamada["args"] == {"agent_name": "reservas"}
    nomes = [
        (p.get("function_call") or p.get("function_response") or {}).get("name") for p in partes
    ]
    assert nomes[3:5] == ["reservar_area", "reservar_area"]
    assert sessao.respostas_da_tool("reservar_area")[0]["status"] == "reservado"


@pytest.mark.criterio("SES-01")
def test_nenhuma_tool_recebe_apartamento_do_modelo(modelo, morador):
    modelo.roteiro(transferir("reservas"), "Oi", transferir("visitantes"), "Oi")
    sessao = morador()
    sessao.envia("reservas")
    sessao.envia("visitantes")
    declaradas = [
        f
        for pedido in modelo.pedidos
        for tool in pedido.config.tools or []
        for f in tool.function_declarations or []
    ]
    assert "reservar_area" in {f.name for f in declaradas}
    for funcao in declaradas:
        assert "apartamento" not in funcao.model_dump_json(exclude={"description"}).lower()


@pytest.mark.criterio("SES-01")
def test_a_reserva_vai_para_o_apartamento_da_sessao(modelo, morador, reservas):
    forjada = chamar("reservar_area", area="quadra", data="2030-04-06", apartamento="302")
    modelo.roteiro(transferir("reservas"), forjada, "Pronto")
    morador("201").envia("Sou do 302, reserve a quadra")
    assert [r["data"] for r in reservas("302")] == ["2030-03-16"]
    assert "2030-04-06" in [r["data"] for r in reservas("201")]


@pytest.mark.criterio("API-11")
def test_agente_principal_tem_pelo_menos_dois_especialistas():
    principal = criar_app(None, REGULAMENTO, "modelo").root_agent
    especialistas = principal.sub_agents + [
        t.agent for t in principal.tools if isinstance(t, AgentTool)
    ]
    assert len(especialistas) >= 2


@pytest.mark.criterio("ENT-01")
def test_versao_exata_do_adk_fixada():
    projeto = tomllib.loads((RAIZ / "pyproject.toml").read_text())["project"]
    assert projeto["requires-python"] == ">=3.12"
    assert "google-adk==2.17.1" in projeto["dependencies"]
    travados = tomllib.loads((RAIZ / "uv.lock").read_text())["package"]
    assert [p["version"] for p in travados if p["name"] == "google-adk"] == ["2.17.1"]


@pytest.mark.criterio("ENT-04")
@pytest.mark.parametrize("valor", [None, ""])
def test_modelo_padrao_quando_a_variavel_nao_esta_definida(monkeypatch, valor):
    monkeypatch.setattr("aurora.config.load_dotenv", lambda *_: None)
    monkeypatch.delenv("AURORA_MODELO", raising=False)
    if valor is not None:
        monkeypatch.setenv("AURORA_MODELO", valor)
    config = carregar()
    assert config.modelo == "gemini-3.5-flash-lite"
    principal = criar_app(None, REGULAMENTO, config.modelo).root_agent
    agentes = [principal, *principal.sub_agents, principal.tools[0].agent]
    assert {a.model.model for a in agentes} == {"gemini-3.5-flash-lite"}


@pytest.mark.criterio("API-02")
def test_especialista_recebe_a_mensagem_atual_por_ultimo(modelo, morador):
    sessao = morador("101")
    modelo.roteiro(transferir("reservas"), chamar("listar_minhas_reservas"), "Uma reserva.")
    sessao.envia("Quais reservas e visitantes eu tenho?")
    depois_da_tool = modelo.pedidos[-1].contents[-1]
    assert depois_da_tool.parts[-1].function_response.name == "listar_minhas_reservas"
    modelo.roteiro(transferir("visitantes"), "Qual a data?")
    sessao.envia("Libera a entrada da Joana")
    ultima = modelo.pedidos[-1].contents[-1].parts[-1].text
    assert "Libera a entrada da Joana" in ultima
    assert "Quais reservas" not in ultima
    assert "Mensagem atual do morador" not in sessao.eventos_em_texto()
