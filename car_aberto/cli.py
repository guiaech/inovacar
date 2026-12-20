"""Linha de comando car-aberto: chave, publicar, provar, consistencia, verificar, api e enviar.

  car-aberto chave                      gera o par de chaves (privada fora do repositorio)
  car-aberto publicar --uf go --snapshot 2026-11-01
  car-aberto provar --uf go --snapshot 2026-11-01 --cod-imovel GO-... --saida prova.json
  car-aberto consistencia --desde 3 --saida consistencia.json
  car-aberto verificar prova.json       offline, so com o JSON e docs/chave_publica.txt
  car-aberto api --uf go                API estatica OGC em data/api
  car-aberto enviar --uf go             envia ao bucket R2 (credenciais no .env, nunca impressas)

O log prova o que o CAR Aberto observou na fonte, quando e com qual hash. Nao prova a veracidade
do dado declarado nem substitui certidao oficial.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import sys
import time
from pathlib import Path

import geopandas as gpd
import shapely

from car_aberto import config
from car_aberto.canonico import (
    COLUNAS_CANONICAS,
    GEOMETRIA,
    VERSAO_ESQUEMA,
    geometrias_canonicas,
    id_versao,
)
from car_aberto.ingestao.para_geoparquet import dir_saida
from car_aberto.log.checkpoint import (
    Assinante,
    LogGlobal,
    Verificador,
    carimbar,
    carregar_assinante,
    compromisso,
    gerar_chave,
    hash_entrada,
    ler_checkpoint,
)
from car_aberto.log.merkle import ProvaInvalida, verificar_consistencia, verificar_inclusao
from car_aberto.log.snapshot import Snapshot, folhas_de, verificar_prova_snapshot

VERSAO_PROVA = "car-aberto/prova/v1"
VERSAO_CONSISTENCIA = "car-aberto/consistencia/v1"


def dir_snapshot_log(uf: str, snapshot: str, dir_log: Path) -> Path:
    return dir_log / "snapshots" / uf.lower() / snapshot


# Publicar ----------------------------------------------------------------------------------


def publicar(
    uf: str,
    snapshot: str,
    assinante: Assinante,
    dir_parquet: Path | None = None,
    dir_raw: Path | None = None,
    dir_log: Path | None = None,
    fonte: str | None = None,
    carimbo: bool = False,
) -> dict:
    uf = uf.lower()
    dir_log = dir_log or config.DIR_LOG
    log = LogGlobal(dir_log, assinante.nome)
    t0 = time.perf_counter()
    gdf = gpd.read_parquet(dir_saida(uf, snapshot, dir_parquet))
    snap = Snapshot(folhas_de(gdf))
    t_raiz = time.perf_counter() - t0

    manifest = (dir_raw or config.DIR_RAW) / uf / snapshot / "manifest.json"
    sha_manifest, fonte_manifest = None, None
    if manifest.exists():
        sha_manifest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        fonte_manifest = json.loads(manifest.read_text(encoding="utf-8")).get("fonte")
    entrada = compromisso(
        uf,
        snapshot,
        VERSAO_ESQUEMA,
        snap.raiz(),
        snap.tamanho,
        sha_manifest,
        fonte or fonte_manifest or "nao declarada",
    )
    destino = dir_snapshot_log(uf, snapshot, dir_log)
    indice = log.adicionar(entrada)
    snap.gravar(destino / "folhas.parquet")
    (destino / "compromisso.json").write_text(
        json.dumps(entrada, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n"
    )
    nota = assinante.assinar(log.texto_checkpoint())
    arq_cp = log.gravar_checkpoint(nota)
    tamanho = ler_checkpoint(nota.split("\n\n")[0] + "\n").tamanho
    if carimbo:
        tsr = carimbar(nota.encode("utf-8"))
        (dir_log / "checkpoints" / f"{tamanho}.tsr").write_bytes(tsr)
    publicar_tiles(dir_log)
    return {
        "uf": uf,
        "snapshot": snapshot,
        "registros": snap.tamanho,
        "raiz_snapshot": snap.raiz().hex(),
        "indice_no_log": indice,
        "tamanho_do_log": tamanho,
        "checkpoint": str(arq_cp),
        "segundos_raiz": round(t_raiz, 3),
        "segundos_total": round(time.perf_counter() - t0, 3),
    }


def publicar_tiles(dir_log: Path | None = None) -> dict:
    """Tiles C2SP do log global (todos os tamanhos ja assinados) e de cada snapshot do log."""
    from car_aberto.log.checkpoint import bytes_canonicos
    from car_aberto.log.snapshot import dado_folha
    from car_aberto.log.tiles import gravar_tiles, tiles

    dir_log = dir_log or config.DIR_LOG
    log = LogGlobal(dir_log)
    entradas = log.entradas()
    tamanhos = sorted(int(p.stem) for p in (dir_log / "checkpoints").glob("*.txt"))
    arq = tiles(log.arvore(), [bytes_canonicos(e) for e in entradas], tamanhos or None)
    escritos, total = gravar_tiles(dir_log, arq), len(arq)
    for e in entradas:
        d = dir_snapshot_log(e["uf"], e["data_snapshot"], dir_log)
        if not (d / "folhas.parquet").exists():
            continue
        snap = Snapshot.ler(d / "folhas.parquet")
        arq = tiles(snap.arvore, [dado_folha(c, i) for c, i in snap.folhas])
        escritos += gravar_tiles(d, arq)
        total += len(arq)
    return {"tiles": total, "escritos": escritos}


# Provar ------------------------------------------------------------------------------------


def _json_valor(v):
    if v is None:
        return None
    if isinstance(v, dt.date | dt.datetime):
        return v.isoformat()[:10]
    if isinstance(v, float) and math.isnan(v):
        return None
    if hasattr(v, "item"):
        return _json_valor(v.item())
    try:
        import pandas as pd

        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def registro_json(linha: dict) -> dict:
    out = {}
    for nome, tipo in COLUNAS_CANONICAS:
        v = linha.get(nome)
        if tipo == GEOMETRIA:
            g = geometrias_canonicas([v])[0]
            out["geometry_wkb_hex"] = (
                None
                if g is None
                else shapely.to_wkb(g, byte_order=1, flavor="iso", output_dimension=2).hex()
            )
        else:
            out[nome] = _json_valor(v)
    return out


def registro_de_json(reg: dict) -> dict:
    d = {k: v for k, v in reg.items() if k != "geometry_wkb_hex"}
    wkb = reg.get("geometry_wkb_hex")
    d["geometry"] = None if wkb is None else shapely.from_wkb(bytes.fromhex(wkb))
    return d


def provar(
    uf: str,
    snapshot: str,
    cod_imovel: str,
    dir_parquet: Path | None = None,
    dir_log: Path | None = None,
) -> dict:
    uf = uf.lower()
    dir_log = dir_log or config.DIR_LOG
    log = LogGlobal(dir_log)
    nota = (dir_log / "checkpoint").read_text(encoding="utf-8")
    tamanho = ler_checkpoint(nota.split("\n\n")[0] + "\n").tamanho
    entradas = log.entradas()[:tamanho]
    indice = next(
        (
            i
            for i, e in enumerate(entradas)
            if e["uf"] == uf
            and e["data_snapshot"] == snapshot
            and e["versao_esquema"] == VERSAO_ESQUEMA
        ),
        None,
    )
    if indice is None:
        raise LookupError(f"snapshot {uf} {snapshot} nao esta no checkpoint atual")
    snap = Snapshot.ler(dir_snapshot_log(uf, snapshot, dir_log) / "folhas.parquet")
    gdf = gpd.read_parquet(
        dir_saida(uf, snapshot, dir_parquet), filters=[("cod_imovel", "==", cod_imovel)]
    )
    registros = [registro_json(r) for r in gdf.to_dict("records")]
    return {
        "versao": VERSAO_PROVA,
        "registros": registros,
        "snapshot": snap.prova(cod_imovel),
        "compromisso": entradas[indice],
        "log": {
            "indice": indice,
            "tamanho": tamanho,
            "caminho": [h.hex() for h in log.arvore().prova_inclusao(indice, tamanho)],
        },
        "checkpoint": nota,
    }


def provar_consistencia(desde: int, dir_log: Path | None = None) -> dict:
    dir_log = dir_log or config.DIR_LOG
    antigo = (dir_log / "checkpoints" / f"{desde}.txt").read_text(encoding="utf-8")
    atual = (dir_log / "checkpoint").read_text(encoding="utf-8")
    tamanho = ler_checkpoint(atual.split("\n\n")[0] + "\n").tamanho
    arv = LogGlobal(dir_log).arvore()
    return {
        "versao": VERSAO_CONSISTENCIA,
        "checkpoint_anterior": antigo,
        "checkpoint_atual": atual,
        "caminho": [h.hex() for h in arv.prova_consistencia(desde, tamanho)],
    }


# Verificar ---------------------------------------------------------------------------------


def _abrir_checkpoint(nota: str, v: Verificador):
    cp = ler_checkpoint(v.abrir(nota))
    if cp.origem != v.nome:
        raise ProvaInvalida("origem do checkpoint difere do nome da chave")
    return cp


def carimbar_checkpoints(dir_log: Path | None = None, tamanhos: list[int] | None = None) -> list:
    """Carimbo RFC 3161 para checkpoints ja publicados (checkpoints/N.txt -> N.tsr). Pula os que
    ja tem carimbo valido. O dado carimbado e o texto da nota em UTF-8, com LF."""
    from car_aberto.log.carimbo import arquivo_carimbo, verificar_carimbo

    dir_log = dir_log or config.DIR_LOG
    todos = sorted(int(p.stem) for p in (dir_log / "checkpoints").glob("*.txt"))
    out = []
    for n in tamanhos or todos:
        nota = (dir_log / "checkpoints" / f"{n}.txt").read_bytes()
        arq = arquivo_carimbo(dir_log, n)
        if arq.exists():
            try:
                out.append(
                    {"tamanho": n, "ja_tinha": True, **verificar_carimbo(arq.read_bytes(), nota)}
                )
                continue
            except ProvaInvalida:
                pass
        tsr = carimbar(nota)
        info = verificar_carimbo(tsr, nota)
        arq.write_bytes(tsr)
        out.append({"tamanho": n, "ja_tinha": False, **info})
    return out


def verificar(prova: dict, chave_publica: str, carimbo: bytes | None = None) -> dict:
    """Verificacao offline. Levanta ProvaInvalida se qualquer etapa falhar.
    Com carimbo (TimeStampResp do checkpoint da prova), confere tambem o RFC 3161."""
    v = Verificador.de_texto(chave_publica)
    if prova.get("versao") == VERSAO_CONSISTENCIA:
        cp1 = _abrir_checkpoint(prova["checkpoint_anterior"], v)
        cp2 = _abrir_checkpoint(prova["checkpoint_atual"], v)
        caminho = [bytes.fromhex(x) for x in prova["caminho"]]
        verificar_consistencia(cp1.tamanho, cp2.tamanho, caminho, cp1.raiz, cp2.raiz)
        return {"tipo": "consistencia", "de": cp1.tamanho, "para": cp2.tamanho}
    if prova.get("versao") != VERSAO_PROVA:
        raise ProvaInvalida("versao de prova desconhecida")

    cp = _abrir_checkpoint(prova["checkpoint"], v)
    lg = prova["log"]
    if int(lg["tamanho"]) != cp.tamanho:
        raise ProvaInvalida("tamanho do log difere do checkpoint")
    entrada = prova["compromisso"]
    caminho = [bytes.fromhex(x) for x in lg["caminho"]]
    verificar_inclusao(int(lg["indice"]), cp.tamanho, hash_entrada(entrada), caminho, cp.raiz)

    ids_arvore = verificar_prova_snapshot(
        prova["snapshot"], bytes.fromhex(entrada["raiz"]), int(entrada["contagem"])
    )
    cod = prova["snapshot"]["cod_imovel"]
    ids_registros = []
    for reg in prova["registros"]:
        if reg.get("cod_imovel") != cod:
            raise ProvaInvalida("registro de outro codigo")
        ids_registros.append(id_versao(registro_de_json(reg), geometria_ja_canonica=True))
    if sorted(ids_registros) != sorted(ids_arvore):
        raise ProvaInvalida("registros nao conferem com as folhas do snapshot")
    if carimbo is None and prova.get("carimbo"):
        import base64

        carimbo = base64.b64decode(prova["carimbo"])
    info_carimbo = None
    if carimbo is not None:
        from car_aberto.log.carimbo import verificar_carimbo

        info_carimbo = verificar_carimbo(carimbo, prova["checkpoint"].encode("utf-8"))
    return {
        "tipo": "presenca" if ids_arvore else "ausencia",
        "carimbo": info_carimbo,
        "cod_imovel": cod,
        "versoes": len(ids_arvore),
        "uf": entrada["uf"],
        "data_snapshot": entrada["data_snapshot"],
        "raiz_snapshot": entrada["raiz"],
        "tamanho_do_log": cp.tamanho,
        "origem": cp.origem,
    }


def verificar_remoto(
    url: str,
    uf: str,
    cod_imovel: str,
    snapshots: list[str] | None,
    chave_publica: str,
    baixar=None,
    ler_registros=None,
) -> list[dict]:
    """Monta e verifica a prova de cada snapshot baixando da URL publica so o necessario."""
    from car_aberto.api.estatica import chave_codigo
    from car_aberto.log.remoto import montar_prova
    from car_aberto.log.tiles import ArvoreTiles, Baixador

    uf = uf.lower()
    baixar = baixar or Baixador(url)
    if not snapshots:
        nota = baixar("log/checkpoint").decode("utf-8")
        n = ler_checkpoint(nota.split("\n\n")[0] + "\n").tamanho
        log = ArvoreTiles(n, lambda c: baixar(f"log/{c}"))
        snapshots = sorted(
            e["data_snapshot"]
            for e in (json.loads(log.folha(i)) for i in range(n))
            if e["uf"] == uf and e["versao_esquema"] == VERSAO_ESQUEMA
        )
    hist = baixar(f"api/imoveis/{chave_codigo(cod_imovel)}/historico.json", obrigatorio=False)
    dicas = json.loads(hist).get("log", {}) if hist else {}
    out = []
    for s in snapshots:
        antes = (baixar.requisicoes, baixar.bytes) if hasattr(baixar, "bytes") else (0, 0)
        dica = dicas.get(s, {}).get("indice_folha")
        prova, _ = montar_prova(url, uf, s, cod_imovel, dica, baixar, ler_registros)
        r = verificar(prova, chave_publica)
        if hasattr(baixar, "bytes"):
            r["requisicoes_tiles"] = baixar.requisicoes - antes[0]
            r["bytes_tiles"] = baixar.bytes - antes[1]
        r["dica_de_indice"] = dica is not None
        out.append(r)
    return out


# Entrada -----------------------------------------------------------------------------------


def _ler_chave_publica(arq: Path) -> str:
    return arq.read_text(encoding="ascii").strip()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="car-aberto", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="comando", required=True)

    c = sub.add_parser("chave", help="gera o par de chaves Ed25519 do log")
    c.add_argument("--nome", default=config.ORIGEM_LOG)
    c.add_argument("--arquivo", type=Path, default=Path(config.ARQUIVO_CHAVE_PADRAO))
    c.add_argument("--publica", type=Path, default=config.ARQUIVO_CHAVE_PUBLICA)

    p = sub.add_parser("publicar", help="raiz do snapshot, entrada no log e checkpoint")
    p.add_argument("--uf", required=True)
    p.add_argument("--snapshot", required=True)
    p.add_argument("--fonte")
    p.add_argument("--carimbo", action="store_true", help="carimbo RFC 3161 na TSA publica")

    r = sub.add_parser("provar", help="prova empacotada de um cod_imovel num snapshot")
    r.add_argument("--uf", required=True)
    r.add_argument("--snapshot", required=True)
    r.add_argument("--cod-imovel", required=True)
    r.add_argument("--saida", type=Path)

    k = sub.add_parser("consistencia", help="prova de que o log so cresceu desde um checkpoint")
    k.add_argument("--desde", type=int, required=True)
    k.add_argument("--saida", type=Path)

    v = sub.add_parser("verificar", help="verificacao offline de prova ou consistencia")
    v.add_argument("arquivo", type=Path, nargs="?", help="prova embutida (JSON)")
    v.add_argument("--chave", type=Path, default=config.ARQUIVO_CHAVE_PUBLICA)
    v.add_argument("--carimbo", type=Path, help="TimeStampResp (.tsr) do checkpoint da prova")
    v.add_argument("--url", help="URL publica: monta a prova baixando so os tiles necessarios")
    v.add_argument("--uf")
    v.add_argument("--cod-imovel")
    v.add_argument("--snapshot", action="append", help="padrao: todos os snapshots da UF no log")

    sub.add_parser("tiles", help="grava os tiles C2SP do log e dos snapshots em data/log")

    t = sub.add_parser("carimbar", help="carimbo RFC 3161 (FreeTSA) nos checkpoints publicados")
    t.add_argument("--tamanho", type=int, action="append", help="checkpoint N (padrao: todos)")

    g = sub.add_parser("api", help="gera a API estatica OGC em data/api a partir do GeoParquet")
    g.add_argument("--uf", required=True)
    g.add_argument("--url-base", help="URL publica do bucket (padrao: R2_PUBLIC_URL do .env)")
    g.add_argument("--saida", type=Path, default=config.DIR_DADOS / "api")
    g.add_argument(
        "--sem-manifest-remoto", action="store_true", help="compara com data/api/_manifest.json"
    )

    e = sub.add_parser("enviar", help="envia dados, log e API estatica ao bucket R2 (idempotente)")
    e.add_argument("--uf", required=True)
    e.add_argument("--sem-api", action="store_true", help="nao envia data/api")
    e.add_argument("--so-cors", action="store_true", help="so aplica a regra de CORS")
    e.add_argument("--simular", action="store_true", help="lista o que enviaria, sem enviar")

    a = ap.parse_args(argv)
    if a.comando == "api":
        from car_aberto.api.estatica import Gerador
        from car_aberto.publicacao.r2 import ler_env, manifest_publicado

        url = a.url_base or ler_env()["R2_PUBLIC_URL"]
        t0 = time.perf_counter()
        remoto = None if a.sem_manifest_remoto else manifest_publicado(url, a.uf)
        res = Gerador(a.uf, url).gravar(a.saida, remoto)
        res["comparado_com"] = "manifest remoto" if remoto is not None else "manifest local"
        res["segundos"] = round(time.perf_counter() - t0, 1)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    if a.comando == "enviar":
        from car_aberto.publicacao.r2 import executar_envio

        res = executar_envio(a.uf, api=not a.sem_api, so_cors=a.so_cors, simular=a.simular)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if a.comando == "chave":
        arq = a.arquivo.expanduser()
        if arq.exists():
            print(f"ja existe chave em {arq}; nao sobrescrevo", file=sys.stderr)
            return 1
        privada, publica = gerar_chave(a.nome)
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text(privada + "\n", encoding="ascii", newline="\n")
        arq.chmod(0o600)
        a.publica.parent.mkdir(parents=True, exist_ok=True)
        a.publica.write_text(publica + "\n", encoding="ascii", newline="\n")
        print(f"privada: {arq}\npublica: {a.publica}\n{publica}")
        return 0
    if a.comando == "publicar":
        res = publicar(a.uf, a.snapshot, carregar_assinante(), fonte=a.fonte, carimbo=a.carimbo)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if a.comando in ("provar", "consistencia"):
        if a.comando == "provar":
            res = provar(a.uf, a.snapshot, a.cod_imovel)
        else:
            res = provar_consistencia(a.desde)
        texto = json.dumps(res, ensure_ascii=False, indent=1)
        if a.saida:
            a.saida.write_text(texto, encoding="utf-8", newline="\n")
            print(f"{a.saida} ({a.saida.stat().st_size} bytes)")
        else:
            print(texto)
        return 0
    if a.comando == "tiles":
        print(json.dumps(publicar_tiles()))
        return 0
    if a.comando == "verificar" and a.url:
        if not (a.uf and a.cod_imovel):
            print("com --url, informe --uf e --cod-imovel", file=sys.stderr)
            return 2
        try:
            res = verificar_remoto(
                a.url, a.uf, a.cod_imovel, a.snapshot, _ler_chave_publica(a.chave)
            )
        except (ProvaInvalida, ValueError, KeyError, LookupError) as e:
            print(f"FALHOU: {e}", file=sys.stderr)
            return 2
        for r in res:
            print("OK " + json.dumps(r, ensure_ascii=False))
        return 0
    if a.comando == "verificar" and a.arquivo is None:
        print("informe o arquivo da prova ou --url", file=sys.stderr)
        return 2
    if a.comando == "carimbar":
        print(json.dumps(carimbar_checkpoints(tamanhos=a.tamanho), indent=2, ensure_ascii=False))
        return 0
    try:
        prova = json.loads(a.arquivo.read_text(encoding="utf-8"))
        tsr = a.carimbo.read_bytes() if a.carimbo else None
        res = verificar(prova, _ler_chave_publica(a.chave), tsr)
    except (ProvaInvalida, ValueError, KeyError) as e:
        print(f"FALHOU: {e}", file=sys.stderr)
        return 2
    print("OK " + json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
