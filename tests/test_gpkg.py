"""Ingestao do GPKG da consulta nova (base de 2026-12-17 em diante) contra o shapefile antigo."""

import shutil

import geopandas as gpd
import pandas as pd
import pytest
from conftest import RAW, SNAP, UF

from car_aberto.ingestao.carregar_uf import (
    carregar_uf,
    localizar_fonte,
    sem_acentos,
)

ACENTOS = {
    "Aguardando analise": "Aguardando análise",
    "Analisado, aguardando atendimento a notificacao": (
        "Analisado, aguardando atendimento a notificação"
    ),
}


def _como_gpkg(gdf_shp: gpd.GeoDataFrame, destino) -> None:
    """Reescreve o shapefile da fixture no formato da consulta nova: sem cod_tema, texto com
    acentos, datas ISO, num_retific e cabecalho EPSG:4326 (como os GPKG de 2026-12-17)."""
    g = gdf_shp.copy()
    g.columns = [c.lower() if c != "geometry" else c for c in g.columns]
    g = g.drop(columns=["cod_tema"])
    g["nom_tema"] = "Área do imóvel"
    g["des_condic"] = g["des_condic"].replace(ACENTOS)
    for c in ("dat_criaca", "dat_atuali"):
        g[c] = pd.to_datetime(g[c], format="%d/%m/%Y").dt.strftime("%Y-%m-%d")
    g["num_retific"] = 2
    g = g.set_crs(4326, allow_override=True)
    g.to_file(destino, layer="AREA_IMOVEL", driver="GPKG", engine="pyogrio")


@pytest.fixture(scope="module")
def as_duas(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("raw")
    shp_dir = RAW / UF / SNAP / "area_imovel"
    bruto = gpd.read_file(next(shp_dir.glob("*.shp")), encoding="latin1", engine="pyogrio")
    snap_novo = "2026-12-17"
    d = raiz / UF / snap_novo
    d.mkdir(parents=True)
    _como_gpkg(bruto, d / "GO_AREA_IMOVEL.gpkg")
    antigo, _ = carregar_uf(UF, SNAP, dir_raw=RAW)
    novo, rel = carregar_uf(UF, snap_novo, dir_raw=raiz)
    return antigo, novo, rel, raiz


def test_sem_acentos_igual_ao_shapefile():
    assert sem_acentos("Aguardando análise") == "Aguardando analise"
    assert sem_acentos("Lei nº 12.651/2012") == "Lei n 12.651/2012"
    assert sem_acentos("Goiânia") == "Goiania"
    assert sem_acentos(None) is None


def test_localizar_fonte_shp_ou_gpkg(as_duas, tmp_path):
    _, _, _, raiz = as_duas
    assert localizar_fonte(RAW / UF / SNAP).suffix == ".shp"
    assert localizar_fonte(raiz / UF / "2026-12-17").suffix == ".gpkg"
    with pytest.raises(FileNotFoundError):
        localizar_fonte(tmp_path)


def test_gpkg_no_mesmo_esquema_e_mesmos_ids(as_duas):
    antigo, novo, rel, _ = as_duas
    assert list(novo.columns) == list(antigo.columns)
    assert novo.crs.to_epsg() == 4674
    assert rel["formato"] == "gpkg"
    assert rel["mapeamento_gpkg"]["crs_declarado_no_arquivo"] == "EPSG:4326"
    assert (novo["cod_tema"] == "AREA_IMOVEL").all()
    assert (novo["num_retific"] == 2).all()
    assert antigo["num_retific"].isna().all()
    # mesmo conteudo nas duas fontes: mesmo id_registro, mesmas datas e textos
    a = antigo.sort_values("id_registro").reset_index(drop=True)
    b = novo.sort_values("id_registro").reset_index(drop=True)
    assert a["id_registro"].tolist() == b["id_registro"].tolist()
    assert a["des_condic"].tolist() == b["des_condic"].tolist()
    assert a["dat_atuali"].tolist() == b["dat_atuali"].tolist()
    assert rel["datas_invalidas"] == {"dat_criaca": 0, "dat_atuali": 0}


def test_gpkg_e_shp_juntos_e_ambiguo(tmp_path):
    d = tmp_path / UF / "2026-12-17"
    shutil.copytree(RAW / UF / SNAP / "area_imovel", d / "area_imovel")
    (d / "GO_AREA_IMOVEL.gpkg").write_bytes(b"")
    with pytest.raises(FileNotFoundError):
        localizar_fonte(d)


def test_hilbert_com_geometria_nula_vai_para_o_fim():
    from shapely.geometry import box

    from car_aberto.ingestao.para_geoparquet import ordenar_hilbert

    g = gpd.GeoDataFrame(
        {"id": ["nula", "b", "a"]},
        geometry=[None, box(10, 10, 11, 11), box(0, 0, 1, 1)],
        crs=4674,
    )
    out = ordenar_hilbert(g)
    assert out["id"].iloc[-1] == "nula"
    assert set(out["id"].iloc[:2]) == {"a", "b"}
