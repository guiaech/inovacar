"""Prova sob demanda a partir da URL publica: baixa so os tiles necessarios e monta a prova no
formato car-aberto/prova/v1, verificada pelo mesmo cli.verificar da prova embutida.

Etapas, todas por GET estatico:
1. log/checkpoint (nota assinada) e, se houver, log/checkpoints/<N>.tsr (carimbo RFC 3161);
2. tiles do log global: entrada do snapshot e caminho de inclusao;
3. tiles da arvore do snapshot: folhas do codigo e vizinhas (localizadas pela dica de indice do
   historico.json ou por busca binaria nos tiles de entradas) e seus caminhos;
4. registros do codigo no GeoParquet, por Range Request (DuckDB httpfs), para recalcular id_versao.
Nada disso precisa ser confiavel: a verificacao confere tudo contra o checkpoint assinado.
"""

from __future__ import annotations

import base64
import json
import struct
from collections.abc import Callable

from car_aberto.canonico import VERSAO_ESQUEMA
from car_aberto.log.checkpoint import ler_checkpoint
from car_aberto.log.snapshot import PREFIXO_FOLHA
from car_aberto.log.tiles import ArvoreTiles, Baixador

VERSAO_PROVA = "car-aberto/prova/v1"


def ler_folha(dado: bytes) -> tuple[str, str]:
    if not dado.startswith(PREFIXO_FOLHA):
        raise ValueError("folha sem prefixo CARABERTO-FOLHA-V1")
    i = len(PREFIXO_FOLHA)
    (t,) = struct.unpack(">H", dado[i : i + 2])
    cod = dado[i + 2 : i + 2 + t].decode("utf-8")
    idv = dado[i + 2 + t :]
    if len(idv) != 32:
        raise ValueError("id_versao da folha nao tem 32 bytes")
    return cod, idv.hex()


def _limites(arv: ArvoreTiles, cod: str, dica: int | None) -> tuple[int, int]:
    """[lo, hi): folhas do codigo. Com dica valida, so expande em volta; senao busca binaria."""
    chave = lambda i: ler_folha(arv.folha(i))[0]  # noqa: E731
    n = arv.tamanho
    if dica is not None and 0 <= dica < n and chave(dica) == cod:
        lo, hi = dica, dica + 1
        while lo > 0 and chave(lo - 1) == cod:
            lo -= 1
        while hi < n and chave(hi) == cod:
            hi += 1
        return lo, hi
    a, b = 0, n
    while a < b:
        m = (a + b) // 2
        if chave(m) < cod:
            a = m + 1
        else:
            b = m
    lo = hi = a
    while hi < n and chave(hi) == cod:
        hi += 1
    return lo, hi


def registros_parquet(base_url: str, uf: str, snapshot: str, cod: str) -> list[dict]:
    """Registros do codigo lidos do GeoParquet publico (tabela por codigo + Range Requests)."""
    import duckdb

    from car_aberto.cli import registro_json
    from car_aberto.consulta.duck import ConsultaCAR, Fonte

    base = base_url.rstrip("/")
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; INSTALL spatial; LOAD spatial;")
    fonte = Fonte(f"{base}/parquet", f"{base}/h3", f"{base}/codigo")
    gdf = ConsultaCAR(uf, snapshot, fonte=fonte, con=con).consultar_por_codigo(cod)
    con.close()
    return [registro_json(r) for r in gdf.to_dict("records")]


def montar_prova(
    base_url: str,
    uf: str,
    snapshot: str,
    cod: str,
    dica: int | None = None,
    baixar: Callable | None = None,
    ler_registros: Callable[[str, str, str], list[dict]] | None = None,
) -> tuple[dict, dict]:
    uf = uf.lower()
    baixar = baixar or Baixador(base_url)
    nota = baixar("log/checkpoint").decode("utf-8")
    tamanho_log = ler_checkpoint(nota.split("\n\n")[0] + "\n").tamanho
    log = ArvoreTiles(tamanho_log, lambda c: baixar(f"log/{c}"))
    indice, entrada = None, None
    for i in range(tamanho_log - 1, -1, -1):  # o log e pequeno: uma entrada por UF e snapshot
        e = json.loads(log.folha(i))
        if (e["uf"], e["data_snapshot"], e["versao_esquema"]) == (uf, snapshot, VERSAO_ESQUEMA):
            indice, entrada = i, e
            break
    if entrada is None:
        raise LookupError(f"snapshot {uf} {snapshot} nao esta no log publicado")

    arv = ArvoreTiles(
        int(entrada["contagem"]), lambda c: baixar(f"log/snapshots/{uf}/{snapshot}/{c}")
    )
    lo, hi = _limites(arv, cod, dica)
    folhas = []
    for i in range(max(lo - 1, 0), min(hi + 1, arv.tamanho)):
        c, idv = ler_folha(arv.folha(i))
        folhas.append(
            {
                "indice": i,
                "cod_imovel": c,
                "id_versao": idv,
                "caminho": [h.hex() for h in arv.prova_inclusao(i)],
            }
        )
    registros = []
    if hi > lo:
        ler = ler_registros or (lambda u, s, k: registros_parquet(base_url, u, s, k))
        registros = ler(uf, snapshot, cod)
    prova = {
        "versao": VERSAO_PROVA,
        "registros": registros,
        "snapshot": {"cod_imovel": cod, "tamanho": arv.tamanho, "folhas": folhas},
        "compromisso": entrada,
        "log": {
            "indice": indice,
            "tamanho": tamanho_log,
            "caminho": [h.hex() for h in log.prova_inclusao(indice)],
        },
        "checkpoint": nota,
    }
    tsr = baixar(f"log/checkpoints/{tamanho_log}.tsr", obrigatorio=False)
    if tsr:
        prova["carimbo"] = base64.b64encode(tsr).decode("ascii")
    stats = {
        "requisicoes_log": getattr(baixar, "requisicoes", None),
        "bytes_log": getattr(baixar, "bytes", None),
    }
    return prova, stats
