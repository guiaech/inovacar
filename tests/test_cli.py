"""Publicar, provar e verificar de ponta a ponta na fixture, com os testes negativos."""

import copy
import json
import os
import shutil

import pytest

from car_aberto import cli
from car_aberto.ingestao.para_geoparquet import dir_saida
from car_aberto.log.checkpoint import Assinante, gerar_chave
from car_aberto.log.merkle import ProvaInvalida

ORIGEM = "teste.local/car-aberto"
SNAP2 = "2026-12-01"


@pytest.fixture(scope="module")
def chaves():
    priv, pub = gerar_chave(ORIGEM)
    return Assinante.de_texto(priv), pub


@pytest.fixture(scope="module")
def lago(base, chaves, tmp_path_factory):
    """Fixture publicada como 2026-11-01 e uma copia alterada como 2026-12-01."""
    raiz = tmp_path_factory.mktemp("publicado")
    dir_parquet = raiz / "parquet"
    shutil.copytree(
        dir_saida("go", "2026-11-01", base["raiz"] / "parquet"),
        dir_saida("go", "2026-11-01", dir_parquet),
    )
    destino = dir_saida("go", SNAP2, dir_parquet)
    destino.mkdir(parents=True)
    gdf = base["gdf"].copy()
    gdf.loc[gdf.index[0], "num_area"] = gdf.loc[gdf.index[0], "num_area"] + 1
    gdf.to_parquet(destino / "parte.parquet")
    dir_log = raiz / "log"
    kw = {"dir_parquet": dir_parquet, "dir_raw": raiz / "sem_raw", "dir_log": dir_log}
    r1 = cli.publicar("go", "2026-11-01", chaves[0], fonte="fixture", **kw)
    r2 = cli.publicar("go", SNAP2, chaves[0], fonte="fixture alterada", **kw)
    return {"dir_parquet": dir_parquet, "dir_log": dir_log, "r1": r1, "r2": r2, "gdf": base["gdf"]}


def _prova(lago, cod, snap="2026-11-01"):
    return cli.provar("go", snap, cod, lago["dir_parquet"], lago["dir_log"])


def test_publicar(lago):
    assert lago["r1"]["registros"] == len(lago["gdf"])
    assert lago["r2"]["tamanho_do_log"] == 2
    assert lago["r1"]["raiz_snapshot"] != lago["r2"]["raiz_snapshot"]
    assert (lago["dir_log"] / "checkpoints" / "1.txt").exists()


def test_publicar_duas_vezes_recusa(lago, chaves):
    with pytest.raises(ValueError):
        cli.publicar("go", "2026-11-01", chaves[0], lago["dir_parquet"], None, lago["dir_log"])


def test_prova_de_presenca_verifica_offline(lago, chaves):
    cod = lago["gdf"]["cod_imovel"].iloc[10]
    prova = json.loads(json.dumps(_prova(lago, cod)))
    r = cli.verificar(prova, chaves[1])
    assert r["tipo"] == "presenca" and r["versoes"] >= 1 and r["tamanho_do_log"] == 2


def test_codigo_repetido_traz_todas_as_versoes(lago, chaves):
    cont = lago["gdf"]["cod_imovel"].value_counts()
    cod = cont.index[0]
    assert cont.iloc[0] >= 2
    prova = _prova(lago, cod)
    assert len(prova["registros"]) == cont.iloc[0]
    assert cli.verificar(prova, chaves[1])["versoes"] == cont.iloc[0]


def test_prova_de_ausencia(lago, chaves):
    r = cli.verificar(_prova(lago, "GO-0000000-NAOEXISTE"), chaves[1])
    assert r["tipo"] == "ausencia" and r["versoes"] == 0


def test_segundo_snapshot(lago, chaves):
    cod = lago["gdf"]["cod_imovel"].iloc[0]
    assert cli.verificar(_prova(lago, cod, SNAP2), chaves[1])["data_snapshot"] == SNAP2


def test_registro_alterado_falha(lago, chaves):
    prova = _prova(lago, lago["gdf"]["cod_imovel"].iloc[20])
    for campo, valor in [("num_area", 1.0), ("ind_status", "CA"), ("dat_atuali", "2000-01-01")]:
        ruim = copy.deepcopy(prova)
        ruim["registros"][0][campo] = valor
        with pytest.raises(ProvaInvalida):
            cli.verificar(ruim, chaves[1])
    ruim = copy.deepcopy(prova)
    ruim["registros"] = []
    with pytest.raises(ProvaInvalida):
        cli.verificar(ruim, chaves[1])


def test_prova_adulterada_falha(lago, chaves):
    prova = _prova(lago, lago["gdf"]["cod_imovel"].iloc[30])
    ruim = copy.deepcopy(prova)
    h = ruim["log"]["caminho"][0]
    ruim["log"]["caminho"][0] = ("f" if h[0] != "f" else "e") + h[1:]
    with pytest.raises(ProvaInvalida):
        cli.verificar(ruim, chaves[1])
    ruim = copy.deepcopy(prova)
    ruim["compromisso"]["contagem"] += 1
    with pytest.raises(ProvaInvalida):
        cli.verificar(ruim, chaves[1])
    ruim = copy.deepcopy(prova)
    ruim["snapshot"]["folhas"][0]["caminho"].pop()
    with pytest.raises(ProvaInvalida):
        cli.verificar(ruim, chaves[1])


def test_checkpoint_com_assinatura_errada_falha(lago, chaves):
    prova = _prova(lago, lago["gdf"]["cod_imovel"].iloc[40])
    outra_priv, outra_pub = gerar_chave(ORIGEM)
    with pytest.raises(ProvaInvalida):
        cli.verificar(prova, outra_pub)
    ruim = copy.deepcopy(prova)
    texto = ruim["checkpoint"].split("\n\n")[0] + "\n"
    ruim["checkpoint"] = Assinante.de_texto(outra_priv).assinar(texto)
    with pytest.raises(ProvaInvalida):
        cli.verificar(ruim, chaves[1])


def test_consistencia_e_log_reescrito(lago, chaves, tmp_path):
    ok = cli.provar_consistencia(1, lago["dir_log"])
    assert cli.verificar(ok, chaves[1]) == {"tipo": "consistencia", "de": 1, "para": 2}

    copia = tmp_path / "log"
    shutil.copytree(lago["dir_log"], copia)
    arq = copia / "entradas.jsonl"
    linhas = arq.read_text(encoding="utf-8").splitlines()
    linhas[0] = linhas[0].replace('"fonte":"fixture"', '"fonte":"reescrita"')
    arq.write_text("\n".join(linhas) + "\n")
    from car_aberto.log.checkpoint import LogGlobal

    log = LogGlobal(copia, ORIGEM)
    log.gravar_checkpoint(chaves[0].assinar(log.texto_checkpoint()))
    reescrito = cli.provar_consistencia(1, copia)
    with pytest.raises(ProvaInvalida):
        cli.verificar(reescrito, chaves[1])


def test_cli_verificar_por_arquivo(lago, chaves, tmp_path, capsys):
    prova = _prova(lago, lago["gdf"]["cod_imovel"].iloc[5])
    arq, chave = tmp_path / "prova.json", tmp_path / "chave.txt"
    arq.write_text(json.dumps(prova))
    chave.write_text(chaves[1] + "\n")
    assert cli.main(["verificar", str(arq), "--chave", str(chave)]) == 0
    prova["registros"][0]["num_area"] = 0.5
    arq.write_text(json.dumps(prova))
    assert cli.main(["verificar", str(arq), "--chave", str(chave)]) == 2


def test_cli_chave_nao_sobrescreve(tmp_path):
    priv, pub = tmp_path / "priv", tmp_path / "pub.txt"
    assert cli.main(["chave", "--nome", ORIGEM, "--arquivo", str(priv), "--publica", str(pub)]) == 0
    if os.name != "nt":  # no Windows chmod so controla somente-leitura
        assert oct(priv.stat().st_mode)[-3:] == "600"
    Assinante.de_texto(priv.read_text())
    assert cli.main(["chave", "--arquivo", str(priv), "--publica", str(pub)]) == 1


def test_verificar_recusa_carimbo_de_outro_checkpoint(lago, chaves):
    from pathlib import Path

    tsr = (Path(__file__).parent / "fixtures" / "carimbo" / "resposta.tsr").read_bytes()
    cod = lago["gdf"]["cod_imovel"].iloc[0]
    with pytest.raises(ProvaInvalida, match="messageImprint"):
        cli.verificar(_prova(lago, cod), chaves[1], tsr)
    assert cli.verificar(_prova(lago, cod), chaves[1])["carimbo"] is None
