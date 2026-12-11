"""Mede o efeito da grade da geometria canonica sobre a area (Albers IBGE) de uma UF.

Compara a geometria so corrigida (make_valid + MultiPolygon) com a canonica (grade + normalize).
Uso: uv run python scripts/medir_grade.py --uf go --snapshot 2026-11-01
     [--dir-raw tests/fixtures/raw] [--grade 1e-7]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from car_aberto import config
from car_aberto.canonico import geometrias_canonicas, para_multipolygon
from car_aberto.ingestao.carregar_uf import detectar_encoding, localizar_shp


def medir(uf: str, snapshot: str, dir_raw: Path, grade: float) -> dict:
    shp = localizar_shp(dir_raw / uf / snapshot / "area_imovel")
    gdf = gpd.read_file(shp, encoding=detectar_encoding(shp), engine="pyogrio")
    arr = shapely.force_2d(gdf.geometry.values)
    inval = ~shapely.is_valid(arr) & ~shapely.is_missing(arr)
    arr[inval] = shapely.make_valid(arr[inval], method="structure", keep_collapsed=False)
    antes = np.array([para_multipolygon(g) for g in arr], dtype=object)
    depois = geometrias_canonicas(antes, grade)
    ok = ~pd.isna(antes) & ~pd.isna(depois)
    a = gpd.GeoSeries(antes[ok], crs=config.CRS_BASE).to_crs(config.CRS_AREA).area
    d = gpd.GeoSeries(depois[ok], crs=config.CRS_BASE).to_crs(config.CRS_AREA).area
    rel = ((d - a).abs() / a.where(a > 0)).dropna()
    return {
        "uf": uf,
        "snapshot": snapshot,
        "grade_graus": grade,
        "geometrias": int(len(antes)),
        "perdidas_na_grade": int((~pd.isna(antes) & pd.isna(depois)).sum()),
        "variacao_area_mediana_pct": float(rel.median() * 100),
        "variacao_area_p95_pct": float(rel.quantile(0.95) * 100),
        "variacao_area_max_pct": float(rel.max() * 100),
        "variacao_area_total_m2": float((d - a).sum()),
        "area_total_m2": float(a.sum()),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--uf", required=True)
    ap.add_argument("--snapshot", required=True)
    ap.add_argument("--dir-raw", type=Path, default=config.DIR_RAW)
    ap.add_argument("--grade", type=float, default=config.GRADE_PRECISAO)
    a = ap.parse_args()
    print(json.dumps(medir(a.uf.lower(), a.snapshot, a.dir_raw, a.grade), indent=2))


if __name__ == "__main__":
    main()
