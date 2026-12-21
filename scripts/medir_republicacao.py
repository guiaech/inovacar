"""Mede a republicacao incremental da API estatica com dado real.

Simula a chegada de um snapshot novo: calcula em memoria o manifest da API so com o snapshot
anterior (o que estaria publicado) e depois gera a API com os dois, gravando so o que difere
desse manifest, numa pasta vazia. Mede os tempos e conta o que mudou, o que ficou igual e o
que sumiu.
Grava em data/relatorios/republicacao_sim_{uf}.json.

Uso: uv run python scripts/medir_republicacao.py --uf go --anterior 2026-05-03 --atual 2026-11-01
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import time

from car_aberto import config
from car_aberto.api.estatica import Gerador, ler_manifest_local
from car_aberto.publicacao.r2 import ler_env


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--uf", default="go")
    ap.add_argument("--anterior", required=True)
    ap.add_argument("--atual", required=True)
    a = ap.parse_args()
    url = ler_env()["R2_PUBLIC_URL"]
    destino = config.DIR_DADOS / "api_simulacao"
    shutil.rmtree(destino, ignore_errors=True)

    t0 = time.perf_counter()
    antes = {
        f"api/{rel}": hashlib.sha256(d).hexdigest()
        for rel, d in Gerador(a.uf, url, snapshots=[a.anterior]).gerar()
    }
    t_ant = time.perf_counter() - t0

    t0 = time.perf_counter()
    r1 = Gerador(a.uf, url, snapshots=[a.anterior, a.atual]).gravar(destino, antes)
    t_atu = time.perf_counter() - t0
    depois = ler_manifest_local(destino)
    mudaram = [k for k in depois if antes.get(k) != depois[k]]
    out = {
        "uf": a.uf,
        "cenario": f"API publicada com {a.anterior}; chega {a.atual}",
        "manifest_anterior_em_memoria": {"objetos": len(antes), "segundos": round(t_ant, 1)},
        "geracao_incremental": {**r1, "segundos": round(t_atu, 1)},
        "mudaram_por_tipo": {
            "historico": sum(k.endswith("historico.json") for k in mudaram),
            "imovel": sum(
                k.startswith("api/imoveis/") and not k.endswith("historico.json") for k in mudaram
            ),
            "indices_e_filtro": sum(not k.startswith("api/imoveis/") for k in mudaram),
        },
    }
    saida = config.DIR_RELATORIOS / f"republicacao_sim_{a.uf}.json"
    saida.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    shutil.rmtree(destino, ignore_errors=True)


if __name__ == "__main__":
    main()
