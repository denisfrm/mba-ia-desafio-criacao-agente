"""O regulamento, um capítulo por vez."""

import re
from pathlib import Path

TAMANHO_DO_TRECHO = 8
SEM_RESPOSTA = "Não consegui resumir a resposta. Faça uma pergunta mais específica."


def _trechos(palavras: list[str]) -> list[tuple[str, ...]]:
    ultimo = len(palavras) - TAMANHO_DO_TRECHO + 1
    return [tuple(palavras[i : i + TAMANHO_DO_TRECHO]) for i in range(ultimo)]


def _palavras(texto: str) -> list[str]:
    return re.findall(r"\w+", texto.casefold())


class Regulamento:
    def __init__(self, caminho: Path):
        partes = re.split(r"(?m)^## ", caminho.read_text(encoding="utf-8"))
        self._capitulos = [parte.strip() for parte in partes[1:]]
        self._trechos = {t for c in self._capitulos for t in _trechos(_palavras(c))}

    def indice(self) -> list[str]:
        return [capitulo.splitlines()[0] for capitulo in self._capitulos]

    def capitulo(self, numero: int) -> str | None:
        """O texto de um capítulo, contando a partir de 1."""
        return self._capitulos[numero - 1] if 1 <= numero <= len(self._capitulos) else None

    def tem_copia(self, resposta: str) -> bool:
        """Diz se a resposta repete oito palavras seguidas de qualquer capítulo."""
        return bool(self._frases_copiadas([resposta]))

    def limpar(self, resposta: str) -> str:
        """Remove as frases que copiam o regulamento."""
        frases = re.findall(r"\S.*?(?:[.!?;](?=\s)|\n|$)\s*", resposta, re.DOTALL)
        while copiadas := self._frases_copiadas(frases):
            frases = [f for i, f in enumerate(frases) if i not in copiadas]
        return "".join(frases).strip() or SEM_RESPOSTA

    def _frases_copiadas(self, frases: list[str]) -> set[int]:
        # Cada palavra lembra a sua frase, para achar também cópias que atravessam duas frases.
        palavras = [(palavra, i) for i, frase in enumerate(frases) for palavra in _palavras(frase)]
        return {
            palavras[posicao][1]
            for inicio, trecho in enumerate(_trechos([palavra for palavra, _ in palavras]))
            if trecho in self._trechos
            for posicao in range(inicio, inicio + TAMANHO_DO_TRECHO)
        }
