"""Caminhos, modelo e variáveis do `.env`."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
MODELO_PADRAO = "gemini-3.5-flash-lite"


@dataclass(frozen=True)
class Config:
    dados: Path
    armazenamento: Path
    modelo: str


def carregar() -> Config:
    load_dotenv(RAIZ / ".env")
    return Config(
        dados=RAIZ / "dados",
        armazenamento=Path(os.getenv("AURORA_ARMAZENAMENTO") or RAIZ / "armazenamento"),
        modelo=os.getenv("AURORA_MODELO") or MODELO_PADRAO,
    )
