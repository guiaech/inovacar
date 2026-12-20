"""Benchmark remoto: as mesmas 20 consultas do bench_basico, lendo do bucket publico via httpfs.

Para cada consulta, numa conexao DuckDB nova (frio: sem cache de arquivo nem de metadado):
- bytes trafegados: soma do Content-Length das respostas HTTP registradas pelo log do proprio
  DuckDB (CALL enable_logging('HTTP')), com o numero de requisicoes e quantas foram Range;
- latencia a frio; e a quente, repetindo a consulta na mesma conexao (cache de arquivo do
  DuckDB ligado), com os bytes que ainda trafegaram.
Mede tambem GET simples na API estatica (imoveis/{cod}.json) para os 5 codigos.

Linha de base: baixar o zip da UF no Sicar (tamanho registrado no manifest).
Uso: uv run python scripts/bench_remoto.py [--uf go --snapshot 2026-11-01]
A URL publica vem de R2_PUBLIC_URL no .env. Credenciais de escrita nao sao usadas.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import platform
import statistics
import sys
import time
import urllib.request
from pathlib import Path

import duckdb
import geopandas as gpd
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bench_basico import consultas_tipicas, executar, p  # noqa: E402

from car_aberto import config  # noqa: E402
from car_aberto.api.estatica import chave_codigo  # noqa: E402
from car_aberto.consulta.duck import ConsultaCAR, Fonte  # noqa: E402
from car_aberto.publicacao.r2 import ler_env  # noqa: E402

AGENTE = "car-aberto-bench/0.1"


def conectar_http() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; INSTALL spatial; LOAD spatial;")
    con.execute("CALL enable_logging('HTTP')")
    return con


def trafego(con) -> dict:
    """Soma das respostas HTTP desde o ultimo truncate dos logs."""
    linhas = con.execute(
        "SELECT request.type, request.headers, response.status, response.headers "
        "FROM duckdb_logs_parsed('HTTP')"
    ).fetchall()
    n, rng, total = 0, 0, 0
    for tipo, req_h, _status, resp_h in linhas:
        n += 1
        req_h = dict(req_h or {})
        resp_h = dict(resp_h or {})
        if any(k.lower() == "range" for k in req_h):
            rng += 1
        if tipo != "HEAD":
            cl = next((v for k, v in resp_h.items() if k.lower() == "content-length"), 0)
            total += int(cl or 0)
    return {"requisicoes": n, "range": rng, "bytes": total}


def zerar(con) -> None:
    con.execute("CALL truncate_duckdb_logs()")


def get_api(url: str) -> tuple[int, float]:
    req = urllib.request.Request(url, headers={"User-Agent": AGENTE})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=30) as r:
        n = len(r.read())
    return n, (time.perf_counter() - t0) * 1000


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--uf", default="go")
    ap.add_argument("--snapshot", default="2026-11-01")
    a = ap.parse_args()

    url = ler_env()["R2_PUBLIC_URL"].rstrip("/")
    fonte = Fonte(base_imoveis=f"{url}/parquet", base_h3=f"{url}/h3", base_codigo=f"{url}/codigo")
    manifest = json.loads(
        (config.DIR_RAW / a.uf / a.snapshot / "manifest.json").read_text(encoding="utf-8")
    )
    zip_bytes = sum(
        x["bytes"]
        for x in manifest["arquivos"]
        if x["camada"] == "area_imovel" and x["arquivo"].endswith(".zip")
    )
    pq_arq = config.DIR_PARQUET / f"uf={a.uf}" / f"snapshot={a.snapshot}" / "part-0.parquet"
    gdf = gpd.read_parquet(pq_arq, columns=["cod_imovel", "geometry"])
    consultas = consultas_tipicas(gdf, np.random.default_rng(3))

    linhas = []
    for tipo, desc, args in consultas:
        con = conectar_http()
        c = ConsultaCAR(a.uf, a.snapshot, fonte=fonte, con=con)
        zerar(con)
        t0 = time.perf_counter()
        n = len(executar(c, tipo, args))
        t_frio = (time.perf_counter() - t0) * 1000
        frio = trafego(con)
        zerar(con)
        t0 = time.perf_counter()
        executar(c, tipo, args)
        t_quente = (time.perf_counter() - t0) * 1000
        quente = trafego(con)
        con.close()
        linhas.append(
            {
                "tipo": tipo,
                "consulta": desc,
                "linhas": n,
                "bytes_frio": frio["bytes"],
                "requisicoes_frio": frio["requisicoes"],
                "range_frio": frio["range"],
                "ms_frio": round(t_frio, 1),
                "bytes_quente": quente["bytes"],
                "requisicoes_quente": quente["requisicoes"],
                "ms_quente": round(t_quente, 1),
            }
        )
        print(
            f"{tipo:8s} {n:6d} linhas {frio['bytes'] / 1e6:7.2f} MB "
            f"{frio['requisicoes']:3d} req {t_frio:7.0f} ms frio {t_quente:6.0f} ms quente  {desc}"
        )

    api = []
    for _, _, args in consultas[:5]:
        alvo = f"{url}/api/imoveis/{chave_codigo(args['cod_imovel'])}.json"
        get_api(alvo)  # aquece conexao e DNS; a 1a medida fica separada abaixo
        n, ms = get_api(alvo)
        api.append({"bytes": n, "ms": round(ms, 1)})

    bf = [x["bytes_frio"] for x in linhas]
    f = [x["ms_frio"] for x in linhas]
    q = [x["ms_quente"] for x in linhas]
    resumo = {
        "uf": a.uf,
        "snapshot": a.snapshot,
        "data_medicao": dt.date.today().isoformat(),
        "origem": "bucket R2 publico (r2.dev), leitura por DuckDB httpfs com Range Requests",
        "cliente": f"DuckDB {duckdb.__version__}, {platform.system()}, rede domestica no Brasil",
        "zip_sicar_bytes": zip_bytes,
        "bytes_frio_mediana": int(statistics.median(bf)),
        "bytes_frio_max": max(bf),
        "bytes_frio_total_20": sum(bf),
        "fracao_mediana_do_zip": round(statistics.median(bf) / zip_bytes, 5),
        "requisicoes_frio_mediana": statistics.median(x["requisicoes_frio"] for x in linhas),
        "ms_frio_p50": round(p(f, 50), 1),
        "ms_frio_p95": round(p(f, 95), 1),
        "ms_quente_p50": round(p(q, 50), 1),
        "ms_quente_p95": round(p(q, 95), 1),
        "api_estatica_get": {
            "ms_p50": round(p([x["ms"] for x in api], 50), 1),
            "bytes_mediana": int(statistics.median(x["bytes"] for x in api)),
            "medidas": api,
        },
        "consultas": linhas,
    }
    config.DIR_RELATORIOS.mkdir(parents=True, exist_ok=True)
    saida = config.DIR_RELATORIOS / f"bench_remoto_{a.uf}_{resumo['data_medicao']}.json"
    saida.write_text(json.dumps(resumo, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in resumo.items() if k != "consultas"}, indent=2))
    print(saida)


if __name__ == "__main__":
    main()
