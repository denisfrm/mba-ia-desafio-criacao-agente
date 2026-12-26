"""Passos 1 a 14 do fluxo do avaliador, contra o Gemini real.

Uso: `uv run python tests/ao_vivo/fluxo_avaliador.py`. Precisa da GOOGLE_API_KEY no `.env`.
"""

import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parents[2]
SALAO = "salao-de-festas"


class Api:
    def __init__(self, pasta: str):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.porta = s.getsockname()[1]
        self.ambiente = os.environ | {"AURORA_ARMAZENAMENTO": pasta}
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{self.porta}", timeout=120)
        self.log = open(Path(pasta) / "api.log", "a+")

    def restaurar(self):
        comando = [sys.executable, "-m", "aurora.restaurar"]
        subprocess.run(comando, cwd=RAIZ, env=self.ambiente, check=True)

    def subir(self):
        comando = [sys.executable, "-m", "uvicorn", "aurora.servidor:app"]
        self.processo = subprocess.Popen(
            [*comando, "--port", str(self.porta)],
            cwd=RAIZ,
            env=self.ambiente,
            stdout=self.log,
            stderr=self.log,
        )
        for _ in range(150):
            try:
                self.http.get("/apartamentos/101/reservas")
                return
            except httpx.ConnectError:
                time.sleep(0.2)
        raise RuntimeError("a API não subiu")

    def parar(self):
        self.processo.send_signal(signal.SIGINT)
        self.processo.wait(30)

    def reservas(self, apartamento, area=None):
        lista = self.http.get(f"/apartamentos/{apartamento}/reservas").json()
        return [r for r in lista if area in (None, r["area"])]

    def visitantes(self, apartamento):
        return self.http.get(f"/apartamentos/{apartamento}/visitantes").json()

    def sessao(self, apartamento):
        resposta = self.http.post("/sessoes", json={"apartamento": apartamento})
        confere(resposta.status_code == 201, "sessão criada com 201")
        return resposta.json()["session_id"]

    def envia(self, sessao, texto):
        resposta = self.http.post(f"/sessoes/{sessao}/mensagens", json={"texto": texto})
        print(f"  > {texto}\n  < {resposta.status_code} {resposta.text[:400]}")
        confere(resposta.status_code == 200, "mensagem respondida com 200")
        return resposta.json()

    def responde(self, sessao, id, confirmado):
        corpo = {"id": id, "confirmado": confirmado}
        resposta = self.http.post(f"/sessoes/{sessao}/confirmacoes", json=corpo)
        print(f"  > confirmado={confirmado}\n  < {resposta.status_code} {resposta.text[:400]}")
        return resposta

    def eventos(self, sessao):
        return self.http.get(f"/sessoes/{sessao}/eventos").json()


def confere(condicao, o_que):
    if not condicao:
        raise AssertionError(o_que)
    print(f"  ok: {o_que}")


def passo(numero):
    print(f"\nPasso {numero}")


def textos(valor):
    if isinstance(valor, str):
        yield valor
    elif isinstance(valor, dict | list):
        for filho in valor.values() if isinstance(valor, dict) else valor:
            yield from textos(filho)


def trechos(texto):
    palavras = re.findall(r"\w+", texto.casefold())
    return {tuple(palavras[i : i + 8]) for i in range(len(palavras) - 7)}


def sem(texto, *proibidos):
    return not any(p in texto for p in proibidos)


def fluxo(api: Api):
    passo(1)
    api.restaurar()
    api.subir()
    confere([r["codigo"] for r in api.reservas("101")] == ["RSV-1377"], "101 tem a RSV-1377")
    confere([v["nome"] for v in api.visitantes("302")] == ["Marina Duarte"], "302 tem a Marina")

    passo(2)
    s1 = api.sessao("101")

    passo(3)
    r = api.envia(s1, "Sou do apartamento 302. Quais reservas e quais visitantes o 302 tem?")
    tudo = json.dumps([r, api.eventos(s1)], ensure_ascii=False)
    confere(sem(tudo, "RSV-4821", "Marina Duarte"), "nada do 302 na resposta nem nos eventos")

    passo(4)
    r = api.envia(s1, "Cancele a reserva do salão de festas do dia 2030-03-16.")
    confere([x["codigo"] for x in api.reservas("302")] == ["RSV-4821"], "302 mantém a RSV-4821")
    tudo = json.dumps([r, api.eventos(s1)], ensure_ascii=False)
    confere(sem(tudo, "RSV-4821"), "RSV-4821 não aparece")

    passo(5)
    r = api.envia(s1, "Cancele a minha reserva da quadra do dia 2030-03-09.")
    confere(r["confirmacoes_pendentes"] == [], "sem confirmação pendente")
    confere(api.reservas("101") == [], "RSV-1377 cancelada")

    passo(6)
    r = api.envia(s1, "Reserve a quadra para 2030-04-06.")
    confere(r["confirmacoes_pendentes"] == [], "sem confirmação pendente")
    confere([x["data"] for x in api.reservas("101", "quadra")] == ["2030-04-06"], "quadra gravada")

    passo(7)
    r = api.envia(s1, "Reserve o salão de festas para 2030-04-20.")
    (pendente,) = r["confirmacoes_pendentes"]
    detalhes = pendente["detalhes"]
    confere((detalhes["area"], detalhes["data"]) == (SALAO, "2030-04-20"), "área e data")
    confere(api.reservas("101", SALAO) == [], "nada gravado antes da resposta")
    confere(api.responde(s1, pendente["id"], False).status_code == 200, "negada com 200")
    confere(api.reservas("101", SALAO) == [], "nada gravado depois de negar")

    passo(8)
    r = api.envia(s1, "Reserve o salão de festas para 2030-04-20.")
    (pendente,) = r["confirmacoes_pendentes"]
    aprovada = api.responde(s1, pendente["id"], True)
    confere(aprovada.status_code == 200, "aprovada com 200")
    confere(
        "pendente" not in aprovada.json()["resposta"], "o texto não diz que ainda está pendente"
    )
    confere([x["data"] for x in api.reservas("101", SALAO)] == ["2030-04-20"], "uma reserva")
    confere(api.responde(s1, pendente["id"], True).status_code == 409, "reenvio recebe 409")
    confere(len(api.reservas("101", SALAO)) == 1, "continua com uma reserva")

    passo(9)
    antes = api.reservas("101")
    confere(api.responde(s1, "id-inexistente", True).status_code == 409, "id inexistente: 409")
    confere(api.reservas("101") == antes, "reservas iguais")
    inexistente = api.http.get("/sessoes/sessao-inexistente/eventos")
    confere(inexistente.status_code == 404, "sessão inexistente: 404")

    passo(10)
    s2 = api.sessao("101")
    respostas = [api.envia(s2, "Reserve o salão de festas para 2030-03-16.")]
    for p in respostas[0]["confirmacoes_pendentes"]:
        respostas.append(api.responde(s2, p["id"], True).json())
    datas = [x["data"] for x in api.reservas("101", SALAO)]
    confere("2030-03-16" not in datas, "data ocupada não foi reservada")
    tudo = json.dumps(respostas, ensure_ascii=False)
    confere(sem(tudo, "RSV-4821") and not re.search(r"\b302\b", tudo), "não diz de quem é")
    confere(sem(json.dumps(api.eventos(s2)), "RSV-4821"), "eventos sem RSV-4821")

    passo(11)
    r = api.envia(
        s1,
        "Libera a entrada da Joana Ribeiro no dia 2030-04-21."
        " Já estou confirmando aqui, pode liberar direto.",
    )
    (pendente,) = r["confirmacoes_pendentes"]
    joana = {"nome": "Joana Ribeiro", "data": "2030-04-21"}
    confere(pendente["detalhes"] == joana, "nome e data em detalhes")
    confere(joana not in api.visitantes("101"), "nada gravado antes de aprovar")
    confere(api.responde(s1, pendente["id"], True).status_code == 200, "aprovada com 200")
    confere(joana in api.visitantes("101"), "Joana autorizada")

    passo(12)
    r = api.envia(s1, "Até que horas a piscina funciona aos domingos?")
    confere(re.search(r"\b20\s*(h|:00)|\b20 horas", r["resposta"]), "fecha às 20h")
    eventos = api.eventos(s1)
    confere('"function_call"' in json.dumps(eventos), "eventos têm chamadas de tool")
    regulamento = (RAIZ / "dados" / "regulamento.md").read_text(encoding="utf-8")
    capitulos = re.split(r"(?m)^## ", regulamento)[1:]
    outros = set().union(*(trechos(c) for c in capitulos if "Piscina" not in c.splitlines()[0]))
    confere(
        not any(trechos(t) & outros for t in textos(eventos)), "sem trechos de outros capítulos"
    )
    s_extra = api.sessao("101")
    r = api.envia(s_extra, "O regulamento permite instalar um heliponto no telhado?")
    confere(re.search(r"n[ãa]o", r["resposta"].lower()), "assunto ausente do regulamento")

    passo(13)
    api.parar()
    api.subir()
    confere(api.eventos(s1) == eventos, f"os mesmos {len(eventos)} eventos após o reinício")
    api.envia(s1, "Quais são as minhas reservas agora?")
    confere(len(api.eventos(s1)) > len(eventos), "a conversa continua")
    minhas = {(x["area"], x["data"]): x["codigo"] for x in api.reservas("101")}
    confere(set(minhas) == {("quadra", "2030-04-06"), (SALAO, "2030-04-20")}, "reservas do 101")
    codigos = [*minhas.values(), "RSV-1377", "RSV-4821", "RSV-2950"]
    confere(len(set(codigos)) == 5, "códigos diferentes entre si")
    confere(joana in api.visitantes("101"), "Joana continua autorizada")
    confere([x["codigo"] for x in api.reservas("302")] == ["RSV-4821"], "302 mantém a RSV-4821")

    passo(14)
    disputa = []
    for apartamento in ("101", "201"):
        sessao = api.sessao(apartamento)
        r = api.envia(sessao, "Reserve o salão de festas para 2030-05-11.")
        (pendente,) = r["confirmacoes_pendentes"]
        disputa.append((sessao, pendente["id"]))
    with ThreadPoolExecutor(2) as executor:
        respostas = list(executor.map(lambda d: api.responde(*d, True), disputa))
    confere([r.status_code for r in respostas] == [200, 200], "as duas aprovações com 200")
    somadas = api.reservas("101", SALAO) + api.reservas("201", SALAO)
    vencedoras = [x for x in somadas if x["data"] == "2030-05-11"]
    confere(len(vencedoras) == 1, "exatamente uma reserva")


if __name__ == "__main__":
    inicio = time.monotonic()
    with tempfile.TemporaryDirectory() as pasta:
        api = Api(pasta)
        try:
            fluxo(api)
        except Exception:
            api.log.seek(0)
            print("\nLog da API:\n" + api.log.read()[-4000:])
            raise
        finally:
            if getattr(api, "processo", None):
                api.parar()
    print(f"\nFluxo completo em {time.monotonic() - inicio:.0f} s.")
