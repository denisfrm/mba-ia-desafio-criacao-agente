"""Reservas e visitantes. Único módulo que lê e grava os dados do condomínio."""

import json
import secrets
import sqlite3
import string
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

VERSAO_DO_ESQUEMA = 1

ESQUEMA = (
    """
    CREATE TABLE reservas (
        codigo TEXT PRIMARY KEY,
        apartamento TEXT NOT NULL,
        area TEXT NOT NULL,
        data TEXT NOT NULL,
        cancelada INTEGER NOT NULL DEFAULT 0
    )
    """,
    # A exclusividade vale aqui, no instante do INSERT, e não em uma consulta feita antes.
    """
    CREATE UNIQUE INDEX uma_reserva_ativa_por_area_e_data
        ON reservas (area, data) WHERE cancelada = 0
    """,
    """
    CREATE TABLE visitantes (
        id INTEGER PRIMARY KEY,
        apartamento TEXT NOT NULL,
        nome TEXT NOT NULL,
        nome_chave TEXT NOT NULL,
        data TEXT NOT NULL,
        UNIQUE (apartamento, nome_chave, data)
    )
    """,
    # O que cada chamada de tool gravou, na mesma transação da mudança.
    """
    CREATE TABLE acoes (
        sessao TEXT NOT NULL,
        chamada_id TEXT NOT NULL,
        resultado TEXT NOT NULL,
        PRIMARY KEY (sessao, chamada_id)
    )
    """,
)


class DataOcupada(Exception):
    """A área já tem uma reserva ativa na data."""


@dataclass(frozen=True)
class Area:
    id: str
    nome: str
    taxa: float


@dataclass(frozen=True)
class Origem:
    """A chamada de tool que pediu a mudança."""

    sessao: str
    chamada_id: str


def _chave(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sem_acento.casefold().replace("-", " ").split())


class Condominio:
    def __init__(self, caminho_db: Path, dados: Path):
        self._caminho_db = caminho_db
        self._dados = dados
        self._apartamentos = {a["numero"] for a in self._ler("apartamentos.json")}
        self._areas = [Area(**a) for a in self._ler("areas.json")]
        caminho_db.parent.mkdir(parents=True, exist_ok=True)
        self._preparar()

    def apartamento_existe(self, numero: str) -> bool:
        return numero in self._apartamentos

    def areas(self) -> list[Area]:
        return list(self._areas)

    def buscar_area(self, texto: str) -> Area | None:
        """Aceita o id ou o nome da área, sem diferenciar acento, hífen e maiúscula."""
        chave = _chave(texto)
        return next((a for a in self._areas if chave in (_chave(a.id), _chave(a.nome))), None)

    def data_ocupada(self, area: str, data: str) -> bool:
        with self._transacao() as db:
            return self._ocupada(db, area, data)

    def reservas(self, apartamento: str) -> list[dict]:
        with self._transacao() as db:
            linhas = db.execute(
                "SELECT codigo, area, data FROM reservas"
                " WHERE apartamento = ? AND cancelada = 0 ORDER BY data, area",
                (apartamento,),
            )
            return [dict(linha) for linha in linhas]

    def reservar(self, apartamento: str, area: str, data: str, origem: Origem) -> dict:
        with self._transacao() as db:
            if anterior := self._acao(db, origem):
                return anterior
            codigo = self._codigo_inedito(db)
            try:
                db.execute(
                    "INSERT INTO reservas (codigo, apartamento, area, data) VALUES (?, ?, ?, ?)",
                    (codigo, apartamento, area, data),
                )
            except sqlite3.IntegrityError as erro:
                raise DataOcupada from erro
            resultado = {"status": "reservado", "codigo": codigo, "area": area, "data": data}
            return self._registrar(db, origem, resultado)

    def cancelar(self, apartamento: str, area: str, data: str, origem: Origem) -> dict | None:
        """Cancela a reserva ativa do próprio apartamento. `None` quando ele não tem uma."""
        with self._transacao() as db:
            if anterior := self._acao(db, origem):
                return anterior
            linha = db.execute(
                "UPDATE reservas SET cancelada = 1"
                " WHERE apartamento = ? AND area = ? AND data = ? AND cancelada = 0"
                " RETURNING codigo",
                (apartamento, area, data),
            ).fetchone()
            if linha is None:
                return None
            resultado = {
                "status": "cancelado",
                "codigo": linha["codigo"],
                "area": area,
                "data": data,
            }
            return self._registrar(db, origem, resultado)

    def visitantes(self, apartamento: str) -> list[dict]:
        with self._transacao() as db:
            linhas = db.execute(
                "SELECT nome, data FROM visitantes WHERE apartamento = ? ORDER BY data, id",
                (apartamento,),
            )
            return [dict(linha) for linha in linhas]

    def visitante_autorizado(self, apartamento: str, nome: str, data: str) -> bool:
        with self._transacao() as db:
            linha = db.execute(
                "SELECT 1 FROM visitantes WHERE apartamento = ? AND nome_chave = ? AND data = ?",
                (apartamento, nome.casefold(), data),
            ).fetchone()
            return linha is not None

    def autorizar(self, apartamento: str, nome: str, data: str, origem: Origem) -> dict | None:
        """Grava a autorização. `None` quando ela já existia."""
        with self._transacao() as db:
            if anterior := self._acao(db, origem):
                return anterior
            gravadas = db.execute(
                "INSERT INTO visitantes (apartamento, nome, nome_chave, data)"
                " VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (apartamento, nome, nome.casefold(), data),
            ).rowcount
            if not gravadas:
                return None
            resultado = {"status": "autorizado", "nome": nome, "data": data}
            return self._registrar(db, origem, resultado)

    def acoes_gravadas(self, sessao: str, chamadas: list[str]) -> list[dict]:
        """O que essas chamadas de tool gravaram, na ordem em que foram feitas."""
        with self._transacao() as db:
            acoes = [self._acao(db, Origem(sessao, chamada)) for chamada in chamadas]
        return [acao for acao in acoes if acao]

    def restaurar(self) -> None:
        """Volta ao conteúdo de `dados/`."""
        with self._transacao() as db:
            for tabela in ("reservas", "visitantes", "acoes"):
                db.execute(f"DELETE FROM {tabela}")
            self._semear(db)

    def _ler(self, arquivo: str) -> list[dict]:
        return json.loads((self._dados / arquivo).read_text(encoding="utf-8"))

    @contextmanager
    def _transacao(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self._caminho_db, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def _preparar(self) -> None:
        with self._transacao() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] == VERSAO_DO_ESQUEMA:
                return
            for comando in ESQUEMA:
                db.execute(comando)
            self._semear(db)
            db.execute(f"PRAGMA user_version = {VERSAO_DO_ESQUEMA}")

    def _semear(self, db: sqlite3.Connection) -> None:
        db.executemany(
            "INSERT INTO reservas (codigo, apartamento, area, data)"
            " VALUES (:codigo, :apartamento, :area, :data)",
            self._ler("reservas.json"),
        )
        db.executemany(
            "INSERT INTO visitantes (apartamento, nome, nome_chave, data)"
            " VALUES (:apartamento, :nome, :nome_chave, :data)",
            [v | {"nome_chave": v["nome"].casefold()} for v in self._ler("visitantes.json")],
        )

    @staticmethod
    def _ocupada(db: sqlite3.Connection, area: str, data: str) -> bool:
        consulta = "SELECT 1 FROM reservas WHERE area = ? AND data = ? AND cancelada = 0"
        return db.execute(consulta, (area, data)).fetchone() is not None

    @staticmethod
    def _codigo_inedito(db: sqlite3.Connection) -> str:
        # Só letras: um código novo nunca contém outro código nem o número de um apartamento.
        while True:
            codigo = "RSV-" + "".join(secrets.choice(string.ascii_uppercase) for _ in range(6))
            if not db.execute("SELECT 1 FROM reservas WHERE codigo = ?", (codigo,)).fetchone():
                return codigo

    @staticmethod
    def _acao(db: sqlite3.Connection, origem: Origem) -> dict | None:
        linha = db.execute(
            "SELECT resultado FROM acoes WHERE sessao = ? AND chamada_id = ?",
            (origem.sessao, origem.chamada_id),
        ).fetchone()
        return json.loads(linha["resultado"]) if linha else None

    @staticmethod
    def _registrar(db: sqlite3.Connection, origem: Origem, resultado: dict) -> dict:
        db.execute(
            "INSERT INTO acoes (sessao, chamada_id, resultado) VALUES (?, ?, ?)",
            (origem.sessao, origem.chamada_id, json.dumps(resultado, ensure_ascii=False)),
        )
        return resultado
