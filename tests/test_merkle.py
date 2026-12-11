"""Arvore Merkle RFC 9162 contra vetores publicos (origem em tests/vetores/README.md)."""

import base64
import json
import random
from pathlib import Path

import pytest

from car_aberto.log.merkle import (
    RAIZ_VAZIA,
    Arvore,
    ProvaInvalida,
    hash_folha,
    verificar_consistencia,
    verificar_inclusao,
)

VETORES = Path(__file__).parent / "vetores"

# transparency-dev/merkle, testonly/constants.go (commit 29b90f24)
ENTRADAS = [
    "",
    "00",
    "10",
    "2021",
    "3031",
    "40414243",
    "5051525354555657",
    "606162636465666768696a6b6c6d6e6f",
]
RAIZES = [
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "6e340b9cffb37a989ca544e6bb780a2c78901d3fb33738768511a30617afa01d",
    "fac54203e7cc696cf0dfcb42c92a1d9dbaf70ad9e621f4bd8d98662f00e3c125",
    "aeb6bcfe274b70a14fb067a5e5578264db0fa9b51af5e0ba159158f329e06e77",
    "d37ee418976dd95753c1c73862b9398fa2a2cf9b4ff0fdfe8b30cd95209614b7",
    "4e3bbb1f7b478dcfe71fb631631519a3bca12c9aefca1612bfce4c13a86264d4",
    "76e67dadbcdf1e10e1b74ddc608abd2f98dfb16fbce75277b5232a127f2087ef",
    "ddb89be403809e325750d3d263cd78929c2942b7942a34b77e122c9594a74c8c",
    "5dc9da79a70659a9ad559cb701ded9a2ab9d823aad2f4960cfe370eff4604328",
]


def _b(x):
    return base64.b64decode(x) if x is not None else None


def _carregar(nome):
    return json.loads((VETORES / nome).read_text())


def test_raizes_publicas():
    dados = [bytes.fromhex(e) for e in ENTRADAS]
    assert RAIZ_VAZIA.hex() == RAIZES[0]
    for n in range(1, len(dados) + 1):
        assert Arvore.de_dados(dados[:n]).raiz().hex() == RAIZES[n]
    arv = Arvore.de_dados(dados)
    assert [arv.raiz(n).hex() for n in range(9)] == RAIZES


@pytest.mark.parametrize(
    "p", _carregar("transparency_dev_inclusao.json"), ids=lambda p: p["arquivo"]
)
def test_vetores_inclusao(p):
    args = (p["leafIdx"], p["treeSize"], _b(p["leafHash"]), [_b(x) for x in p["proof"] or []])
    if p["wantErr"]:
        with pytest.raises(ProvaInvalida):
            verificar_inclusao(*args, _b(p["root"]))
    else:
        verificar_inclusao(*args, _b(p["root"]))


@pytest.mark.parametrize(
    "p", _carregar("transparency_dev_consistencia.json"), ids=lambda p: p["arquivo"]
)
def test_vetores_consistencia(p):
    args = (p["size1"], p["size2"], [_b(x) for x in p["proof"] or []])
    if p["wantErr"]:
        with pytest.raises(ProvaInvalida):
            verificar_consistencia(*args, _b(p["root1"]), _b(p["root2"]))
    else:
        verificar_consistencia(*args, _b(p["root1"]), _b(p["root2"]))


def test_provas_geradas_verificam_e_batem_com_os_vetores():
    dados = [bytes.fromhex(e) for e in ENTRADAS]
    arv = Arvore.de_dados(dados)
    for n in range(1, 9):
        for i in range(n):
            verificar_inclusao(i, n, hash_folha(dados[i]), arv.prova_inclusao(i, n), arv.raiz(n))
        for m in range(1, n + 1):
            verificar_consistencia(m, n, arv.prova_consistencia(m, n), arv.raiz(m), arv.raiz(n))
    # caso publico com prova conhecida: folha 0 em arvore de 8, inclusion/8/happy-path
    publicos = [
        p
        for p in _carregar("transparency_dev_inclusao.json")
        if not p["wantErr"] and p["treeSize"] <= 8 and p["proof"]
    ]
    assert publicos
    for p in publicos:
        if _b(p["root"]) == arv.raiz(p["treeSize"]):
            gerada = arv.prova_inclusao(p["leafIdx"], p["treeSize"])
            assert gerada == [_b(x) for x in p["proof"]]


def test_arvores_aleatorias():
    rnd = random.Random(42)
    for n in [1, 2, 3, 5, 17, 100, 257]:
        dados = [rnd.randbytes(rnd.randint(0, 40)) for _ in range(n)]
        arv = Arvore.de_dados(dados)
        for m in range(1, n + 1, max(1, n // 7)):
            assert Arvore.de_dados(dados[:m]).raiz() == arv.raiz(m)
            i = rnd.randrange(m)
            verificar_inclusao(i, m, hash_folha(dados[i]), arv.prova_inclusao(i, m), arv.raiz(m))
            verificar_consistencia(m, n, arv.prova_consistencia(m), arv.raiz(m), arv.raiz())


def test_reescrita_quebra_consistencia():
    dados = [bytes([i]) for i in range(10)]
    antiga = Arvore.de_dados(dados[:6])
    reescrita = Arvore.de_dados([b"x", *dados[1:]])
    with pytest.raises(ProvaInvalida):
        verificar_consistencia(
            6, 10, reescrita.prova_consistencia(6), antiga.raiz(), reescrita.raiz()
        )
