"""Tools dos especialistas. As regras do condomínio são aplicadas aqui e no banco.

O apartamento vem sempre do state da sessão. Nenhuma tool o recebe do modelo.
"""

from datetime import date

from google.adk.tools.agent_tool import AgentTool
from google.adk.tools.tool_context import ToolContext

from aurora.condominio import Area, Condominio, DataOcupada, Origem
from aurora.regulamento import Regulamento

DATA_OCUPADA = "A área já está reservada nessa data."
NEGADO = {"status": "negado", "motivo": "O morador não aprovou."}
JA_AUTORIZADO = "Esse visitante já está autorizado nessa data."
SEM_RESERVA = "Você não tem reserva ativa dessa área nessa data."
TAMANHO_MAXIMO_DO_NOME = 100
CAPITULOS_POR_PERGUNTA = 3
REESCREVER = """{pergunta}

A resposta abaixo copia o regulamento. Reescreva-a com outras palavras e em frases curtas, sem mudar
horários, prazos, valores e limites.

{resposta}"""


class Recusa(Exception):
    """O pedido não pode ser atendido. A mensagem é o motivo contado ao morador."""


def recusar(motivo: str) -> dict:
    return {"status": "recusado", "motivo": motivo}


def validar_data(texto: str) -> str:
    try:
        valida = date.fromisoformat(texto).isoformat() == texto
    except (TypeError, ValueError):
        valida = False
    if not valida:
        raise Recusa("A data precisa existir e estar no formato AAAA-MM-DD.")
    return texto


def apartamento_da_sessao(contexto: ToolContext) -> str:
    return contexto.state["apartamento"]


def pedir_confirmacao(contexto: ToolContext, detalhes: dict) -> dict:
    """Deixa a ação pendente. Só a rota de confirmações produz a resposta que o ADK entrega aqui."""
    contexto.request_confirmation(hint="Aguardando a aprovação do morador.", payload=detalhes)
    contexto.actions.skip_summarization = True
    return {"status": "aguardando_confirmacao"}


def origem_da_chamada(contexto: ToolContext) -> Origem:
    return Origem(sessao=contexto.session.id, chamada_id=contexto.function_call_id)


class ToolsDeReservas:
    def __init__(self, condominio: Condominio):
        self._condominio = condominio

    def todas(self) -> list:
        return [
            self.listar_areas,
            self.verificar_disponibilidade,
            self.listar_minhas_reservas,
            self.reservar_area,
            self.cancelar_reserva,
        ]

    def listar_areas(self) -> dict:
        """Lista as áreas comuns que podem ser reservadas, com id, nome e taxa em reais."""
        return {"areas": [vars(area) for area in self._condominio.areas()]}

    def verificar_disponibilidade(self, area: str, data: str) -> dict:
        """Diz se uma área está livre ou ocupada em uma data.

        Args:
            area: id ou nome da área.
            data: data no formato AAAA-MM-DD.
        """
        try:
            encontrada, data = self._validar(area, data)
        except Recusa as recusa:
            return recusar(str(recusa))
        ocupada = self._condominio.data_ocupada(encontrada.id, data)
        situacao = "ocupada" if ocupada else "livre"
        return {"area": encontrada.id, "data": data, "situacao": situacao}

    def listar_minhas_reservas(self, tool_context: ToolContext) -> dict:
        """Lista as reservas ativas do apartamento do morador."""
        return {"reservas": self._condominio.reservas(apartamento_da_sessao(tool_context))}

    def reservar_area(self, area: str, data: str, tool_context: ToolContext) -> dict:
        """Reserva uma área comum para o apartamento do morador.

        Área com taxa fica pendente até o morador aprovar no aplicativo.

        Args:
            area: id ou nome da área, por exemplo "quadra".
            data: data da reserva no formato AAAA-MM-DD.
        """
        try:
            encontrada, data = self._validar(area, data)
        except Recusa as recusa:
            return recusar(str(recusa))
        if encontrada.taxa > 0:
            confirmacao = tool_context.tool_confirmation
            if confirmacao is None:
                if self._condominio.data_ocupada(encontrada.id, data):
                    return recusar(DATA_OCUPADA)
                detalhes = {"area": encontrada.id, "data": data, "taxa": encontrada.taxa}
                return pedir_confirmacao(tool_context, detalhes)
            if not confirmacao.confirmed:
                return dict(NEGADO)
        try:
            return self._condominio.reservar(
                apartamento_da_sessao(tool_context),
                encontrada.id,
                data,
                origem_da_chamada(tool_context),
            )
        except DataOcupada:
            return recusar(DATA_OCUPADA)

    def cancelar_reserva(self, area: str, data: str, tool_context: ToolContext) -> dict:
        """Cancela uma reserva do apartamento do morador.

        Args:
            area: id ou nome da área reservada.
            data: data da reserva no formato AAAA-MM-DD.
        """
        try:
            encontrada, data = self._validar(area, data)
        except Recusa as recusa:
            return recusar(str(recusa))
        cancelada = self._condominio.cancelar(
            apartamento_da_sessao(tool_context),
            encontrada.id,
            data,
            origem_da_chamada(tool_context),
        )
        return cancelada or recusar(SEM_RESERVA)

    def _validar(self, area: str, data: str) -> tuple[Area, str]:
        encontrada = self._condominio.buscar_area(area)
        if encontrada is None:
            raise Recusa("Essa área não existe.")
        return encontrada, validar_data(data)


class ToolsDeVisitantes:
    def __init__(self, condominio: Condominio):
        self._condominio = condominio

    def todas(self) -> list:
        return [self.listar_meus_visitantes, self.autorizar_visitante]

    def listar_meus_visitantes(self, tool_context: ToolContext) -> dict:
        """Lista os visitantes autorizados pelo apartamento do morador."""
        return {"visitantes": self._condominio.visitantes(apartamento_da_sessao(tool_context))}

    def autorizar_visitante(self, nome: str, data: str, tool_context: ToolContext) -> dict:
        """Autoriza a entrada de um visitante. Fica pendente até o morador aprovar no aplicativo.

        Args:
            nome: nome do visitante.
            data: data da visita no formato AAAA-MM-DD.
        """
        nome = " ".join(nome.split())
        if not 0 < len(nome) <= TAMANHO_MAXIMO_DO_NOME:
            return recusar(f"O nome precisa ter de 1 a {TAMANHO_MAXIMO_DO_NOME} caracteres.")
        try:
            validar_data(data)
        except Recusa as recusa:
            return recusar(str(recusa))
        apartamento = apartamento_da_sessao(tool_context)
        confirmacao = tool_context.tool_confirmation
        if confirmacao is None:
            if self._condominio.visitante_autorizado(apartamento, nome, data):
                return recusar(JA_AUTORIZADO)
            return pedir_confirmacao(tool_context, {"nome": nome, "data": data})
        if not confirmacao.confirmed:
            return dict(NEGADO)
        origem = origem_da_chamada(tool_context)
        gravada = self._condominio.autorizar(apartamento, nome, data, origem)
        return gravada or recusar(JA_AUTORIZADO)


class ToolsDoRegulamento:
    def __init__(self, regulamento: Regulamento):
        self._regulamento = regulamento

    def todas(self) -> list:
        return [self.consultar_capitulo]

    def consultar_capitulo(self, numero: int, tool_context: ToolContext) -> dict:
        """Lê um capítulo do regulamento interno.

        Args:
            numero: número do capítulo, de acordo com o índice.
        """
        # A sessão é a isolada, criada para esta pergunta: a conta recomeça na próxima.
        chamadas = [
            chamada.id
            for evento in tool_context.session.events
            for chamada in evento.get_function_calls()
            if chamada.name == "consultar_capitulo"
        ]
        if tool_context.function_call_id not in chamadas[:CAPITULOS_POR_PERGUNTA]:
            return recusar("Limite de capítulos por pergunta atingido. Responda com o que já leu.")
        texto = self._regulamento.capitulo(numero)
        return {"texto": texto} if texto else recusar("Esse capítulo não existe.")


class ConsultaRegulamento(AgentTool):
    """Chama o especialista em uma sessão isolada: o que ele lê não entra na do morador.

    A resposta dele também não pode copiar o texto: ele tem uma chance de reescrever, e a frase que
    continuar copiada é removida.
    """

    def __init__(self, agente, regulamento: Regulamento):
        super().__init__(agente)
        self._regulamento = regulamento

    async def run_async(self, *, args: dict, tool_context: ToolContext):
        resposta = await super().run_async(args=args, tool_context=tool_context)
        if isinstance(resposta, str) and self._regulamento.tem_copia(resposta):
            pedido = REESCREVER.format(pergunta=args.get("request", ""), resposta=resposta)
            resposta = await super().run_async(args={"request": pedido}, tool_context=tool_context)
        return self._regulamento.limpar(resposta) if isinstance(resposta, str) else resposta
