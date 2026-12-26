import hashlib
import os
import re
import shlex
import socket
import subprocess
import time
from pathlib import Path

import httpx
import pytest

RAIZ = Path(__file__).parent.parent
README = (RAIZ / "README.md").read_text(encoding="utf-8")
HASHES_DO_REPOSITORIO_BASE = {
    "apartamentos.json": "d4b297899313f37e5bbb3ab9d1f7f070bb5985feca06058c5bce32c8c970b44b",
    "areas.json": "e56489365f156bd1be75961a3ccc965bf72cc2cef998bc5863c78ddded44c619",
    "regulamento.md": "86893f3b1471c06ec48c4004d2a9739134b22fac4ec5802b5d10a554cb5f4494",
    "reservas.json": "a1b849ac213ee8c208907e525e42d45f6ffe544710b7eed53a60f195e1a87197",
    "visitantes.json": "15a98d85b92479f5fa4f242d475c7ed4a2f7f4cd5826d2d0b867fa68c1fb88d5",
}


def versionados() -> list[str]:
    saida = subprocess.run(
        ["git", "ls-files"], cwd=RAIZ, capture_output=True, text=True, check=True
    )
    return saida.stdout.splitlines()


def secao(titulo: str) -> str:
    return re.search(rf"(?ms)^## {titulo}\n(.*?)(?=^## |\Z)", README).group(1)


@pytest.mark.criterio("ENT-02")
def test_dados_identicos_aos_do_repositorio_base():
    atuais = {
        arquivo.name: hashlib.sha256(arquivo.read_bytes()).hexdigest()
        for arquivo in (RAIZ / "dados").iterdir()
    }
    assert atuais == HASHES_DO_REPOSITORIO_BASE


@pytest.mark.criterio("ENT-03")
def test_nenhuma_chave_versionada_e_exemplo_sem_valores():
    assert ".env" in (RAIZ / ".gitignore").read_text().splitlines()
    assert ".env" not in versionados()
    for arquivo in versionados():
        texto = (RAIZ / arquivo).read_text(encoding="utf-8")
        assert not re.search(r"AIza[\w-]{30,}|\bAQ\.[\w-]{30,}", texto), arquivo
    linhas = (RAIZ / ".env.example").read_text().splitlines()
    variaveis = [linha for linha in linhas if linha and not linha.startswith("#")]
    assert variaveis == ["GOOGLE_API_KEY=", "AURORA_MODELO=", "AURORA_ARMAZENAMENTO="]


@pytest.mark.criterio("ENT-05")
def test_comandos_do_readme_sobem_a_api_com_os_dados_iniciais(tmp_path):
    comandos = re.findall(r"(?m)^uv run .*aurora\..*$", secao("Como rodar"))
    restaurar, subir = comandos
    assert subir.endswith("--port 8000")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = str(s.getsockname()[1])
    ambiente = os.environ | {"AURORA_ARMAZENAMENTO": str(tmp_path)}
    subprocess.run(shlex.split(restaurar), cwd=RAIZ, env=ambiente, check=True)
    api = subprocess.Popen(shlex.split(subir.replace("8000", porta)), cwd=RAIZ, env=ambiente)
    try:
        for _ in range(150):
            try:
                resposta = httpx.get(f"http://localhost:{porta}/apartamentos/101/reservas")
                break
            except httpx.ConnectError:
                time.sleep(0.1)
        assert resposta.json() == [{"codigo": "RSV-1377", "area": "quadra", "data": "2030-03-09"}]
        resposta = httpx.get(f"http://localhost:{porta}/apartamentos/302/visitantes")
        assert resposta.json() == [{"nome": "Marina Duarte", "data": "2030-03-16"}]
    finally:
        api.terminate()
        api.wait(15)


@pytest.mark.criterio("ENT-06")
def test_specs_fora_do_repositorio_e_do_gitignore():
    assert not [arquivo for arquivo in versionados() if arquivo.startswith(".specs/")]
    assert ".specs" not in (RAIZ / ".gitignore").read_text()


@pytest.mark.criterio("ENT-07")
def test_readme_tem_as_secoes_e_as_garantias_apontam_trechos_que_existem():
    assert re.findall(r"(?m)^## (.+)$", README) == ["Arquitetura", "Garantias", "Como rodar"]
    garantias = re.split(r"(?m)^### ", secao("Garantias"))[1:]
    assert len(garantias) == 5
    for garantia in garantias:
        referencias = re.findall(r"`(aurora/\w+\.py)::(\w+)`", garantia)
        assert referencias, garantia.splitlines()[0]
        assert "Por que não depende do modelo" in garantia
        for arquivo, nome in referencias:
            codigo = (RAIZ / arquivo).read_text(encoding="utf-8")
            definicao = rf"(?m)(def|class|INDEX) {nome}\b|^{nome} = "
            assert re.search(definicao, codigo), f"{arquivo}::{nome}"


@pytest.mark.criterio("ENT-08")
def test_as_cinco_garantias_tem_testes_versionados_sem_chave_e_sem_rede():
    testes = [a for a in versionados() if re.fullmatch(r"tests/test_\w+\.py", a)]
    marcas = " ".join((RAIZ / t).read_text(encoding="utf-8") for t in testes)
    for garantia in ("CONF", "SES", "PERS", "REG", "EXCL"):
        assert re.search(rf'criterio\([^)]*"{garantia}-\d\d"', marcas)
    assert "GOOGLE_API_KEY" not in os.environ
    with socket.socket() as s, pytest.raises(AssertionError, match="acessar a rede"):
        s.connect(("192.0.2.1", 443))
