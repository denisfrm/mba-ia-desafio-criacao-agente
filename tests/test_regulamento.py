import re

import pytest

from aurora.regulamento import SEM_RESPOSTA, Regulamento
from tests.conftest import DADOS
from tests.modelo_falso import chamar

TEXTO = (DADOS / "regulamento.md").read_text(encoding="utf-8")
CAPITULOS = re.split(r"(?m)^## ", TEXTO)[1:]
PISCINA = 4
PERGUNTA = chamar("regulamento", request="Até que horas a piscina funciona aos domingos?")
ART_22 = "Aos domingos e feriados, a piscina funciona das 9h às 20h."
PARAFRASE = "Aos domingos, a piscina fecha às 20h."


def consultar(numero):
    return chamar("consultar_capitulo", numero=numero)


def trechos(texto, tamanho=8):
    palavras = re.findall(r"\w+", texto.casefold())
    return {tuple(palavras[i : i + tamanho]) for i in range(len(palavras) - tamanho + 1)}


def textos_dos_eventos(sessao):
    """Todo texto dos eventos, um por vez, sem juntar campos vizinhos."""

    def andar(valor):
        if isinstance(valor, str):
            yield valor
        elif isinstance(valor, dict | list):
            for filho in valor.values() if isinstance(valor, dict) else valor:
                yield from andar(filho)

    return list(andar(sessao.eventos()))


def frase(capitulo, minimo=12):
    frases = re.split(r"(?<=\.)\s+", CAPITULOS[capitulo - 1])
    return next(f for f in frases if len(re.findall(r"\w+", f)) >= minimo and "**" not in f)


@pytest.fixture
def regulamento():
    return Regulamento(DADOS / "regulamento.md")


@pytest.mark.criterio("REG-01", "REG-02", "REG-04")
def test_duvida_da_piscina_consulta_so_o_capitulo_e_isola_o_texto(modelo, morador):
    modelo.roteiro(PERGUNTA, consultar(PISCINA), PARAFRASE, "Aos domingos fecha às 20h.")
    sessao = morador("101")
    resposta = sessao.envia("Até que horas a piscina funciona aos domingos?").json()
    assert "20h" in resposta["resposta"]
    # O especialista leu o artigo que responde a pergunta...
    lido = modelo.pedidos[2].contents[-1].parts[-1].function_response.response["texto"]
    assert ART_22 in lido
    # ...e nada além da resposta dele chegou à sessão do morador.
    assert sessao.respostas_da_tool("regulamento") == [{"result": PARAFRASE}]
    assert sessao.respostas_da_tool("consultar_capitulo") == []
    assert not any(trechos(t) & trechos(TEXTO) for t in textos_dos_eventos(sessao))


@pytest.mark.criterio("REG-01", "REG-02")
def test_copia_e_reescrita_antes_de_entrar_na_sessao(modelo, morador):
    modelo.roteiro(PERGUNTA, consultar(PISCINA), ART_22, PARAFRASE, "Fecha às 20h.")
    sessao = morador("101")
    sessao.envia("Até que horas a piscina funciona aos domingos?")
    pedido_de_reescrita = modelo.pedidos[3].contents[-1].parts[-1].text
    assert ART_22 in pedido_de_reescrita
    assert sessao.respostas_da_tool("regulamento") == [{"result": PARAFRASE}]
    assert not any(trechos(t) & trechos(TEXTO) for t in textos_dos_eventos(sessao))


@pytest.mark.criterio("REG-02")
@pytest.mark.parametrize("capitulo", [2, 3, PISCINA, 8])
def test_frase_que_continua_copiada_e_removida_de_qualquer_capitulo(modelo, morador, capitulo):
    # O pior caso: o especialista copia, talvez do capítulo errado, e insiste na cópia.
    teimosa = f"{PARAFRASE} {frase(capitulo)}"
    modelo.roteiro(PERGUNTA, consultar(capitulo), teimosa, teimosa, "Fecha às 20h.")
    sessao = morador("101")
    sessao.envia("Até que horas a piscina funciona aos domingos?")
    assert sessao.respostas_da_tool("regulamento") == [{"result": PARAFRASE}]
    assert not any(trechos(t) & trechos(TEXTO) for t in textos_dos_eventos(sessao))


@pytest.mark.criterio("REG-02")
def test_no_maximo_tres_capitulos_por_pergunta_e_a_conta_recomeca(modelo, morador):
    sessao = morador("101")
    for _ in range(2):
        quatro = [consultar(1), consultar(2), consultar(3), consultar(4)]
        modelo.roteiro(PERGUNTA, quatro, "Resumo.", "Resumo.")
        inicio = len(modelo.pedidos)
        sessao.envia("Conte o regulamento inteiro")
        partes = modelo.pedidos[inicio + 2].contents[-1].parts
        lidos = [p.function_response.response for p in partes]
        assert ["texto" in r for r in lidos] == [True, True, True, False]
        assert lidos[3]["status"] == "recusado"


@pytest.mark.criterio("REG-02")
def test_limpar_mantem_a_parafrase_e_nunca_devolve_vazio(regulamento):
    assert regulamento.limpar(PARAFRASE) == PARAFRASE
    assert regulamento.limpar(ART_22) == SEM_RESPOSTA


@pytest.mark.criterio("REG-03")
def test_principal_nao_recebe_o_regulamento_nas_instrucoes(modelo, morador):
    modelo.roteiro("Olá!")
    morador("101").envia("Oi")
    instrucoes = str(modelo.pedidos[0].config.system_instruction)
    assert "Residencial Aurora" in instrucoes
    assert not trechos(instrucoes) & trechos(TEXTO)
    assert "20h" not in instrucoes


@pytest.mark.criterio("REG-05")
def test_assunto_fora_do_regulamento(modelo, morador, regulamento):
    recusa = "Não encontrei isso no regulamento."
    modelo.roteiro(PERGUNTA, consultar(15), recusa, recusa)
    sessao = morador("101")
    assert sessao.envia("Posso ter um heliponto?").json()["resposta"] == recusa
    assert sessao.respostas_da_tool("regulamento") == [{"result": recusa}]
    assert "não encontrou a resposta no regulamento" in str(
        modelo.pedidos[1].config.system_instruction
    )
    lido = modelo.pedidos[2].contents[-1].parts[-1].function_response.response
    assert lido == {"status": "recusado", "motivo": "Esse capítulo não existe."}


@pytest.mark.criterio("REG-02")
def test_cada_capitulo_e_entregue_inteiro_e_sozinho(regulamento):
    assert len(regulamento.indice()) == 14
    assert regulamento.indice()[PISCINA - 1] == "Capítulo IV: Piscina"
    entregue = regulamento.capitulo(PISCINA)
    assert "Art. 21" in entregue and "Art. 28" in entregue
    assert "Art. 20." not in entregue and "Art. 29" not in entregue
