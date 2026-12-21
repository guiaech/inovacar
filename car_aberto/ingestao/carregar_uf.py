"""Le a camada AREA_IMOVEL de um snapshot bruto do Sicar e devolve um GeoDataFrame limpo.

Duas fontes: o shapefile da base de downloads antiga (data/raw/{uf}/{data}/area_imovel/*.shp)
e o GPKG da consulta nova (data/raw/{uf}/{data}/*AREA_IMOVEL*.gpkg, de 2026-12-17 em diante).
O GPKG e levado ao mesmo esquema do shapefile (ver adaptar_gpkg e docs/fontes.md).

Passos: encoding pelo .cpg (latin1 se ausente), esquema conferido, colunas em minusculas,
datas dd/mm/aaaa (ou ISO no GPKG) para date, cod_municipio_ibge derivado de cod_imovel,
make_valid com contagem,
geometria canonica (MultiPolygon, grade fixa, normalize; ver car_aberto/canonico.py) em EPSG:4674,
area em ha no Albers IBGE e divergencia contra num_area.
"""

from __future__ import annotations

import argparse
import json
import logging
import unicodedata
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import CRS

from car_aberto import config
from car_aberto.canonico import chave_conteudo, geometrias_canonicas, para_multipolygon

log = logging.getLogger(__name__)


class EsquemaInvalido(ValueError):
    """O shapefile nao tem as colunas esperadas."""


def localizar_shp(dir_camada: Path) -> Path:
    shps = sorted(dir_camada.glob("*.shp"))
    if len(shps) != 1:
        raise FileNotFoundError(f"esperado 1 .shp em {dir_camada}, achei {len(shps)}")
    return shps[0]


def localizar_fonte(dir_snapshot: Path) -> Path:
    """O arquivo da camada AREA_IMOVEL de um snapshot: um .shp em area_imovel/ ou um GPKG
    *AREA_IMOVEL*.gpkg na pasta do snapshot (ou em area_imovel/). Exatamente um."""
    camada = dir_snapshot / "area_imovel"
    candidatos = sorted(camada.glob("*.shp")) + sorted(camada.glob("*.gpkg"))
    candidatos += sorted(
        p for p in dir_snapshot.glob("*.gpkg") if config.CAMADA_GPKG in p.name.upper()
    )
    if len(candidatos) != 1:
        raise FileNotFoundError(
            f"esperado 1 .shp ou .gpkg da AREA_IMOVEL em {dir_snapshot}, achei {len(candidatos)}"
        )
    return candidatos[0]


def sem_acentos(v):
    """Texto em ASCII sem acentos, como na base antiga: decompoe (NFD) e descarta o que nao e
    ASCII. 'análise' vira 'analise' e 'Lei nº' vira 'Lei n', igual ao shapefile."""
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return v
    return unicodedata.normalize("NFD", str(v)).encode("ascii", "ignore").decode("ascii")


def adaptar_gpkg(gdf: gpd.GeoDataFrame, camada: str) -> tuple[gpd.GeoDataFrame, dict]:
    """Leva o GPKG da consulta nova ao esquema do shapefile antigo. Devolve o que foi mapeado.

    - cod_tema nao existe no GPKG: vem do nome da camada (AREA_IMOVEL), o mesmo valor do shapefile.
    - texto (nom_tema, des_condic, municipio) em ASCII sem acentos, para comparar com a base antiga.
    - datas ISO (aaaa-mm-dd) em vez de dd/mm/aaaa: tratadas em para_data.
    - CRS: o cabecalho do GPKG diz EPSG:4326, mas a camada DICIONARIO declara SRID 4674 e as
      coordenadas sao as mesmas do shapefile (98,9% das geometrias canonicas identicas em GO entre
      2026-11-01 e 2026-12-17). Rotulo corrigido para 4674, sem transformar coordenadas.
    - num_retific: coluna nova, guardada como extra (fora do registro canonico v1)."""
    mapa: dict = {"formato": "gpkg", "camada": camada}
    if "cod_tema" not in gdf.columns:
        gdf["cod_tema"] = camada
        mapa["cod_tema"] = f"ausente no GPKG; preenchido com o nome da camada ({camada})"
    alterados = {}
    for c in ("nom_tema", "des_condic", "municipio"):
        if c in gdf.columns:
            antes = gdf[c]
            gdf[c] = antes.map(sem_acentos)
            alterados[c] = int((antes.fillna("") != gdf[c].fillna("")).sum())
    mapa["texto_sem_acentos_linhas_alteradas"] = alterados
    crs = gdf.crs
    mapa["crs_declarado_no_arquivo"] = None if crs is None else CRS(crs).to_string()
    if crs is None or CRS(crs).to_epsg() in (4326, 4674):
        gdf = gdf.set_crs(config.CRS_BASE, allow_override=True)
        mapa["crs_adotado"] = f"{config.CRS_BASE} (rotulo, sem transformar coordenadas)"
    else:
        raise ValueError(f"CRS inesperado no GPKG: {crs}")
    return gdf, mapa


def detectar_encoding(shp: Path) -> str:
    cpg = shp.with_suffix(".cpg")
    if cpg.exists():
        valor = cpg.read_text(encoding="ascii", errors="ignore").strip()
        if valor:
            return valor
    return config.ENCODING_PADRAO


def conferir_esquema(colunas: list[str], esperadas: list[str] | None = None) -> None:
    esperadas = esperadas or config.COLUNAS_AREA_IMOVEL
    faltando = [c for c in esperadas if c not in colunas]
    if faltando:
        raise EsquemaInvalido(f"colunas ausentes: {faltando}")


def para_data(serie: pd.Series, formato: str | None = None) -> tuple[pd.Series, int]:
    """Converte texto de data (dd/mm/aaaa por padrao) para date. Vazio vira nulo. Devolve tambem
    as falhas de conversao."""
    texto = serie.astype("string").str.strip().replace("", pd.NA)
    convertida = pd.to_datetime(texto, format=formato or config.FORMATO_DATA, errors="coerce")
    falhas = int((texto.notna() & convertida.isna()).sum())
    return convertida.dt.date.astype(object).where(convertida.notna(), None), falhas


def corrigir_geometrias(geoms: gpd.GeoSeries) -> tuple[gpd.GeoSeries, dict]:
    arr = shapely.force_2d(geoms.values)
    nulas = shapely.is_missing(arr) | shapely.is_empty(arr)
    invalidas = ~nulas & ~shapely.is_valid(arr)
    corrigidas = arr.copy()
    if invalidas.any():
        corrigidas[invalidas] = shapely.make_valid(
            arr[invalidas], method="structure", keep_collapsed=False
        )
    multi = np.array([para_multipolygon(g) for g in corrigidas], dtype=object)
    perdidas = int((~nulas & pd.isna(multi)).sum())
    canon = geometrias_canonicas(multi)
    stats = {
        "geometrias_nulas_ou_vazias": int(nulas.sum()),
        "geometrias_invalidas_corrigidas": int(invalidas.sum()),
        "geometrias_perdidas_apos_correcao": perdidas,
        "geometrias_perdidas_na_grade": int((~pd.isna(multi) & pd.isna(canon)).sum()),
        "grade_precisao_graus": config.GRADE_PRECISAO,
        "ainda_invalidas": int((~pd.isna(canon) & ~shapely.is_valid(canon)).sum()),
    }
    return gpd.GeoSeries(canon, index=geoms.index, crs=geoms.crs), stats


def divergencia_area(area_ha: pd.Series, num_area: pd.Series) -> dict:
    ok = (num_area > 0) & area_ha.notna()
    rel = ((area_ha[ok] - num_area[ok]).abs() / num_area[ok]).astype(float)
    return {
        "imoveis_comparados": int(ok.sum()),
        "divergencia_mediana_pct": round(float(rel.median() * 100), 4),
        "divergencia_p95_pct": round(float(rel.quantile(0.95) * 100), 4),
        "pct_imoveis_acima_1pct": round(float((rel > 0.01).mean() * 100), 3),
        "pct_imoveis_acima_5pct": round(float((rel > 0.05).mean() * 100), 3),
    }


def gerar_id_registro(gdf: gpd.GeoDataFrame) -> pd.Series:
    """Chave interna de linha do lago (GeoParquet e indices). Nao e usada em prova.

    cod_imovel se repete na base publica (versao ativa e versao cancelada por duplicidade), entao a
    chave sai do registro canonico das colunas de conteudo (cod_imovel, ind_status, des_condic,
    num_area, geometria canonica), sem dat_atuali: mesmo id em dois snapshots significa registro
    inalterado, salvo dat_atuali. SHA-256 cortado em 16 hex so para manter o tamanho do lago; o id
    usado nas provas e o id_versao, SHA-256 completo do registro inteiro (car_aberto/canonico.py).
    Linhas identicas recebem sufixo ordinal; como sao identicas, a ordem nao muda o conteudo."""
    geoms = geometrias_canonicas(gdf.geometry.values)
    cols = [c for c in ("cod_imovel", "ind_status", "des_condic", "num_area") if c in gdf.columns]
    regs = gdf[cols].to_dict("records")
    ids = [
        chave_conteudo({**r, "geometry": g}, geometria_ja_canonica=True)[:16]
        for r, g in zip(regs, geoms, strict=True)
    ]
    s = pd.Series(ids, index=gdf.index, dtype="string")
    ordem = s.groupby(s).cumcount()
    return s.where(ordem == 0, s + "-" + ordem.astype(str))


def carregar_camada(arquivo: Path, uf: str) -> tuple[gpd.GeoDataFrame, dict]:
    """arquivo: .shp ou .gpkg (ou a pasta area_imovel/ com um .shp, como antes)."""
    if arquivo.is_dir():
        arquivo = localizar_shp(arquivo)
    gpkg = arquivo.suffix.lower() == ".gpkg"
    if gpkg:
        encoding = "UTF-8"
        gdf = gpd.read_file(arquivo, layer=config.CAMADA_GPKG, engine="pyogrio")
    else:
        encoding = detectar_encoding(arquivo)
        gdf = gpd.read_file(arquivo, encoding=encoding, engine="pyogrio")
    gdf.columns = [c if c == "geometry" else c.lower() for c in gdf.columns]
    rel: dict = {
        "arquivo": arquivo.name,
        "formato": "gpkg" if gpkg else "shapefile",
        "encoding": encoding,
        "cpg_presente": None if gpkg else arquivo.with_suffix(".cpg").exists(),
        "imoveis_lidos": len(gdf),
    }
    if gpkg:
        gdf, rel["mapeamento_gpkg"] = adaptar_gpkg(gdf, config.CAMADA_GPKG)
    conferir_esquema(list(gdf.columns))

    crs_lido = gdf.crs
    if crs_lido is None:
        log.warning("sem .prj, assumindo %s", config.CRS_BASE)
        gdf = gdf.set_crs(config.CRS_BASE)
    elif not CRS(crs_lido).equals(CRS(config.CRS_BASE)):
        raise ValueError(f"CRS inesperado {crs_lido}; o Sicar publica em {config.CRS_BASE}")
    else:
        gdf = gdf.set_crs(config.CRS_BASE, allow_override=True)

    for c in gdf.columns:
        if c != "geometry" and gdf[c].dtype == object:
            gdf[c] = gdf[c].astype("string").str.strip()
    for c in ("mod_fiscal", "num_area"):
        gdf[c] = pd.to_numeric(gdf[c], errors="coerce").astype("float64")
    rel["datas_invalidas"] = {}
    if "num_retific" in gdf.columns:
        gdf["num_retific"] = pd.to_numeric(gdf["num_retific"], errors="coerce").astype("Int32")
    else:
        gdf["num_retific"] = pd.array([pd.NA] * len(gdf), dtype="Int32")
    formato_data = config.FORMATO_DATA_GPKG if gpkg else config.FORMATO_DATA
    for c in config.COLUNAS_DATA:
        gdf[c], falhas = para_data(gdf[c], formato_data)
        rel["datas_invalidas"][c] = falhas
        rel.setdefault("datas_nulas", {})[c] = int(gdf[c].isna().sum())

    partes = gdf["cod_imovel"].str.split("-", expand=True)
    gdf["cod_municipio_ibge"] = partes[1].astype("string")
    prefixo = config.COD_IBGE_UF.get(uf.lower())
    cod_ok = gdf["cod_municipio_ibge"].str.fullmatch(r"\d{7}").fillna(False)
    if prefixo:
        cod_ok &= gdf["cod_municipio_ibge"].str.startswith(prefixo).fillna(False)
    rel["cod_municipio_ibge_fora_da_uf"] = gdf.loc[~cod_ok, "cod_imovel"].tolist()
    repetidos = gdf["cod_imovel"].duplicated(keep=False)
    rel["cod_imovel_repetidos"] = {
        "codigos": int(gdf.loc[repetidos, "cod_imovel"].nunique()),
        "linhas": int(repetidos.sum()),
    }

    gdf["geometry"], rel["geometria"] = corrigir_geometrias(gdf.geometry)
    gdf = gdf.set_geometry("geometry", crs=config.CRS_BASE)

    gdf["area_ha"] = gdf.geometry.to_crs(config.CRS_AREA).area / 10_000
    rel["area"] = divergencia_area(gdf["area_ha"], gdf["num_area"])
    for c in ("ind_status", "ind_tipo", "des_condic"):
        rel.setdefault("valores", {})[c] = gdf[c].value_counts(dropna=False).to_dict()

    gdf["id_registro"] = gerar_id_registro(gdf)

    ordem = [
        "id_registro",
        *config.COLUNAS_AREA_IMOVEL,
        *config.COLUNAS_EXTRAS,
        "cod_municipio_ibge",
        "area_ha",
        "geometry",
    ]
    return gdf[ordem], rel


def carregar_uf(
    uf: str, snapshot: str, dir_raw: Path | None = None
) -> tuple[gpd.GeoDataFrame, dict]:
    arquivo = localizar_fonte((dir_raw or config.DIR_RAW) / uf.lower() / snapshot)
    gdf, rel = carregar_camada(arquivo, uf)
    rel = {"uf": uf.lower(), "snapshot": snapshot, **rel}
    log.info(
        "%s %s: %d imoveis, %d geometrias corrigidas, divergencia mediana de area %.3f%%",
        uf,
        snapshot,
        rel["imoveis_lidos"],
        rel["geometria"]["geometrias_invalidas_corrigidas"],
        rel["area"]["divergencia_mediana_pct"],
    )
    return gdf, rel


def salvar_relatorio(rel: dict, nome: str) -> Path:
    config.DIR_RELATORIOS.mkdir(parents=True, exist_ok=True)
    p = config.DIR_RELATORIOS / nome
    p.write_text(json.dumps(rel, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return p


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--uf", required=True)
    ap.add_argument("--snapshot", required=True)
    a = ap.parse_args()
    _, rel = carregar_uf(a.uf, a.snapshot)
    print(salvar_relatorio(rel, f"ingestao_{a.uf.lower()}_{a.snapshot}.json"))


if __name__ == "__main__":
    main()
