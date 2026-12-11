import copy

import pytest

from car_aberto.log.merkle import ProvaInvalida
from car_aberto.log.snapshot import Snapshot, folhas_de, verificar_prova_snapshot


@pytest.fixture(scope="module")
def snap(carregado):
    gdf, _ = carregado
    return Snapshot(folhas_de(gdf))


def _ok(s, cod):
    return verificar_prova_snapshot(s.prova(cod), s.raiz(), s.tamanho)


def test_raiz_nao_depende_da_ordem_das_linhas(carregado, snap):
    gdf, _ = carregado
    embaralhado = gdf.sample(frac=1, random_state=7)
    assert Snapshot(folhas_de(embaralhado)).raiz() == snap.raiz()
    assert Snapshot(folhas_de(gdf.iloc[::-1])).raiz() == snap.raiz()


def test_reingestao_mesma_raiz(snap):
    from pathlib import Path

    from car_aberto.ingestao.carregar_uf import carregar_uf

    raw = Path(__file__).parent / "fixtures" / "raw"
    gdf, _ = carregar_uf("go", "2026-11-01", dir_raw=raw)
    assert Snapshot(folhas_de(gdf)).raiz() == snap.raiz()


def test_mudar_um_campo_muda_a_raiz(carregado, snap):
    gdf, _ = carregado
    outro = gdf.copy()
    outro.loc[outro.index[0], "num_area"] = outro.loc[outro.index[0], "num_area"] + 0.01
    assert Snapshot(folhas_de(outro)).raiz() != snap.raiz()


def test_presenca_de_todos_os_codigos(carregado, snap):
    gdf, _ = carregado
    cont = gdf["cod_imovel"].value_counts()
    for cod, n in cont.items():
        assert len(_ok(snap, cod)) == n


def test_ausencia_antes_no_meio_e_depois(snap):
    primeiro, ultimo = snap.folhas[0][0], snap.folhas[-1][0]
    for cod in ["A", primeiro + "0", "ZZZ", ultimo + "Z"]:
        if cod in snap._cods:
            continue
        assert _ok(snap, cod) == []
    assert _ok(snap, "") == []


def test_gravar_e_ler(tmp_path, snap):
    arq = snap.gravar(tmp_path / "folhas.parquet")
    assert Snapshot.ler(arq).raiz() == snap.raiz()


def test_prova_adulterada(snap):
    cod = snap.folhas[50][0]
    p = snap.prova(cod)
    ruim = copy.deepcopy(p)
    h = ruim["folhas"][0]["caminho"][0]
    ruim["folhas"][0]["caminho"][0] = ("0" if h[0] != "0" else "1") + h[1:]
    with pytest.raises(ProvaInvalida):
        verificar_prova_snapshot(ruim, snap.raiz(), snap.tamanho)
    ruim = copy.deepcopy(p)
    ruim["folhas"][1]["id_versao"] = "0" * 64
    with pytest.raises(ProvaInvalida):
        verificar_prova_snapshot(ruim, snap.raiz(), snap.tamanho)


def test_esconder_vizinha_ou_versao_falha(snap):
    from collections import Counter

    repetido = next(c for c, n in Counter(snap._cods).items() if n >= 2)
    p = snap.prova(repetido)
    sem_vizinha = {**p, "folhas": p["folhas"][1:]}
    with pytest.raises(ProvaInvalida):
        verificar_prova_snapshot(sem_vizinha, snap.raiz(), snap.tamanho)
    sem_versao = {**p, "folhas": [p["folhas"][0], *p["folhas"][2:]]}
    with pytest.raises(ProvaInvalida):
        verificar_prova_snapshot(sem_versao, snap.raiz(), snap.tamanho)


def test_ausencia_falsa_de_codigo_existente(snap):
    cod = snap.folhas[80][0]
    p = snap.prova(cod)
    falsa = {**p, "folhas": [f for f in p["folhas"] if f["cod_imovel"] != cod]}
    with pytest.raises(ProvaInvalida):
        verificar_prova_snapshot(falsa, snap.raiz(), snap.tamanho)


def test_snapshot_vazio():
    s = Snapshot([])
    assert verificar_prova_snapshot(s.prova("GO-1"), s.raiz(), 0) == []
