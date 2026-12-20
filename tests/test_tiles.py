"""Tiles C2SP tlog-tiles: caminhos, conteudo e provas montadas so a partir dos tiles."""

import hashlib

import pytest

from car_aberto.log.merkle import Arvore, verificar_inclusao
from car_aberto.log.tiles import (
    ArvoreTiles,
    caminho_entradas,
    caminho_tile,
    indice_caminho,
    ler_entradas,
    tiles,
)


@pytest.mark.parametrize(
    "n,esperado",
    [(0, "000"), (5, "005"), (999, "999"), (1000, "x001/000"), (1234067, "x001/x234/067")],
)
def test_indice_caminho_c2sp(n, esperado):
    assert indice_caminho(n) == esperado


def test_caminhos():
    assert caminho_tile(0, 3) == "tile/0/003"
    assert caminho_tile(1, 0, 17) == "tile/1/000.p/17"
    assert caminho_entradas(1234067, 5) == "tile/entries/x001/x234/067.p/5"


def _dados(n):
    return [
        hashlib.sha256(str(i).encode()).digest()[:8] + bytes([i % 7]) * (i % 5) for i in range(n)
    ]


@pytest.mark.parametrize("n", [1, 2, 255, 256, 257, 1000, 65536 + 300])
def test_provas_pelos_tiles_iguais_as_da_arvore(n):
    dados = _dados(n)
    arv = Arvore.de_dados(dados)
    arq = tiles(arv, dados)
    remota = ArvoreTiles(n, arq.__getitem__)
    assert remota.raiz() == arv.raiz()
    for i in sorted({0, 1, n // 2, n - 2, n - 1} & set(range(n))):
        assert remota.prova_inclusao(i) == arv.prova_inclusao(i)
        assert remota.folha(i) == dados[i]


def test_so_nos_completos_e_tamanho_dos_tiles():
    n = 600
    arq = tiles(Arvore.de_dados(_dados(n)), _dados(n))
    assert len(arq["tile/0/000"]) == 32 * 256 and len(arq["tile/0/002.p/88"]) == 32 * 88
    assert len(arq["tile/1/000.p/2"]) == 64  # 600 >> 8 = 2 subarvores completas de 256
    assert not any(k.startswith("tile/2/") for k in arq)
    assert len(ler_entradas(arq["tile/entries/002.p/88"])) == 88


def test_log_que_cresce_guarda_tiles_parciais_antigos():
    dados = _dados(300)
    arv = Arvore.de_dados(dados)
    arq = tiles(arv, dados, tamanhos=[100, 300])
    assert "tile/0/000.p/100" in arq and "tile/0/000" in arq
    antiga = ArvoreTiles(100, arq.__getitem__)
    assert antiga.raiz() == arv.raiz(100)
    p = antiga.prova_inclusao(42)
    verificar_inclusao(42, 100, arv.niveis[0][42], p, arv.raiz(100))


def test_tile_adulterado_nao_passa_na_verificacao():
    n = 1000
    dados = _dados(n)
    arv = Arvore.de_dados(dados)
    arq = dict(tiles(arv, dados))
    t = bytearray(arq["tile/0/000"])
    t[32 * 11] ^= 1  # folha 11, irma da 10
    arq["tile/0/000"] = bytes(t)
    remota = ArvoreTiles(n, arq.__getitem__)
    p = remota.prova_inclusao(10)
    with pytest.raises(ValueError):
        verificar_inclusao(10, n, arv.niveis[0][10], p, arv.raiz())


def test_tile_com_tamanho_errado_e_recusado():
    arq = tiles(Arvore.de_dados(_dados(300)), _dados(300))
    remota = ArvoreTiles(300, lambda c: arq[c][:-1])
    with pytest.raises(ValueError):
        remota.raiz()
