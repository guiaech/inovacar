"""Resumo da tabela de eventos de um intervalo: contagens, transicoes, municipios e meses.

Grava docs/evidencias/historico_{uf}_{anterior}_{atual}.json e imprime tabelas em Markdown.
"""

from __future__ import annotations

import argparse
import json
import sys

import duckdb

from car_aberto import config
from car_aberto.historico.diff import (
    LIMIAR_AREA,
    LIMIAR_IOU,
    PISO_AREA_HA,
    PRIORIDADE,
    dir_eventos,
)
from car_aberto.ingestao.para_geoparquet import dir_saida


def consultar(con, sql: str) -> list[dict]:
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def resumir(uf: str, ant: str, atu: str) -> dict:
    e = f"read_parquet('{(dir_eventos(uf, ant, atu) / '*.parquet').as_posix()}')"
    atual = f"read_parquet('{(dir_saida(uf, atu) / '*.parquet').as_posix()}')"
    con = duckdb.connect()
    return {
        "uf": uf,
        "snapshot_anterior": ant,
        "snapshot_atual": atu,
        "metodo": {
            "limiar_area_relativo": LIMIAR_AREA,
            "piso_area_ha": PISO_AREA_HA,
            "limiar_iou": LIMIAR_IOU,
            "perimetro_substituido": "IoU 0",
            "agrupamento": "id_alteracao = par de registros no intervalo",
        },
        "total_eventos": consultar(con, f"SELECT count(*) n FROM {e}")[0]["n"],
        "total_alteracoes": consultar(con, f"SELECT count(DISTINCT id_alteracao) n FROM {e}")[0][
            "n"
        ],
        "alteracoes_por_tipo_principal": consultar(
            con,
            f"""WITH t AS (SELECT id_alteracao, min(list_position({PRIORIDADE}, tipo_evento)) p,
                                  count(*) n_eventos
                           FROM {e} GROUP BY 1)
                SELECT {PRIORIDADE}[p] AS principal, count(*) alteracoes,
                       sum(n_eventos) AS eventos
                FROM t GROUP BY 1 ORDER BY alteracoes DESC""",
        ),
        "eventos_por_alteracao": consultar(
            con,
            f"""SELECT n_eventos, count(*) alteracoes
                FROM (SELECT id_alteracao, count(*) n_eventos FROM {e} GROUP BY 1)
                GROUP BY 1 ORDER BY 1""",
        ),
        "imoveis_com_evento": consultar(con, f"SELECT count(DISTINCT cod_imovel) n FROM {e}")[0][
            "n"
        ],
        "por_tipo": consultar(
            con,
            f"""SELECT tipo_evento, escopo, count(*) n, count(data_provavel) com_data
                FROM {e} GROUP BY ALL ORDER BY n DESC""",
        ),
        "registros_alterados": consultar(
            con,
            f"""SELECT count(DISTINCT id_registro_atual) FILTER (
                         WHERE tipo_evento NOT IN ('novo', 'removido')) AS alterados,
                       count(DISTINCT id_registro_atual) FILTER (
                         WHERE tipo_evento IN ('mudanca_area', 'mudanca_geometria',
                                           'perimetro_substituido')) AS retificados,
                       count(DISTINCT id_registro_atual) FILTER (
                         WHERE tipo_evento = 'mudanca_ind_status') AS mudaram_situacao
                FROM {e}""",
        ),
        "transicoes_ind_status": consultar(
            con,
            f"""SELECT valor_anterior AS de, valor_atual AS para, count(*) n,
                       count(data_provavel) AS com_data,
                       round(100.0 * count(data_provavel) / count(*), 0) AS pct_com_data
                FROM {e} WHERE tipo_evento = 'mudanca_ind_status' GROUP BY ALL ORDER BY n DESC""",
        ),
        "transicoes_des_condic_top10": consultar(
            con,
            f"""SELECT valor_anterior AS de, valor_atual AS para, count(*) n FROM {e}
                WHERE tipo_evento = 'mudanca_des_condic' GROUP BY ALL ORDER BY n DESC LIMIT 10""",
        ),
        "municipios_top10": consultar(
            con,
            f"""SELECT municipio,
                  count(*) FILTER (WHERE tipo_evento <> 'mudanca_dat_atuali') AS eventos,
                  count(DISTINCT cod_imovel) AS imoveis
                FROM {e} GROUP BY 1 ORDER BY eventos DESC LIMIT 10""",
        ),
        "geometria_iou_abaixo_0_5": consultar(
            con,
            f"""SELECT count(*) n FROM {e} WHERE tipo_evento = 'mudanca_geometria'
                AND try_cast(valor_atual AS DOUBLE) < 0.5""",
        )[0]["n"],
        "novos_com_dat_criaca_anterior_ao_intervalo": consultar(
            con,
            f"""SELECT count(*) n FROM {e} e JOIN {atual} b ON b.id_registro = e.id_registro_atual
                WHERE e.tipo_evento = 'novo' AND b.dat_criaca < DATE '{ant}'""",
        )[0]["n"],
        "eventos_por_mes_provavel": consultar(
            con,
            f"""SELECT strftime(data_provavel, '%Y-%m') AS mes, count(*) n FROM {e}
                WHERE data_provavel IS NOT NULL GROUP BY 1 ORDER BY 1""",
        ),
    }


def tabela(linhas: list[dict]) -> str:
    if not linhas:
        return "(vazio)"
    cab = list(linhas[0])
    out = ["| " + " | ".join(cab) + " |", "|" + "---|" * len(cab)]
    out += ["| " + " | ".join(str(v) for v in r.values()) + " |" for r in linhas]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--uf", default="go")
    ap.add_argument("--anterior", required=True)
    ap.add_argument("--atual", required=True)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    r = resumir(a.uf, a.anterior, a.atual)
    from car_aberto.historico.diff import ARQUIVO_SUPRIMIDOS, dir_eventos

    sup = dir_eventos(a.uf, a.anterior, a.atual) / ARQUIVO_SUPRIMIDOS
    if sup.exists():
        r.update(json.loads(sup.read_text(encoding="utf-8")))
    saida = config.RAIZ / "docs" / "evidencias" / f"historico_{a.uf}_{a.anterior}_{a.atual}.json"
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text(
        json.dumps(r, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    for k, v in r.items():
        print(f"\n### {k}\n")
        print(tabela(v) if isinstance(v, list) else v)
    print(f"\n{saida}")


if __name__ == "__main__":
    main()
