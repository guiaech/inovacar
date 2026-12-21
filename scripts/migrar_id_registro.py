"""Migra o id_registro dos snapshots ingeridos antes do registro canonico v1 (2026-12-11).

Os GeoParquet de GO 2026-05-03 e 2026-11-01 foram gerados em 2026-11-20, com o id antigo (SHA-1 do
WKB bruto). A base de 2026-12-17 sai com o id atual (SHA-256 do registro canonico das colunas de
conteudo), e o historico so liga versoes de snapshots diferentes se o id for o mesmo.

Reingerir do zero nao serve: o GeoParquet novo guarda a geometria ja canonica, e canonizar de novo
uma geometria canonica muda 58 das 246.211 de GO 2026-11-01. As folhas publicadas no log vieram da
geometria original, e o verificador recalcula a folha a partir do GeoParquet. Por isso este script
mantem tudo do arquivo antigo (geometria original, ordem, bbox) e troca so a coluna id_registro,
calculada como na ingestao atual. Os indices H3 e por codigo recebem o mesmo mapa de ids.
Ao fim, confere que a raiz recalculada do GeoParquet migrado e igual a raiz publicada no log.

Uso: uv run python scripts/migrar_id_registro.py --uf go --snapshot 2026-05-03 --snapshot 2026-11-01
"""

from __future__ import annotations

import argparse
import json
import sys

import geopandas as gpd
import pandas as pd

from car_aberto import config
from car_aberto.canonico import geometrias_canonicas
from car_aberto.ingestao.carregar_uf import gerar_id_registro
from car_aberto.ingestao.indice_codigo import dir_indice_codigo, gravar_indice_codigo
from car_aberto.ingestao.indice_h3 import dir_indice, gravar_indice
from car_aberto.ingestao.para_geoparquet import dir_saida, gravar, validar
from car_aberto.log.snapshot import Snapshot, folhas_de


def migrar(uf: str, snapshot: str) -> dict:
    arq = dir_saida(uf, snapshot) / "part-0.parquet"
    gdf = gpd.read_parquet(arq)
    antes = gdf["id_registro"].astype(str).tolist()
    canon = gdf.copy()
    canon["geometry"] = geometrias_canonicas(gdf.geometry.values)
    novo = gerar_id_registro(canon)
    mapa = dict(zip(antes, novo.astype(str), strict=True))
    if len(mapa) != len(gdf) or len(set(mapa.values())) != len(gdf):
        raise ValueError("mapa de ids nao e 1 para 1")
    gdf["id_registro"] = novo
    if "num_retific" not in gdf.columns:
        pos = list(gdf.columns).index("dat_atuali") + 1
        gdf.insert(pos, "num_retific", pd.array([pd.NA] * len(gdf), dtype="Int32"))
    gdf = gdf.drop(columns=[c for c in ("bbox",) if c in gdf.columns])
    gravar(gdf, arq.parent)
    rel = {"snapshot": snapshot, "linhas": len(gdf), "parquet": validar(arq, len(gdf))}

    for ler_dir, gravar_fn in (
        (dir_indice, gravar_indice),
        (dir_indice_codigo, gravar_indice_codigo),
    ):
        d = ler_dir(uf, snapshot)
        df = pd.read_parquet(d / "part-0.parquet")
        ids = df["id_registro"].astype(str).map(mapa)
        if ids.isna().any():
            raise ValueError(f"id sem mapa em {d}")
        df["id_registro"] = ids.astype(df["id_registro"].dtype)
        gravar_fn(df, d)
        rel[d.parts[-3]] = len(df)

    publicado = json.loads(
        (config.DIR_LOG / "snapshots" / uf / snapshot / "compromisso.json").read_text("utf-8")
    )
    raiz = Snapshot(folhas_de(gpd.read_parquet(arq))).raiz().hex()
    rel["raiz_igual_a_publicada"] = raiz == publicado["raiz"]
    if not rel["raiz_igual_a_publicada"]:
        raise ValueError(f"{snapshot}: raiz {raiz} diferente da publicada {publicado['raiz']}")
    return rel


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--uf", required=True)
    ap.add_argument("--snapshot", action="append", required=True)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    for s in a.snapshot:
        print(json.dumps(migrar(a.uf.lower(), s), ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
