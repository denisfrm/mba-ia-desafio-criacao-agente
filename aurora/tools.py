"""Tools dos especialistas. As regras do condomínio são aplicadas aqui e no banco.

O apartamento vem sempre do state da sessão. Nenhuma tool o recebe do modelo.
"""

from google.adk.tools.tool_context import ToolContext

from aurora.condominio import Condominio, DataOcupada, Origem

DATA_OCUPADA = "A área já está reservada nessa data."


def recusar(motivo: str) -> dict:
    return {"status": "recusado", "motivo": motivo}


def apartamento_da_sessao(contexto: ToolContext) -> str:
    return contexto.state["apartamento"]


def origem_da_chamada(contexto: ToolContext) -> Origem:
    return Origem(sessao=contexto.session.id, chamada_id=contexto.function_call_id)


class ToolsDeReservas:
    def __init__(self, condominio: Condominio):
        self._condominio = condominio

    def todas(self) -> list:
        return [self.listar_areas, self.reservar_area]

    def listar_areas(self) -> dict:
        """Lista as áreas comuns que podem ser reservadas, com id, nome e taxa em reais."""
        return {"areas": [vars(area) for area in self._condominio.areas()]}

    def reservar_area(self, area: str, data: str, tool_context: ToolContext) -> dict:
        """Reserva uma área comum para o apartamento do morador.

        Args:
            area: id ou nome da área, por exemplo "quadra".
            data: data da reserva no formato AAAA-MM-DD.
        """
        encontrada = self._condominio.buscar_area(area)
        if encontrada is None:
            return recusar("Essa área não existe.")
        if encontrada.taxa > 0:
            return recusar("Áreas com taxa ainda não podem ser reservadas por aqui.")
        try:
            return self._condominio.reservar(
                apartamento_da_sessao(tool_context),
                encontrada.id,
                data,
                origem_da_chamada(tool_context),
            )
        except DataOcupada:
            return recusar(DATA_OCUPADA)
