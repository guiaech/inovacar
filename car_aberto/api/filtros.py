"""Filtros pre-calculados da API estatica.

mudou_situacao_ultimo_mes: imoveis cuja situacao (ind_status ou des_condic) mudou entre os dois
ultimos snapshots. E o exemplo do proprio briefing do Desafio 3 ("imoveis que mudaram de situacao
no ultimo mes"). Com a republicacao mensal do Sicar, os dois ultimos snapshots distam um mes; no
piloto GO distam seis (2026-05-03 a 2026-11-01), e o arquivo declara o intervalo real.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pandas as pd

from car_aberto import config
from car_aberto.historico.diff import cruza_troca_de_fonte

if TYPE_CHECKING:
    from car_aberto.api.estatica import Gerador

TIPOS_SITUACAO = ("mudanca_ind_status", "mudanca_des_condic")


def mudou_situacao(ger: Gerador, eventos: pd.DataFrame) -> dict:
    from car_aberto.api.estatica import AVISO_TROCA_FONTE, _valor, chave_codigo

    if len(ger.snapshots) < 2:
        ant, atu = None, ger.atual
        sel = pd.DataFrame()
    else:
        ant, atu = ger.snapshots[-2], ger.snapshots[-1]
        sel = (
            eventos[
                eventos["tipo_evento"].isin(TIPOS_SITUACAO)
                & (eventos["snapshot_anterior"] == ant)
                & (eventos["snapshot_atual"] == atu)
            ]
            if len(eventos)
            else pd.DataFrame()
        )
    itens = []
    if len(sel):
        for cod, g in sel.sort_values(["cod_imovel", "tipo_evento"], kind="stable").groupby(
            "cod_imovel", sort=True
        ):
            chave = chave_codigo(cod)
            primeiro = g.iloc[0]
            item = {
                "cod_imovel": cod,
                "municipio": _valor(primeiro["municipio"]),
                "cod_municipio_ibge": _valor(primeiro["cod_municipio_ibge"]),
                "ind_tipo": _valor(primeiro["ind_tipo"]),
                "mudancas": [
                    {
                        "campo": "ind_status"
                        if r["tipo_evento"] == TIPOS_SITUACAO[0]
                        else "des_condic",
                        "de": _valor(r["valor_anterior"]),
                        "para": _valor(r["valor_atual"]),
                        "id_registro": _valor(r["id_registro_atual"]),
                        "data_provavel": _valor(r["data_provavel"]),
                    }
                    for r in g.to_dict("records")
                ],
                "href": ger.url(f"imoveis/{chave}.json"),
                "historico": ger.url(f"imoveis/{chave}/historico.json"),
            }
            itens.append(item)
    por_campo = {
        "ind_status": int((sel["tipo_evento"] == TIPOS_SITUACAO[0]).sum()) if len(sel) else 0,
        "des_condic": int((sel["tipo_evento"] == TIPOS_SITUACAO[1]).sum()) if len(sel) else 0,
    }
    return {
        "filtro": "mudou_situacao_ultimo_mes",
        "descricao": (
            "Imoveis cuja situacao (ind_status ou des_condic) mudou entre os dois ultimos "
            "snapshots publicados. data_provavel vem de dat_atuali quando cai no intervalo."
        ),
        "snapshot_anterior": ant,
        "snapshot_atual": atu,
        "dias_entre_snapshots": (
            (pd.Timestamp(atu) - pd.Timestamp(ant)).days if ant is not None else None
        ),
        **(
            {"aviso_fonte": AVISO_TROCA_FONTE.format(inicio=config.INICIO_FONTE_GPKG)}
            if ant is not None and cruza_troca_de_fonte(ant, atu)
            else {}
        ),
        "numeroImoveis": len(itens),
        "mudancas_por_campo": por_campo,
        "imoveis": itens,
        "links": [
            {
                "href": ger.url("filtros/mudou_situacao_ultimo_mes.json"),
                "rel": "self",
                "type": "application/json",
            },
            {
                "href": ger.url("collections/imoveis.json"),
                "rel": "collection",
                "type": "application/json",
            },
        ],
        "metadados": ger.metadados(atu),
    }
