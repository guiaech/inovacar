"""Mede o tamanho da prova e o tempo de verificacao offline num snapshot ja publicado.

Uso (na maquina com o lago): uv run python scripts/medir_prova.py --uf go --snapshot 2026-11-01
Com --fixture: publica a fixture de testes num diretorio temporario com uma chave descartavel
e mede ali. Com --sintetico N: monta uma arvore de N folhas aleatorias (tamanho de GO: 246211) e
mede o tempo de montagem, o tamanho do caminho e a verificacao da prova de snapshot.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import tempfile
import time
from pathlib import Path

import pandas as pd

from car_aberto import cli, config
from car_aberto.ingestao.para_geoparquet import converter, dir_saida
from car_aberto.log.checkpoint import Assinante, gerar_chave
from car_aberto.log.snapshot import Snapshot, verificar_prova_snapshot

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "raw"


def medir(uf, snapshot, dir_parquet, dir_log, chave_publica, amostra, publicacao=None):
    gdf = pd.read_parquet(dir_saida(uf, snapshot, dir_parquet), columns=["cod_imovel"])
    cods = sorted(set(gdf["cod_imovel"]))
    rnd = random.Random(1)
    escolhidos = rnd.sample(cods, min(amostra, len(cods)))
    tamanhos, tempos, sem_registro = [], [], []
    for cod in escolhidos:
        prova = cli.provar(uf, snapshot, cod, dir_parquet, dir_log)
        texto = json.dumps(prova, ensure_ascii=False)
        tamanhos.append(len(texto.encode()))
        sem_registro.append(len(json.dumps({**prova, "registros": []}).encode()))
        t0 = time.perf_counter()
        cli.verificar(json.loads(texto), chave_publica)
        tempos.append((time.perf_counter() - t0) * 1000)
    snap = Snapshot.ler(cli.dir_snapshot_log(uf, snapshot, dir_log) / "folhas.parquet")
    return {
        "uf": uf,
        "snapshot": snapshot,
        "registros_no_snapshot": snap.tamanho,
        "provas_medidas": len(escolhidos),
        "prova_bytes_mediana": statistics.median(tamanhos),
        "prova_bytes_max": max(tamanhos),
        "prova_sem_registro_bytes_mediana": statistics.median(sem_registro),
        "verificacao_ms_mediana": round(statistics.median(tempos), 2),
        "verificacao_ms_max": round(max(tempos), 2),
        "publicacao": publicacao,
    }


def sintetico(n: int, amostra: int) -> dict:
    rnd = random.Random(1)
    folhas = [
        (f"GO-{i:07d}-{rnd.getrandbits(128):032X}", f"{rnd.getrandbits(256):064x}")
        for i in range(n)
    ]
    t0 = time.perf_counter()
    snap = Snapshot(folhas)
    montar = time.perf_counter() - t0
    raiz = snap.raiz()
    tamanhos, tempos, caminhos = [], [], []
    for i in rnd.sample(range(n), min(amostra, n)):
        prova = snap.prova(folhas[i][0])
        tamanhos.append(len(json.dumps(prova).encode()))
        caminhos.append(len(prova["folhas"][0]["caminho"]))
        t1 = time.perf_counter()
        verificar_prova_snapshot(prova, raiz, n)
        tempos.append((time.perf_counter() - t1) * 1000)
    return {
        "folhas": n,
        "segundos_montar_arvore": round(montar, 2),
        "hashes_no_caminho_max": max(caminhos),
        "prova_snapshot_bytes_mediana": statistics.median(tamanhos),
        "verificacao_ms_mediana": round(statistics.median(tempos), 3),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--uf")
    ap.add_argument("--snapshot")
    ap.add_argument("--fixture", action="store_true")
    ap.add_argument("--sintetico", type=int)
    ap.add_argument("--amostra", type=int, default=50)
    a = ap.parse_args()
    if a.sintetico:
        res = sintetico(a.sintetico, a.amostra)
    elif a.fixture:
        tmp = Path(tempfile.mkdtemp())
        converter("go", "2026-11-01", dir_raw=FIXTURE, base=tmp / "parquet")
        priv, pub = gerar_chave("teste.local/car-aberto")
        pubr = cli.publicar(
            "go", "2026-11-01", Assinante.de_texto(priv), tmp / "parquet", FIXTURE, tmp / "log"
        )
        res = medir("go", "2026-11-01", tmp / "parquet", tmp / "log", pub, a.amostra, pubr)
    else:
        pub = config.ARQUIVO_CHAVE_PUBLICA.read_text(encoding="ascii").strip()
        res = medir(a.uf.lower(), a.snapshot, None, config.DIR_LOG, pub, a.amostra)
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
