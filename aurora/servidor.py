"""A API pronta para o uvicorn: `uv run uvicorn aurora.servidor:app --port 8000`."""

from aurora.api import criar_api
from aurora.config import carregar

app = criar_api(carregar())
