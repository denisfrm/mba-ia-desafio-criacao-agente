"""Volta reservas e visitantes aos arquivos de `dados/` e apaga as sessões.

Uso: `uv run python -m aurora.restaurar`. Funciona com a API no ar ou parada.
"""

import asyncio

from google.adk.sessions.sqlite_session_service import SqliteSessionService

from aurora.assistente import apagar_sessoes
from aurora.condominio import Condominio
from aurora.config import Config, carregar


async def restaurar(config: Config) -> None:
    Condominio(config.armazenamento / "condominio.db", config.dados).restaurar()
    await apagar_sessoes(SqliteSessionService(str(config.armazenamento / "sessoes.db")))


if __name__ == "__main__":
    asyncio.run(restaurar(carregar()))
    print("Dados iniciais restaurados e sessões apagadas.")
