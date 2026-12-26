"""O regulamento, um capítulo por vez."""

import re
from collections import Counter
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
        self._contagens = [Counter(_palavras(c)) for c in self._capitulos]
        self._total = sum(self._contagens, Counter())
        self._trechos = [set(_trechos(_palavras(c))) for c in self._capitulos]

    def indice(self) -> list[str]:
        return [capitulo.splitlines()[0] for capitulo in self._capitulos]

    def capitulo(self, numero: int) -> str | None:
        """O texto de um capítulo, contando a partir de 1."""
        return self._capitulos[numero - 1] if 1 <= numero <= len(self._capitulos) else None

    def limpar(self, resposta: str, pergunta: str) -> str:
        """Remove as frases que copiam capítulos que tratam de outro assunto.

        Entre os capítulos copiados, só pode ficar o que mais trata do que foi perguntado.
        """
        frases = re.findall(r"\S.*?(?:[.!?;](?=\s)|\n|$)\s*", resposta, re.DOTALL)
        while alheias := self._frases_alheias(frases, pergunta):
            frases = [f for i, f in enumerate(frases) if i not in alheias]
        return "".join(frases).strip() or SEM_RESPOSTA

    def _frases_alheias(self, frases: list[str], pergunta: str) -> set[int]:
        # Cada palavra lembra a sua frase, para achar também cópias que atravessam duas frases.
        palavras = [(palavra, i) for i, frase in enumerate(frases) for palavra in _palavras(frase)]
        trechos = _trechos([palavra for palavra, _ in palavras])
        copiados = [{n for n, t in enumerate(self._trechos) if trecho in t} for trecho in trechos]
        if not any(copiados):
            return set()
        do_assunto = max(set().union(*copiados), key=lambda n: self._relevancia(n, pergunta))
        return {
            palavras[posicao][1]
            for inicio, capitulos in enumerate(copiados)
            if capitulos and do_assunto not in capitulos
            for posicao in range(inicio, inicio + TAMANHO_DO_TRECHO)
        }

    def _relevancia(self, capitulo: int, pergunta: str) -> float:
        """Quanto o vocabulário da pergunta se concentra no capítulo."""
        return sum(
            self._contagens[capitulo][palavra] / self._total[palavra]
            for palavra in set(_palavras(pergunta))
            if self._total[palavra]
        )
