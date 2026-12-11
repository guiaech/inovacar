"""Registro canonico do CAR Aberto (versao 1).

Mesmo conteudo, mesmos bytes, em qualquer maquina e versao de biblioteca. E sobre esses bytes que
saem o id de versao (SHA-256 completo) e as folhas da arvore Merkle do snapshot.

Geometria canonica: make_valid, so partes poligonais, MultiPolygon, set_precision na grade de
config.GRADE_PRECISAO (graus, EPSG:4674), MultiPolygon de novo e normalize. A funcao e idempotente.

Serializacao (versao 1): prefixo b"CARABERTO-REGISTRO-V1\\n" e, para cada coluna de
COLUNAS_CANONICAS na ordem fixa, um byte de tipo, quatro bytes de tamanho (big-endian) e o valor:
  0x00 nulo (tamanho 0)
  0x01 texto UTF-8 em NFC
  0x02 numero: float64 IEEE 754 big-endian; NaN vira nulo e -0.0 vira 0.0
  0x03 data ISO aaaa-mm-dd
  0x04 geometria: WKB ISO little-endian 2D da geometria canonica
O nome das colunas nao entra: a ordem e fixa pela versao do esquema.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import struct
import unicodedata
from collections.abc import Mapping

import numpy as np
import pandas as pd
import shapely
from shapely.geometry import GeometryCollection, MultiPolygon, Polygon

from car_aberto import config

VERSAO_ESQUEMA = "registro-v1"
PREFIXO = b"CARABERTO-REGISTRO-V1\n"

TEXTO, NUMERO, DATA, GEOMETRIA = "texto", "numero", "data", "geometria"
COLUNAS_CANONICAS: list[tuple[str, str]] = [
    ("cod_imovel", TEXTO),
    ("cod_tema", TEXTO),
    ("nom_tema", TEXTO),
    ("mod_fiscal", NUMERO),
    ("num_area", NUMERO),
    ("ind_status", TEXTO),
    ("ind_tipo", TEXTO),
    ("des_condic", TEXTO),
    ("municipio", TEXTO),
    ("cod_estado", TEXTO),
    ("dat_criaca", DATA),
    ("dat_atuali", DATA),
    ("geometry", GEOMETRIA),
]
# Chave de conteudo usada pelo diff: o que define "registro inalterado" (dat_atuali fica de fora).
COLUNAS_CONTEUDO = ["cod_imovel", "ind_status", "des_condic", "num_area", "geometry"]

_TAG = {None: 0, TEXTO: 1, NUMERO: 2, DATA: 3, GEOMETRIA: 4}


def _poligonos(geom) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, (MultiPolygon, GeometryCollection)):
        return [p for parte in geom.geoms for p in _poligonos(parte)]
    return []


def para_multipolygon(geom):
    """Normaliza qualquer geometria para MultiPolygon. Partes nao poligonais sao descartadas;
    sem nenhuma parte poligonal, devolve None."""
    if isinstance(geom, MultiPolygon) and not geom.is_empty:
        return geom
    polis = _poligonos(geom)
    return MultiPolygon(polis) if polis else None


def geometrias_canonicas(arr, grade: float | None = None) -> np.ndarray:
    """Versao vetorizada. Nulo ou vazio continua nulo; o que some na grade vira nulo."""
    grade = config.GRADE_PRECISAO if grade is None else grade
    arr = shapely.force_2d(np.asarray(arr, dtype=object))
    vazias = shapely.is_missing(arr) | shapely.is_empty(arr)
    invalidas = ~vazias & ~shapely.is_valid(arr)
    if invalidas.any():
        arr = arr.copy()
        arr[invalidas] = shapely.make_valid(
            arr[invalidas], method="structure", keep_collapsed=False
        )
    multi = np.array(
        [None if v else para_multipolygon(g) for g, v in zip(arr, vazias, strict=True)],
        dtype=object,
    )
    ok = ~pd.isna(multi)
    if ok.any():
        multi[ok] = shapely.set_precision(multi[ok], grade)
        multi[ok] = np.array([para_multipolygon(g) for g in multi[ok]], dtype=object)
        ok = ~pd.isna(multi)
        multi[ok] = shapely.normalize(multi[ok])
    return multi


def geometria_canonica(geom, grade: float | None = None):
    return geometrias_canonicas([geom], grade)[0]


def _texto(v) -> bytes:
    return unicodedata.normalize("NFC", str(v)).encode("utf-8")


def _data(v) -> bytes:
    if isinstance(v, str):
        v = dt.date.fromisoformat(v[:10])
    if isinstance(v, pd.Timestamp | dt.datetime):
        v = v.date()
    return v.isoformat().encode("ascii")


def _numero(v) -> bytes | None:
    x = float(v)
    if math.isnan(x):
        return None
    return struct.pack(">d", 0.0 if x == 0 else x)


def _nulo(v) -> bool:
    if v is None:
        return True
    try:
        return bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def _campo(tipo: str, v, ja_canonica: bool) -> tuple[int, bytes]:
    if tipo == GEOMETRIA:
        g = v if ja_canonica else geometria_canonica(v)
        if g is None or g.is_empty:
            return 0, b""
        return _TAG[tipo], shapely.to_wkb(g, byte_order=1, flavor="iso", output_dimension=2)
    if _nulo(v):
        return 0, b""
    if tipo == TEXTO:
        return _TAG[tipo], _texto(v)
    if tipo == DATA:
        return _TAG[tipo], _data(v)
    b = _numero(v)
    return (0, b"") if b is None else (_TAG[tipo], b)


def serializar(
    reg: Mapping, colunas: list[str] | None = None, geometria_ja_canonica: bool = False
) -> bytes:
    """Bytes canonicos do registro. colunas restringe e reordena pela ordem canonica."""
    escolhidas = set(colunas) if colunas is not None else None
    partes = [PREFIXO]
    for nome, tipo in COLUNAS_CANONICAS:
        if escolhidas is not None and nome not in escolhidas:
            continue
        tag, valor = _campo(tipo, reg.get(nome), geometria_ja_canonica)
        partes.append(struct.pack(">BI", tag, len(valor)))
        partes.append(valor)
    return b"".join(partes)


def id_versao(reg: Mapping, geometria_ja_canonica: bool = False) -> str:
    """SHA-256 completo (64 hex) do registro canonico inteiro. E o id usado nas provas."""
    return hashlib.sha256(serializar(reg, geometria_ja_canonica=geometria_ja_canonica)).hexdigest()


def chave_conteudo(reg: Mapping, geometria_ja_canonica: bool = False) -> str:
    """SHA-256 completo das colunas de conteudo (sem dat_atuali). Base do id_registro do lago."""
    b = serializar(reg, COLUNAS_CONTEUDO, geometria_ja_canonica=geometria_ja_canonica)
    return hashlib.sha256(b).hexdigest()


def ids_versao(df: pd.DataFrame, geometria_ja_canonica: bool = False) -> list[str]:
    """id_versao de cada linha de um (Geo)DataFrame com as colunas canonicas."""
    cols = [c for c, _ in COLUNAS_CANONICAS if c in df.columns]
    regs = df[cols].to_dict("records")
    return [id_versao(r, geometria_ja_canonica) for r in regs]
