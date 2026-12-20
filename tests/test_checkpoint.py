import base64
import shutil
import subprocess

import pytest

from car_aberto.log.checkpoint import (
    TRAVESSAO,
    Assinante,
    LogGlobal,
    Verificador,
    compromisso,
    gerar_chave,
    ler_checkpoint,
    pedido_carimbo,
    texto_checkpoint,
)
from car_aberto.log.merkle import ProvaInvalida, verificar_consistencia

# Exemplo publico de c2sp.org/signed-note (secao Verifier keys, Example), editor's copy
# do repositorio C2SP/C2SP no commit 036496465e60816d209d67dbf550e5f3d7c79d81.
VKEY_EXEMPLO = "example.com/foo+530d903a+AekyeRrm56hApGFkyQR4ZCbV54Id2LKaANYcrnKv3U2k"
NOTA_EXEMPLO = (
    "This is an example message.\n\n"
    f"{TRAVESSAO} example.com/foo Uw2QOkn8srV1yJGh2VYRlL1Tnagv1YEq6TfXppzi2ONncAlTgK7Ztg1ERYNZXsY"
    "jOBH3mFXmRKuwHjG1Yu72IneyaQM=\n"
)


def test_exemplo_publico_da_especificacao():
    v = Verificador.de_texto(VKEY_EXEMPLO)
    assert v.abrir(NOTA_EXEMPLO) == "This is an example message.\n"
    with pytest.raises(ProvaInvalida):
        v.abrir(NOTA_EXEMPLO.replace("example message", "exemple message"))


def test_assinar_e_verificar():
    priv, pub = gerar_chave("teste.local/log")
    a, v = Assinante.de_texto(priv), Verificador.de_texto(pub)
    texto = texto_checkpoint("teste.local/log", 3, b"\x01" * 32)
    nota = a.assinar(texto)
    assert v.abrir(nota) == texto
    cp = ler_checkpoint(v.abrir(nota))
    assert (cp.origem, cp.tamanho, cp.raiz) == ("teste.local/log", 3, b"\x01" * 32)


def test_assinatura_de_outra_chave_ou_adulterada():
    priv, pub = gerar_chave("teste.local/log")
    priv2, _ = gerar_chave("teste.local/log")
    texto = texto_checkpoint("teste.local/log", 3, b"\x01" * 32)
    v = Verificador.de_texto(pub)
    with pytest.raises(ProvaInvalida):
        v.abrir(Assinante.de_texto(priv2).assinar(texto))
    nota = Assinante.de_texto(priv).assinar(texto)
    with pytest.raises(ProvaInvalida):
        v.abrir(nota.replace("\n3\n", "\n4\n"))
    linhas = nota.splitlines(keepends=True)
    sig = linhas[-1].split(" ")[-1].strip()
    b = bytearray(base64.b64decode(sig))
    b[10] ^= 1
    with pytest.raises(ProvaInvalida):
        v.abrir(nota.replace(sig, base64.b64encode(bytes(b)).decode()))


def test_checkpoint_mal_formado():
    for ruim in ["a\n1\n", "a\n01\n" + "A" * 43 + "=\n", "a\nx\nAA==\n", "\n1\nAA==\n"]:
        with pytest.raises(ProvaInvalida):
            ler_checkpoint(ruim)


def _entrada(i):
    return compromisso("go", f"2026-0{i + 1}-01", "registro-v1", bytes([i]) * 32, 10 + i, None, "t")


def test_log_append_only_e_consistencia(tmp_path):
    log = LogGlobal(tmp_path, "teste.local/log")
    for i in range(3):
        assert log.adicionar(_entrada(i)) == i
    with pytest.raises(ValueError):
        log.adicionar(_entrada(1))
    arv3 = log.arvore()
    log.adicionar(_entrada(3))
    log.adicionar(_entrada(4))
    arv5 = log.arvore()
    verificar_consistencia(3, 5, arv5.prova_consistencia(3), arv3.raiz(), arv5.raiz())
    linhas = log.arquivo.read_text(encoding="utf-8").splitlines()
    linhas[0] = linhas[0].replace('"contagem":10', '"contagem":11')
    log.arquivo.write_text("\n".join(linhas) + "\n")
    reescrita = log.arvore()
    with pytest.raises(ProvaInvalida):
        verificar_consistencia(3, 5, reescrita.prova_consistencia(3), arv3.raiz(), reescrita.raiz())


def test_gravar_checkpoint(tmp_path):
    log = LogGlobal(tmp_path, "teste.local/log")
    log.adicionar(_entrada(0))
    priv, _ = gerar_chave("teste.local/log")
    nota = Assinante.de_texto(priv).assinar(log.texto_checkpoint())
    log.gravar_checkpoint(nota)
    assert (tmp_path / "checkpoints" / "1.txt").read_text(encoding="utf-8") == nota


@pytest.mark.skipif(shutil.which("openssl") is None, reason="sem openssl")
def test_pedido_carimbo_igual_ao_openssl():
    resumo = bytes(range(32))
    ref = subprocess.run(
        ["openssl", "ts", "-query", "-digest", resumo.hex(), "-sha256", "-cert", "-no_nonce"],
        capture_output=True,
        check=True,
    ).stdout
    assert pedido_carimbo(resumo) == ref


def test_checkpoint_gravado_com_lf(tmp_path):
    """C2SP signed-note exige LF; no Windows write_text traduziria para CRLF."""
    priv, _ = gerar_chave("teste.local/lf")
    log = LogGlobal(tmp_path, "teste.local/lf")
    log.adicionar(compromisso("go", "2026-11-01", "registro-v1", bytes(32), 0, None, "teste"))
    log.gravar_checkpoint(Assinante.de_texto(priv).assinar(log.texto_checkpoint()))
    for arq in [tmp_path / "checkpoint", tmp_path / "checkpoints" / "1.txt"]:
        assert b"\r" not in arq.read_bytes()
