"""API estatica e filtro de mudanca de situacao, sem rede, sobre a fixture em dois snapshots."""

import json
import shutil

import pytest

from car_aberto import cli
from car_aberto.api.estatica import (
    CRS_URI,
    Gerador,
    chave_codigo,
    codigo_da_chave,
    snapshots_disponiveis,
)
from car_aberto.historico.diff import comparar, dir_eventos, gravar_eventos
from car_aberto.ingestao.carregar_uf import gerar_id_registro
from car_aberto.ingestao.para_geoparquet import dir_saida
from car_aberto.log.checkpoint import Assinante, gerar_chave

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


def test_saida_deterministica(lago):
    assert dict(lago["ger"].gerar()) == lago["saida"]


def test_historico_com_eventos_e_provas_verificaveis(lago):
    h = lago["docs"][f"imoveis/{chave_codigo(lago['mudou'])}/historico.json"]
    tipos = {e["tipo_evento"] for e in h["eventos"]}
    assert {"mudanca_ind_status", "mudanca_des_condic"} <= tipos
    assert [s["snapshot"] for s in h["snapshots"]] == [ANT, ATU]
    assert set(h["provas"]) == {ANT, ATU}
    for s in (ANT, ATU):
        r = cli.verificar(h["provas"][s], lago["pub"])
        assert r["tipo"] == "presenca" and r["data_snapshot"] == s


def test_prova_igual_a_do_cli(lago):
    h = lago["docs"][f"imoveis/{chave_codigo(lago['mudou'])}/historico.json"]
    esperado = cli.provar("go", ATU, lago["mudou"], lago["dir_parquet"], lago["dir_log"])
    assert h["provas"][ATU] == json.loads(json.dumps(esperado))


def test_imovel_novo_tem_prova_de_ausencia_no_anterior(lago):
    h = lago["docs"][f"imoveis/{chave_codigo(lago['novo'])}/historico.json"]
    assert h["snapshots"][0]["presente"] is False
    assert cli.verificar(h["provas"][ANT], lago["pub"])["tipo"] == "ausencia"
    assert any(e["tipo_evento"] == "novo" for e in h["eventos"])


def test_sem_log_nao_ha_provas(lago, tmp_path):
    ger = Gerador("go", URL, dir_parquet=lago["dir_parquet"], dir_log=tmp_path / "vazio")
    saida = dict(ger.gerar())
    h = json.loads(saida[f"imoveis/{chave_codigo(lago['mudou'])}/historico.json"])
    assert h["provas"] == {}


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
    lago["ger"].gravar(tmp_path / "api")
    assert alvo.stat().st_mtime_ns == mtime
