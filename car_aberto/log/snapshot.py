"""Raiz por snapshot: arvore Merkle RFC 9162 sobre os registros canonicos de uma UF numa data.

Folha (versao 1): b"CARABERTO-FOLHA-V1\\n" || uint16 big-endian com o tamanho de cod_imovel ||
cod_imovel em UTF-8 || id_versao (32 bytes). Folhas ordenadas por (cod_imovel, id_versao), entao a
raiz nao depende da ordem das linhas no arquivo de origem.

Prova de um codigo: as folhas daquele cod_imovel (zero ou mais) e as duas vizinhas, cada uma com
caminho de inclusao. Indices consecutivos e ordem garantem que nao ha outra versao do codigo
escondida: com zero folhas do codigo, a prova e de ausencia.
"""

from __future__ import annotations

import bisect
import struct
from collections.abc import Iterable
from pathlib import Path

import geopandas as gpd
import pyarrow as pa
import pyarrow.parquet as pq

from car_aberto.canonico import geometrias_canonicas, ids_versao
from car_aberto.log.merkle import Arvore, ProvaInvalida, hash_folha, verificar_inclusao

PREFIXO_FOLHA = b"CARABERTO-FOLHA-V1\n"
ESQUEMA_FOLHAS = pa.schema([("cod_imovel", pa.string()), ("id_versao", pa.string())])


def dado_folha(cod_imovel: str, id_versao: str) -> bytes:
    cod = cod_imovel.encode("utf-8")
    idv = bytes.fromhex(id_versao)
    if len(idv) != 32:
        raise ValueError("id_versao precisa ter 64 hex")
    return PREFIXO_FOLHA + struct.pack(">H", len(cod)) + cod + idv


def folhas_de(gdf: gpd.GeoDataFrame) -> list[tuple[str, str]]:
    """(cod_imovel, id_versao) de cada linha. A geometria e canonizada de novo (idempotente)."""
    df = gdf.copy()
    df["geometry"] = geometrias_canonicas(df.geometry.values)
    ids = ids_versao(df, geometria_ja_canonica=True)
    return list(zip(df["cod_imovel"].astype(str), ids, strict=True))


class Snapshot:
    def __init__(self, folhas: Iterable[tuple[str, str]]):
        self.folhas = sorted((str(c), str(i)) for c, i in folhas)
        self._cods = [c for c, _ in self.folhas]
        self.arvore = Arvore(hash_folha(dado_folha(c, i)) for c, i in self.folhas)

    @property
    def tamanho(self) -> int:
        return len(self.folhas)

    def raiz(self) -> bytes:
        return self.arvore.raiz()

    def prova(self, cod_imovel: str) -> dict:
        lo = bisect.bisect_left(self._cods, cod_imovel)
        hi = bisect.bisect_right(self._cods, cod_imovel)
        ini, fim = max(lo - 1, 0), min(hi + 1, self.tamanho)
        return {
            "cod_imovel": cod_imovel,
            "tamanho": self.tamanho,
            "folhas": [
                {
                    "indice": i,
                    "cod_imovel": self.folhas[i][0],
                    "id_versao": self.folhas[i][1],
                    "caminho": [h.hex() for h in self.arvore.prova_inclusao(i)],
                }
                for i in range(ini, fim)
            ],
        }

    def gravar(self, arquivo: Path) -> Path:
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        cods, ids = (list(x) for x in zip(*self.folhas, strict=True)) if self.folhas else ([], [])
        t = pa.table({"cod_imovel": cods, "id_versao": ids}, schema=ESQUEMA_FOLHAS)
        pq.write_table(t, arquivo, compression="zstd")
        return arquivo

    @classmethod
    def ler(cls, arquivo: Path) -> Snapshot:
        t = pq.read_table(arquivo)
        return cls(zip(t["cod_imovel"].to_pylist(), t["id_versao"].to_pylist(), strict=True))


def verificar_prova_snapshot(prova: dict, raiz: bytes, tamanho: int) -> list[str]:
    """Confere a prova contra a raiz e o tamanho do snapshot. Devolve os id_versao do codigo
    (lista vazia = ausencia provada). Levanta ProvaInvalida se algo nao bater."""
    alvo = prova["cod_imovel"]
    folhas = prova["folhas"]
    if int(prova["tamanho"]) != tamanho:
        raise ProvaInvalida("tamanho do snapshot difere do compromisso")
    if tamanho == 0:
        if folhas:
            raise ProvaInvalida("snapshot vazio nao tem folhas")
        return []
    if not folhas:
        raise ProvaInvalida("prova sem folhas")
    indices = [int(f["indice"]) for f in folhas]
    if indices != list(range(indices[0], indices[0] + len(indices))):
        raise ProvaInvalida("folhas nao sao consecutivas")
    chaves = [(f["cod_imovel"], f["id_versao"]) for f in folhas]
    if chaves != sorted(chaves):
        raise ProvaInvalida("folhas fora de ordem")
    for f in folhas:
        h = hash_folha(dado_folha(f["cod_imovel"], f["id_versao"]))
        caminho = [bytes.fromhex(x) for x in f["caminho"]]
        verificar_inclusao(int(f["indice"]), tamanho, h, caminho, raiz)
    antes = [f for f in folhas if f["cod_imovel"] < alvo]
    depois = [f for f in folhas if f["cod_imovel"] > alvo]
    if len(antes) > 1 or len(depois) > 1:
        raise ProvaInvalida("vizinhas demais")
    if not antes and indices[0] != 0:
        raise ProvaInvalida("falta a vizinha anterior")
    if not depois and indices[-1] != tamanho - 1:
        raise ProvaInvalida("falta a vizinha posterior")
    return [f["id_versao"] for f in folhas if f["cod_imovel"] == alvo]
