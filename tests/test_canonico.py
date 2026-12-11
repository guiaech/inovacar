import datetime as dt
import math
from pathlib import Path

import shapely
from shapely.geometry import MultiPolygon, Polygon, box

from car_aberto import canonico
from car_aberto.canonico import (
    chave_conteudo,
    geometria_canonica,
    geometrias_canonicas,
    id_versao,
    ids_versao,
    serializar,
)
from car_aberto.ingestao.carregar_uf import carregar_uf

RAW = Path(__file__).parent / "fixtures" / "raw"

REG = {
    "cod_imovel": "GO-5200050-ABC",
    "cod_tema": "AREA_IMOVEL",
    "nom_tema": "Area do Imovel",
    "mod_fiscal": 1.25,
    "num_area": 10.5,
    "ind_status": "AT",
    "ind_tipo": "IRU",
    "des_condic": "Aguardando analise",
    "municipio": "Abadia de Goias",
    "cod_estado": "GO",
    "dat_criaca": dt.date(2020, 1, 2),
    "dat_atuali": dt.date(2026, 3, 4),
    "geometry": MultiPolygon([box(-49.0, -16.0, -48.99, -15.99)]),
}


def test_id_versao_sha256_completo():
    i = id_versao(REG)
    assert len(i) == 64 and int(i, 16) >= 0


def test_ordem_das_chaves_nao_importa():
    invertido = dict(reversed(list(REG.items())))
    assert id_versao(invertido) == id_versao(REG)


def test_dat_atuali_muda_versao_mas_nao_conteudo():
    outro = {**REG, "dat_atuali": dt.date(2026, 5, 6)}
    assert id_versao(outro) != id_versao(REG)
    assert chave_conteudo(outro) == chave_conteudo(REG)


def test_qualquer_campo_muda_versao():
    for campo, valor in [("num_area", 10.6), ("ind_status", "PE"), ("municipio", "Goiania")]:
        assert id_versao({**REG, campo: valor}) != id_versao(REG)


def test_nulos_explicitos_e_tipos():
    assert id_versao({**REG, "num_area": math.nan}) == id_versao({**REG, "num_area": None})
    assert id_versao({**REG, "num_area": -0.0}) == id_versao({**REG, "num_area": 0.0})
    assert id_versao({**REG, "dat_atuali": None}) != id_versao(REG)
    assert id_versao({**REG, "dat_atuali": "2026-03-04"}) == id_versao(REG)
    assert id_versao({**REG, "municipio": ""}) != id_versao({**REG, "municipio": None})


def test_texto_em_nfc():
    a = {**REG, "municipio": "Goiânia"}
    b = {**REG, "municipio": "Goiânia"}
    assert id_versao(a) == id_versao(b)


def test_prefixo_de_versao():
    assert serializar(REG).startswith(canonico.PREFIXO)


def test_geometria_canonica_idempotente_e_independe_da_ordem_dos_vertices():
    p = Polygon([(-49.0, -16.0), (-48.99, -16.0), (-48.99, -15.99), (-49.0, -15.99)])
    q = Polygon(list(p.exterior.coords)[::-1])
    a, b = geometria_canonica(p), geometria_canonica(q)
    assert isinstance(a, MultiPolygon)
    assert a.equals_exact(b, 0)
    assert geometria_canonica(a).equals_exact(a, 0)


def test_geometria_na_grade():
    g = geometria_canonica(box(-49.000000012, -16.0, -48.99, -15.99), grade=1e-7)
    xs = shapely.get_coordinates(g)[:, 0]
    assert all(abs(x * 1e7 - round(x * 1e7)) < 1e-6 for x in xs)


def test_geometria_invalida_corrigida():
    gravata = Polygon([(0, 0), (1, 1), (1, 0), (0, 1), (0, 0)])
    g = geometria_canonica(gravata)
    assert isinstance(g, MultiPolygon) and g.is_valid and len(g.geoms) == 2


def test_geometria_nula_ou_que_some_na_grade():
    assert geometrias_canonicas([None])[0] is None
    assert geometria_canonica(box(0, 0, 1e-9, 1e-9), grade=1e-7) is None


def test_reingestao_gera_ids_identicos(carregado):
    gdf1, _ = carregado
    gdf2, _ = carregar_uf("go", "2026-11-01", dir_raw=RAW)
    assert ids_versao(gdf1) == ids_versao(gdf2)
    assert list(gdf1["id_registro"]) == list(gdf2["id_registro"])


def test_geometria_do_lago_ja_canonica(carregado):
    gdf, _ = carregado
    assert ids_versao(gdf) == ids_versao(gdf, geometria_ja_canonica=True)
