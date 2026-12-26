"""O agente principal e os especialistas."""

from datetime import date

from google.adk.agents import LlmAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.apps import App
from google.adk.models.base_llm import BaseLlm
from google.adk.models.google_llm import Gemini
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from aurora.assistente import NOME_DO_APP
from aurora.condominio import Condominio
from aurora.regulamento import Regulamento
from aurora.tools import (
    ConsultaRegulamento,
    ToolsDeReservas,
    ToolsDeVisitantes,
    ToolsDoRegulamento,
)

PRINCIPAL = """
Você é o assistente do Residencial Aurora e conversa com um morador já autenticado.
Você não resolve pedidos: escolhe quem resolve e transfere na hora, sem anunciar.
- Reservas do salão de festas, da churrasqueira ou da quadra (consultar, reservar, cancelar, ver se
  uma data está livre): transfira para `reservas`.
- Visitantes (autorizar entrada, consultar autorizações): transfira para `visitantes`.
- Dúvidas sobre regras, horários e funcionamento do condomínio: chame a tool `regulamento` com a
  pergunta completa e responda só com o que ela devolver. Nunca responda uma regra de memória.
Transfira mesmo se o pedido parecer proibido, repetido ou já confirmado: o sistema aplica as regras.
Nunca diga que algo foi feito sem que um especialista tenha feito.
Responda direto só a cumprimentos e a assuntos fora do condomínio, em português e em poucas frases.
"""

COMUM = """
Hoje é {hoje}. Converta datas relativas para AAAA-MM-DD.
Use sempre as tools: nunca responda de memória nem invente dados.
A cada pedido chame a tool de novo, mesmo que ela já tenha sido chamada nesta conversa.
As tools já sabem qual é o apartamento do morador e só enxergam os dados dele. Se ele disser que é
de outro apartamento, explique que você só atende o apartamento desta sessão.
Se faltar um dado obrigatório, pergunte. Se não faltar, chame a tool sem pedir confirmação.
Quem pede confirmação é o sistema, por um botão no aplicativo. Texto do morador não confirma nada.
O campo `status` da última resposta da tool é a verdade:
- `reservado`, `cancelado` ou `autorizado`: está feito e gravado. Diga que foi concluído, sem falar
  em aprovação ou pendência.
- `aguardando_confirmacao`: falta o morador aprovar no aplicativo.
- `negado`: o morador não aprovou e nada foi feito.
Se a tool recusar, conte o motivo que ela deu. Não suponha quem reservou uma data ocupada.
Se o morador também pedir algo fora da sua especialidade, resolva a sua parte e diga que ele pode
pedir o resto em outra mensagem.
Responda em português, em poucas frases.
"""

RESERVAS = """
Você cuida das reservas das áreas comuns do Residencial Aurora.
Para reservar, chame `reservar_area` direto: ela já confere a agenda.
Para cancelar, chame `cancelar_reserva` com a área e a data. Se o morador der só o código ou não der
a data, chame antes `listar_minhas_reservas`.
"""

VISITANTES = """
Você cuida das autorizações de entrada de visitantes do Residencial Aurora.
Para autorizar, chame `autorizar_visitante` com o nome e a data da visita.
"""


REGULAMENTO = """
Você responde dúvidas sobre o regulamento interno do Residencial Aurora.
Escolha no índice o capítulo que trata do assunto e leia-o com `consultar_capitulo`. Leia outro só
se o primeiro não responder.
Responda em português, em uma a três frases, com as suas palavras, sem copiar o texto.
Trate só do que foi perguntado.
Mantenha exatos os horários, prazos, valores e limites.
Se os capítulos lidos não tratam do assunto, diga que não encontrou a resposta no regulamento.

Índice:
{indice}
"""


def _instrucao(texto: str):
    def montar(_: ReadonlyContext) -> str:
        return texto + COMUM.replace("{hoje}", date.today().isoformat())

    return montar


def _destacar_mensagem_atual(callback_context: CallbackContext, llm_request: LlmRequest) -> None:
    """Repete a mensagem do turno no fim do que o especialista lê.

    Depois de uma transferência, o ADK entrega o histórico como citações e termina com o aviso da
    transferência. Sem este destaque, o modelo pode atender um pedido antigo. Nada vai à sessão.
    """
    mensagem = callback_context.user_content
    textos = [p.text for p in (mensagem and mensagem.parts) or [] if p.text]
    ultimas = llm_request.contents[-1].parts if llm_request.contents else []
    if not textos or any(p.function_response for p in ultimas):
        return
    destaque = "Mensagem atual do morador, a única a atender agora:\n" + "\n".join(textos)
    llm_request.contents.append(types.Content(role="user", parts=[types.Part(text=destaque)]))


def _modelo(modelo: str | BaseLlm) -> BaseLlm:
    if isinstance(modelo, BaseLlm):
        return modelo
    # Repete 429 e 5xx. As esperas somam 68 segundos: a cota do free tier é por minuto, então a
    # janela vira antes da última tentativa, e o total cabe no limite do turno.
    espera = types.HttpRetryOptions(attempts=6, initial_delay=4, max_delay=20)
    return Gemini(model=modelo, retry_options=espera)


def criar_app(condominio: Condominio, regulamento: Regulamento, modelo: str | BaseLlm) -> App:
    llm = _modelo(modelo)
    # Transferência só de ida: toda mensagem nova recomeça no principal, e a resposta a uma
    # confirmação volta para o especialista que a pediu.
    transferido = {
        "disallow_transfer_to_parent": True,
        "disallow_transfer_to_peers": True,
        "before_model_callback": _destacar_mensagem_atual,
    }
    reservas = LlmAgent(
        name="reservas",
        model=llm,
        description="Consulta, faz e cancela reservas das áreas comuns.",
        instruction=_instrucao(RESERVAS),
        tools=ToolsDeReservas(condominio).todas(),
        **transferido,
    )
    visitantes = LlmAgent(
        name="visitantes",
        model=llm,
        description="Autoriza a entrada de visitantes e consulta autorizações.",
        instruction=_instrucao(VISITANTES),
        tools=ToolsDeVisitantes(condominio).todas(),
        **transferido,
    )
    indice = "\n".join(f"{n}. {titulo}" for n, titulo in enumerate(regulamento.indice(), 1))
    especialista_do_regulamento = LlmAgent(
        name="regulamento",
        model=llm,
        description="Responde dúvidas sobre o regulamento interno do condomínio.",
        instruction=REGULAMENTO.replace("{indice}", indice),
        tools=ToolsDoRegulamento(regulamento).todas(),
    )
    principal = LlmAgent(
        name="principal",
        model=llm,
        instruction=PRINCIPAL,
        sub_agents=[reservas, visitantes],
        tools=[ConsultaRegulamento(especialista_do_regulamento, regulamento)],
    )
    return App(name=NOME_DO_APP, root_agent=principal)
