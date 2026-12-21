"""API estatica e filtro de mudanca de situacao, sem rede, sobre a fixture em dois snapshots."""

import json
import shutil

import geopandas as gpd
import pytest
import shapely

from car_aberto import cli
from car_aberto.api.estatica import (
    CRS_URI,
    Gerador,
    chave_codigo,
    codigo_da_chave,
    geojson_arredondado,
    ler_manifest_local,
    snapshots_disponiveis,
)
from car_aberto.historico.diff import comparar, dir_eventos, gravar_eventos
from car_aberto.ingestao.carregar_uf import gerar_id_registro
from car_aberto.ingestao.para_geoparquet import dir_saida
from car_aberto.log.checkpoint import Assinante, gerar_chave
from car_aberto.log.merkle import ProvaInvalida

ANT, ATU = "2026-10-01", "2026-11-01"
URL = "https://exemplo.test"
ORIGEM = "teste.local/car-aberto"


@pytest.fixture(scope="module")
def chaves():
    priv, pub = gerar_chave(ORIGEM)
    return Assinante.de_texto(priv), pub


@pytest.fixture(scope="module")
def lago(base, chaves, tmp_path_factory):
    """ATU e a fixture; ANT e a fixture com o 1o imovel em outra situacao e sem o ultimo."""
    raiz = tmp_path_factory.mktemp("api")
    dir_parquet = raiz / "parquet"
    shutil.copytree(
        dir_saida("go", ATU, base["raiz"] / "parquet"), dir_saida("go", ATU, dir_parquet)
    )
    atu = base["gdf"]
    ant = atu.iloc[:-1].copy()
    i0 = ant.index[0]
    ant.loc[i0, "ind_status"] = "PE" if ant.loc[i0, "ind_status"] != "PE" else "AT"
    ant.loc[i0, "des_condic"] = "Em analise"
    ant["id_registro"] = gerar_id_registro(ant)
    destino = dir_saida("go", ANT, dir_parquet)
    destino.mkdir(parents=True)
    ant.to_parquet(destino / "part-0.parquet")
    ev = comparar(ant, atu, ANT, ATU)
    gravar_eventos(ev, dir_eventos("go", ANT, ATU, dir_parquet / "eventos"))
    dir_log = raiz / "log"
    kw = {"dir_parquet": dir_parquet, "dir_raw": raiz / "sem_raw", "dir_log": dir_log}
    cli.publicar("go", ANT, chaves[0], fonte="fixture", **kw)
    cli.publicar("go", ATU, chaves[0], fonte="fixture", **kw)
    ger = Gerador("go", URL + "/", dir_parquet=dir_parquet, dir_log=dir_log)
    saida = dict(ger.gerar())
    return {
        "ger": ger,
        "saida": saida,
        "docs": {k: json.loads(v) for k, v in saida.items()},
        "ant": ant,
        "atu": atu,
        "mudou": atu.loc[i0, "cod_imovel"],
        "novo": atu.iloc[-1]["cod_imovel"],
        "dir_parquet": dir_parquet,
        "dir_log": dir_log,
        "raiz": raiz,
        "pub": chaves[1],
    }


def test_chave_codigo_reversivel_e_segura():
    cod = "GO-5201504-9FA76279EE1546DD84D63EBB8B93E240"
    assert chave_codigo(cod) == cod
    for estranho in ["GO-1/../x", "a b?c#d", "SÃO_%2F", "x.json"]:
        k = chave_codigo(estranho)
        assert all(c.isalnum() or c in "-_" for c in k)
        assert codigo_da_chave(k) == estranho


def test_snapshots_disponiveis(lago):
    assert snapshots_disponiveis("go", lago["dir_parquet"]) == [ANT, ATU]


def test_documentos_fixos_e_links(lago):
    d = lago["docs"]
    rels = {li["rel"] for li in d["index.json"]["links"]}
    assert {"self", "conformance", "data"} <= rels
    assert all(li["href"].startswith(URL + "/api/") for li in d["index.json"]["links"][:3])
    assert any("ogcapi-features-1" in c for c in d["conformance.json"]["conformsTo"])
    col = d["collections/imoveis.json"]
    assert d["collections.json"]["collections"][0]["id"] == "imoveis"
    assert col["storageCrs"] == CRS_URI
    assert col["numeroRegistros"] == len(lago["atu"])
    parquet = [li for li in col["links"] if li["type"] == "application/vnd.apache.parquet"]
    assert [li["href"].split("snapshot=")[1][:10] for li in parquet] == [ANT, ATU]


def test_um_arquivo_por_imovel_com_feature_atual(lago):
    cods = set(lago["atu"]["cod_imovel"])
    itens = {
        k for k in lago["docs"] if k.startswith("imoveis/") and not k.endswith("historico.json")
    }
    assert len(itens) == len(cods)
    linha = lago["atu"][lago["atu"]["cod_imovel"] == lago["mudou"]].iloc[0]
    doc = lago["docs"][f"imoveis/{chave_codigo(lago['mudou'])}.json"]
    feats = doc["features"] if doc["type"] == "FeatureCollection" else [doc]
    f = next(x for x in feats if x["id"] == linha["id_registro"])
    assert f["geometry"]["type"] == "MultiPolygon"
    assert f["properties"]["ind_status"] == linha["ind_status"]
    assert doc["coordRefSys"] == CRS_URI
    assert doc["presente_no_ultimo_snapshot"] is True
    assert "nao substitui" in doc["metadados"]["aviso"]


def _casas(x: float) -> int:
    t = repr(x)
    return len(t.split(".")[1]) if "." in t else 0


def _coords(obj):
    if isinstance(obj, (int, float)):
        yield obj
    else:
        for o in obj:
            yield from _coords(o)


def test_geojson_da_ficha_com_seis_casas(lago):
    for k, doc in lago["docs"].items():
        if not k.startswith("imoveis/") or k.endswith("historico.json"):
            continue
        feats = doc["features"] if doc["type"] == "FeatureCollection" else [doc]
        for f in feats:
            assert max(_casas(c) for c in _coords(f["geometry"]["coordinates"])) <= 6


def test_geojson_arredondado_valido_e_sem_residuo():
    g = shapely.MultiPolygon(
        [
            shapely.Polygon(
                [(-52.3711429999, -18.7674550001), (-52.3, -18.7674550001), (-52.3, -18.7)]
            )
        ]
    )
    txt = geojson_arredondado([g, None])
    assert txt[1] is None
    gj = json.loads(txt[0])
    assert gj["type"] == "MultiPolygon"
    assert max(_casas(c) for c in _coords(gj["coordinates"])) <= 6
    assert -52.371143 in list(_coords(gj["coordinates"]))
    assert shapely.from_geojson(txt[0]).is_valid


def test_geojson_poligono_que_colapsa_nao_some():
    fino = shapely.MultiPolygon([shapely.Polygon([(0, 0), (1e-7, 0), (1e-7, 1e-7), (0, 1e-7)])])
    gj = json.loads(geojson_arredondado([fino])[0])
    assert gj["coordinates"], "poligono abaixo da grade deve cair no arredondamento ponto a ponto"


def test_saida_deterministica(lago):
    assert dict(lago["ger"].gerar()) == lago["saida"]


def _hist(lago, cod):
    return lago["docs"][f"imoveis/{chave_codigo(cod)}/historico.json"]


def test_historico_com_versoes_alteracoes_e_dicas_sem_prova_embutida(lago):
    h = _hist(lago, lago["mudou"])
    assert "provas" not in h
    alt = h["alteracoes"]
    assert len(alt) == 1 and alt[0]["principal"] == "mudanca_ind_status"
    assert {m["tipo"] for m in alt[0]["mudancas"]} >= {"mudanca_ind_status", "mudanca_des_condic"}
    v = h["versoes"]
    assert [(x["desde"], x["ate"]) for x in v] == [(ANT, ANT), (ATU, None)]
    assert set(h["log"]) == {ANT, ATU}
    assert h["log"][ATU]["checkpoint"] == "log/checkpoints/2.txt"
    assert h["log"][ANT]["indice_log"] == 0 and h["log"][ANT]["folhas"] >= 1


def test_historico_de_imovel_sem_mudanca(lago):
    contagem = lago["atu"]["cod_imovel"].value_counts()
    cod = next(
        c
        for c in lago["atu"]["cod_imovel"]
        if c not in (lago["mudou"], lago["novo"]) and contagem[c] == 1
    )
    h = _hist(lago, cod)
    assert h["alteracoes"] == []
    assert [(x["desde"], x["ate"]) for x in h["versoes"]] == [(ANT, None)]
    assert set(h["log"]) == {ANT}  # dica so onde a versao apareceu


def test_imovel_novo(lago):
    h = _hist(lago, lago["novo"])
    assert h["alteracoes"][0]["principal"] == "novo"
    assert [x["desde"] for x in h["versoes"]] == [ATU]


def test_sem_log_nao_ha_dicas(lago, tmp_path):
    ger = Gerador("go", URL, dir_parquet=lago["dir_parquet"], dir_log=tmp_path / "vazio")
    saida = dict(ger.gerar())
    h = json.loads(saida[f"imoveis/{chave_codigo(lago['mudou'])}/historico.json"])
    assert h["log"] == {}


class BucketLocal:
    """Simula a URL publica: log/ vem de data/log e api/ dos documentos gerados."""

    def __init__(self, dir_log, docs, adulterar=None):
        self.dir_log, self.docs, self.adulterar = dir_log, docs, adulterar
        self.requisicoes = self.bytes = 0

    def __call__(self, caminho, obrigatorio=True):
        self.requisicoes += 1
        dado = None
        if caminho.startswith("api/"):
            dado = self.docs.get(caminho.removeprefix("api/"))
        elif caminho.startswith("log/"):
            arq = self.dir_log / caminho.removeprefix("log/")
            dado = arq.read_bytes() if arq.exists() else None
        if dado is not None and self.adulterar and self.adulterar[0] in caminho:
            dado = self.adulterar[1](dado)
        if dado is None and obrigatorio:
            raise FileNotFoundError(caminho)
        self.bytes += len(dado or b"")
        return dado


def _registros(lago):
    def ler(uf, snap, cod):
        gdf = gpd.read_parquet(dir_saida(uf, snap, lago["dir_parquet"]))
        return [cli.registro_json(r) for r in gdf[gdf.cod_imovel == cod].to_dict("records")]

    return ler


def _verificar(lago, cod, baixar=None):
    return cli.verificar_remoto(
        URL,
        "go",
        cod,
        None,
        lago["pub"],
        baixar or BucketLocal(lago["dir_log"], lago["saida"]),
        _registros(lago),
    )


def test_verificar_pelos_tiles_presenca_e_ausencia(lago):
    r = _verificar(lago, lago["mudou"])
    assert [(x["data_snapshot"], x["tipo"], x["dica_de_indice"]) for x in r] == [
        (ANT, "presenca", True),
        (ATU, "presenca", True),
    ]
    r = _verificar(lago, lago["novo"])
    assert [(x["data_snapshot"], x["tipo"]) for x in r] == [(ANT, "ausencia"), (ATU, "presenca")]
    assert r[0]["dica_de_indice"] is False  # sem dica: busca binaria nos tiles de entradas


def test_prova_pelos_tiles_igual_a_do_cli(lago):
    from car_aberto.log.remoto import montar_prova

    b = BucketLocal(lago["dir_log"], lago["saida"])
    prova, _ = montar_prova(URL, "go", ATU, lago["mudou"], None, b, _registros(lago))
    esperado = cli.provar("go", ATU, lago["mudou"], lago["dir_parquet"], lago["dir_log"])
    assert {k: prova[k] for k in esperado} == json.loads(json.dumps(esperado))


def test_tile_adulterado_falha(lago):
    def troca(d):
        return d[:40] + bytes([d[40] ^ 1]) + d[41:]

    b = BucketLocal(
        lago["dir_log"], lago["saida"], adulterar=(f"snapshots/go/{ATU}/tile/0/", troca)
    )
    with pytest.raises((ProvaInvalida, ValueError)):
        _verificar(lago, lago["mudou"], b)


def test_imovel_que_nao_existe_tem_ausencia_nos_dois(lago):
    r = _verificar(lago, "GO-0000000-00000000000000000000000000000000")
    assert {x["tipo"] for x in r} == {"ausencia"}


def test_incremental_so_regrava_o_que_mudou(lago, tmp_path):
    destino = tmp_path / "api"
    so_ant = Gerador(
        "go", URL, dir_parquet=lago["dir_parquet"], dir_log=lago["dir_log"], snapshots=[ANT]
    )
    r0 = so_ant.gravar(destino)
    assert r0["escritos"] == r0["arquivos"]
    antes = ler_manifest_local(destino)
    r1 = lago["ger"].gravar(destino, antes)
    depois = ler_manifest_local(destino)
    mudaram = {k for k in depois if antes.get(k) != depois[k]}
    hist = {k for k in mudaram if k.endswith("historico.json")}
    esperados = {
        f"api/imoveis/{chave_codigo(c)}/historico.json" for c in (lago["mudou"], lago["novo"])
    }
    assert hist == esperados
    assert r1["escritos"] == len(mudaram)
    assert r1["escritos"] < r1["arquivos"] / 2
    # sem mudanca nenhuma: nada a escrever
    assert lago["ger"].gravar(destino, depois)["escritos"] == 0


def test_objeto_que_sumiu_e_removido(lago, tmp_path):
    destino = tmp_path / "api"
    r = lago["ger"].gravar(destino)
    fantasma = destino / "imoveis" / "GO-FANTASMA.json"
    fantasma.write_text("{}", encoding="utf-8")
    m = {**ler_manifest_local(destino), "api/imoveis/GO-FANTASMA.json": "0" * 64}
    r = lago["ger"].gravar(destino, m)
    assert r["removidos"] == 1 and not fantasma.exists()
    assert json.loads((destino / "_manifest.json").read_text(encoding="utf-8"))["removidos"] == [
        "api/imoveis/GO-FANTASMA.json"
    ]


def test_filtro_mudou_situacao(lago):
    f = lago["docs"]["filtros/mudou_situacao_ultimo_mes.json"]
    assert (f["snapshot_anterior"], f["snapshot_atual"]) == (ANT, ATU)
    assert f["dias_entre_snapshots"] == 31
    assert [i["cod_imovel"] for i in f["imoveis"]] == [lago["mudou"]]
    assert f["numeroImoveis"] == 1
    assert {m["campo"] for m in f["imoveis"][0]["mudancas"]} == {"ind_status", "des_condic"}
    assert f["imoveis"][0]["href"] in {
        f"{URL}/api/{k}" for k in lago["docs"] if k.startswith("imoveis/")
    }
    # o imovel novo nao mudou de situacao: so apareceu
    assert lago["novo"] not in {i["cod_imovel"] for i in f["imoveis"]}


def test_gravar_e_regravar(lago, tmp_path):
    r = lago["ger"].gravar(tmp_path / "api")
    assert r["arquivos"] == len(lago["saida"])
    alvo = tmp_path / "api" / "index.json"
    mtime = alvo.stat().st_mtime_ns
    assert lago["ger"].gravar(tmp_path / "api")["escritos"] == 0
    assert alvo.stat().st_mtime_ns == mtime


def test_sem_troca_de_fonte_sem_aviso(lago):
    hist = lago["docs"][f"imoveis/{chave_codigo(lago['mudou'])}/historico.json"]
    assert "aviso_fonte" not in hist
    assert all("troca_de_fonte" not in a for a in hist["alteracoes"])
    assert "aviso_fonte" not in lago["docs"]["filtros/mudou_situacao_ultimo_mes.json"]


def test_troca_de_fonte_marca_alteracao_historico_e_filtro(lago, monkeypatch):
    from car_aberto import config
    from car_aberto.api.filtros import mudou_situacao

    monkeypatch.setattr(config, "INICIO_FONTE_GPKG", ATU)
    ger = lago["ger"]
    versoes, _ = ger._versoes()
    cod = lago["mudou"]
    eventos = ger._eventos()
    ev = [r for r in eventos.to_dict("records") if r["cod_imovel"] == cod]
    hist = ger.historico(cod, versoes[cod], ev, {})
    assert "consulta.car.gov.br" in hist["aviso_fonte"]
    assert all(a["troca_de_fonte"] for a in hist["alteracoes"])
    assert "aviso_fonte" in mudou_situacao(ger, eventos)
    inalterado = next(c for c, v in versoes.items() if len(v) == 1)
    assert "aviso_fonte" not in ger.historico(inalterado, versoes[inalterado], None, {})
