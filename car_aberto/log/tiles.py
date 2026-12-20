"""Arvores Merkle publicadas em tiles estaticos, no padrao C2SP tlog-tiles
(https://c2sp.org/tlog-tiles), o mesmo do Certificate Transparency estatico e do Go sumdb.

Tiles de hash: altura 8, ate 256 hashes de 32 bytes por tile.
  <prefixo>/tile/<L>/<N>          tile completo: nos do nivel 8*L, de N*256 a N*256+255
  <prefixo>/tile/<L>/<N>.p/<W>    tile parcial com os W primeiros nos
Tiles de entrada (entry bundles): as folhas cruas, cada uma com prefixo uint16 big-endian do
tamanho, nos mesmos caminhos sob tile/entries/.
N e escrito em grupos de 3 digitos, todos menos o ultimo com prefixo x: 1234067 -> x001/x234/067.

So entram nos completos (subarvores alinhadas de 256**L folhas). O verificador baixa os tiles
que cobrem o caminho de inclusao, recompoe os hashes e confere contra a raiz assinada: tile
adulterado da raiz errada, entao os tiles nao precisam ser confiaveis.

Prefixos publicados:
  log/                              log global (entradas = JSON canonico dos compromissos)
  log/snapshots/<uf>/<data>/        arvore de cada snapshot (entradas = dado_folha)
"""

from __future__ import annotations

import struct
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

from car_aberto.log.merkle import Arvore, hash_no

ALTURA = 8
LARGURA = 1 << ALTURA


def indice_caminho(n: int) -> str:
    s = f"{n:03d}"
    if len(s) % 3:
        s = s.zfill(len(s) + 3 - len(s) % 3)
    grupos = [s[i : i + 3] for i in range(0, len(s), 3)]
    return "/".join([f"x{g}" for g in grupos[:-1]] + [grupos[-1]])


def caminho_tile(nivel: int | str, n: int, largura: int = LARGURA) -> str:
    base = f"tile/{nivel}/{indice_caminho(n)}"
    return base if largura == LARGURA else f"{base}.p/{largura}"


def caminho_entradas(n: int, largura: int = LARGURA) -> str:
    return caminho_tile("entries", n, largura)


def _tiles_do_tamanho(arvore: Arvore, tamanho: int) -> Iterable[tuple[str, bytes]]:
    nivel_tile = 0
    while True:
        k = nivel_tile * ALTURA
        completos = tamanho >> k
        if completos == 0:
            return
        nos = arvore.niveis[k] if k < len(arvore.niveis) else []
        for n in range((completos + LARGURA - 1) // LARGURA):
            ini = n * LARGURA
            w = min(LARGURA, completos - ini)
            yield caminho_tile(nivel_tile, n, w), b"".join(nos[ini : ini + w])
        nivel_tile += 1


def _entradas_do_tamanho(dados: list[bytes], tamanho: int) -> Iterable[tuple[str, bytes]]:
    for n in range((tamanho + LARGURA - 1) // LARGURA):
        ini = n * LARGURA
        w = min(LARGURA, tamanho - ini)
        corpo = b"".join(struct.pack(">H", len(d)) + d for d in dados[ini : ini + w])
        yield caminho_entradas(n, w), corpo


def tiles(
    arvore: Arvore, dados_folhas: list[bytes], tamanhos: Iterable[int] | None = None
) -> dict[str, bytes]:
    """Todos os tiles (hash e entradas) para cada tamanho da arvore em `tamanhos`.
    Para o log global, passar todos os tamanhos ja assinados: tiles parciais de checkpoints
    antigos continuam publicados, como pede o padrao."""
    if len(dados_folhas) != arvore.tamanho:
        raise ValueError("dados das folhas nao batem com a arvore")
    out: dict[str, bytes] = {}
    for t in sorted(set(tamanhos or [arvore.tamanho])):
        out.update(_tiles_do_tamanho(arvore, t))
        out.update(_entradas_do_tamanho(dados_folhas, t))
    return out


def gravar_tiles(destino: Path, arquivos: dict[str, bytes]) -> int:
    """Grava so o que falta ou mudou. Devolve quantos arquivos foram escritos."""
    n = 0
    for rel, dado in arquivos.items():
        arq = destino / rel
        if arq.exists() and arq.read_bytes() == dado:
            continue
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_bytes(dado)
        n += 1
    return n


def ler_entradas(corpo: bytes) -> list[bytes]:
    out, i = [], 0
    while i < len(corpo):
        (t,) = struct.unpack(">H", corpo[i : i + 2])
        out.append(corpo[i + 2 : i + 2 + t])
        i += 2 + t
    if i != len(corpo):
        raise ValueError("tile de entradas truncado")
    return out


class Baixador:
    """GET com cache em memoria e contagem de requisicoes e bytes."""

    def __init__(self, base: str, abrir: Callable | None = None):
        self.base = base.rstrip("/")
        self.abrir = abrir or (lambda req: urllib.request.urlopen(req, timeout=30))
        self.cache: dict[str, bytes | None] = {}
        self.requisicoes = 0
        self.bytes = 0

    def __call__(self, caminho: str, obrigatorio: bool = True) -> bytes | None:
        if caminho not in self.cache:
            req = urllib.request.Request(
                f"{self.base}/{caminho}", headers={"User-Agent": "car-aberto/0.1"}
            )
            self.requisicoes += 1
            try:
                with self.abrir(req) as r:
                    dado = r.read()
            except urllib.error.HTTPError as e:
                if e.code != 404 or obrigatorio:
                    raise
                dado = None
            self.bytes += len(dado or b"")
            self.cache[caminho] = dado
        if self.cache[caminho] is None and obrigatorio:
            raise FileNotFoundError(caminho)
        return self.cache[caminho]


class ArvoreTiles(Arvore):
    """Arvore de tamanho fixo cujos nos completos vem de tiles buscados sob demanda.
    `buscar(caminho_relativo) -> bytes`. Reaproveita raiz() e prova_inclusao() da Arvore."""

    def __init__(self, tamanho: int, buscar: Callable[[str], bytes]):
        self.tamanho = tamanho
        self.niveis = []
        self.buscar = buscar
        self._tiles: dict[tuple[int, int], bytes] = {}
        self._entradas: dict[int, list[bytes]] = {}

    def _tile(self, nivel_tile: int, n: int) -> bytes:
        if (nivel_tile, n) not in self._tiles:
            completos = self.tamanho >> (nivel_tile * ALTURA)
            w = min(LARGURA, completos - n * LARGURA)
            if w <= 0:
                raise ValueError("tile fora da arvore")
            dado = self.buscar(caminho_tile(nivel_tile, n, w))
            if len(dado) != 32 * w:
                raise ValueError(f"tile {nivel_tile}/{n} com tamanho errado")
            self._tiles[(nivel_tile, n)] = dado
        return self._tiles[(nivel_tile, n)]

    def _no(self, nivel: int, indice: int) -> bytes:
        nivel_tile, r = divmod(nivel, ALTURA)
        primeiro = indice << r  # primeiro no do nivel 8*L coberto por este no
        n, off = divmod(primeiro, LARGURA)
        t = self._tile(nivel_tile, n)
        hs = [t[32 * i : 32 * i + 32] for i in range(off, off + (1 << r))]
        while len(hs) > 1:
            hs = [hash_no(hs[i], hs[i + 1]) for i in range(0, len(hs), 2)]
        return hs[0]

    def folha(self, i: int) -> bytes:
        """Dado cru da folha i, do tile de entradas."""
        if not 0 <= i < self.tamanho:
            raise IndexError(i)
        n, off = divmod(i, LARGURA)
        if n not in self._entradas:
            w = min(LARGURA, self.tamanho - n * LARGURA)
            self._entradas[n] = ler_entradas(self.buscar(caminho_entradas(n, w)))
            if len(self._entradas[n]) != w:
                raise ValueError(f"tile de entradas {n} com {len(self._entradas[n])} folhas")
        return self._entradas[n][off]
