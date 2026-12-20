"""Envio ao Cloudflare R2 pela API S3, sem servidor de aplicacao.

Credenciais vem do .env da raiz (ou do ambiente): R2_ACCOUNT_ID, R2_ACCESS_KEY_ID,
R2_SECRET_ACCESS_KEY, R2_BUCKET e R2_PUBLIC_URL. Nenhuma funcao deste modulo imprime ou registra
esses valores.

Estrutura no bucket: a mesma de data/ (parquet/, h3/, codigo/, log/, raw/{uf}/{snap}/manifest.json,
api/), mais evidencias/ (copia de docs/evidencias) e log/chave_publica.txt.

Incremental: o bucket guarda publicacao/manifest_{uf}.json (chave -> SHA-256 de cada objeto
publicado). O envio compara o SHA-256 local com esse manifest, sobe so o que mudou, remove do
bucket o que saiu do plano e grava o manifest novo. A API estatica entra pelo
data/api/_manifest.json que car-aberto api escreve, sem reler os arquivos. Cada objeto leva tambem
o SHA-256 no metadado x-amz-meta-sha256. Na primeira vez sem manifest remoto, vale o estado local
do envio antigo (data/.envio_r2.json).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from car_aberto import config

VARIAVEIS = (
    "R2_ACCOUNT_ID",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_BUCKET",
    "R2_PUBLIC_URL",
)
ARQUIVO_ESTADO = config.DIR_DADOS / ".envio_r2.json"

# Arquivos de snapshot nao mudam depois de publicados: cache longo. Indices e API mudam a cada
# snapshot: cache curto.
CACHE_LONGO = "public, max-age=31536000, immutable"
CACHE_CURTO = "public, max-age=300"

TIPOS = {
    ".parquet": "application/vnd.apache.parquet",
    ".json": "application/json",
    ".geojson": "application/geo+json",
    ".jsonl": "application/x-ndjson",
    ".txt": "text/plain; charset=utf-8",
    ".tsr": "application/timestamp-reply",
    ".md": "text/markdown; charset=utf-8",
}

CORS = {
    "CORSRules": [
        {
            "AllowedOrigins": ["*"],
            "AllowedMethods": ["GET", "HEAD"],
            "AllowedHeaders": ["Range", "If-None-Match", "If-Modified-Since"],
            "ExposeHeaders": ["Content-Range", "Content-Length", "ETag", "Accept-Ranges"],
            "MaxAgeSeconds": 86400,
        }
    ]
}


class FaltaCredencial(RuntimeError):
    pass


def ler_env(arquivo: Path | None = None) -> dict[str, str]:
    """Le as variaveis R2_ do .env e do ambiente (o ambiente prevalece). Nao imprime nada."""
    valores: dict[str, str] = {}
    arq = arquivo or (config.RAIZ / ".env")
    if arq.exists():
        for linha in arq.read_text(encoding="utf-8").splitlines():
            linha = linha.strip()
            if not linha or linha.startswith("#") or "=" not in linha:
                continue
            k, v = linha.split("=", 1)
            k = k.removeprefix("export ").strip()
            valores[k] = v.strip().strip('"').strip("'")
    for k in VARIAVEIS:
        if os.environ.get(k):
            valores[k] = os.environ[k]
    faltam = [k for k in VARIAVEIS if not valores.get(k)]
    if faltam:
        raise FaltaCredencial("faltam variaveis no .env: " + ", ".join(faltam))
    return {k: valores[k] for k in VARIAVEIS}


def tipo_conteudo(chave: str) -> str:
    if chave.startswith("api/imoveis/") and not chave.endswith("historico.json"):
        return "application/geo+json"
    if chave.endswith("/checkpoint") or chave == "log/checkpoint":
        return "text/plain; charset=utf-8"
    return TIPOS.get(Path(chave).suffix.lower(), "application/octet-stream")


def cache_control(chave: str) -> str:
    """Longo para o que pertence a um snapshot fechado; curto para indices e API."""
    imutavel = (
        chave.startswith(("parquet/", "h3/", "codigo/", "log/snapshots/", "log/tile/"))
        or chave.startswith("log/checkpoints/")
        or (chave.startswith("raw/") and chave.endswith("manifest.json"))
    )
    return CACHE_LONGO if imutavel else CACHE_CURTO


def sha256_arquivo(arq: Path) -> str:
    h = hashlib.sha256()
    with arq.open("rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def _arquivos(raiz: Path) -> Iterable[Path]:
    if raiz.is_file():
        yield raiz
    elif raiz.is_dir():
        yield from sorted(p for p in raiz.rglob("*") if p.is_file())


def _manifest_api(api_dir: Path) -> dict[str, str]:
    """Objetos da API estatica segundo data/api/_manifest.json (escrito por car-aberto api)."""
    arq = api_dir / "_manifest.json"
    if not arq.exists():
        return {}
    return json.loads(arq.read_text(encoding="utf-8"))["objetos"]


def shas_api(dir_dados: Path | None = None) -> dict[str, str]:
    return _manifest_api((dir_dados or config.DIR_DADOS) / "api")


def plano(
    uf: str,
    dir_dados: Path | None = None,
    dir_docs: Path | None = None,
    api: bool = True,
) -> list[tuple[Path, str]]:
    """(arquivo local, chave no bucket) de tudo que a publicacao de uma UF envia."""
    uf = uf.lower()
    dados = dir_dados or config.DIR_DADOS
    docs = dir_docs or (config.RAIZ / "docs")
    itens: list[tuple[Path, str]] = []

    def sob_dados(raiz: Path):
        for arq in _arquivos(raiz):
            itens.append((arq, arq.relative_to(dados).as_posix()))

    sob_dados(dados / "parquet" / f"uf={uf}")
    sob_dados(dados / "parquet" / "eventos" / f"uf={uf}")
    sob_dados(dados / "h3" / f"uf={uf}")
    sob_dados(dados / "codigo" / f"uf={uf}")
    for m in sorted((dados / "raw" / uf).glob("*/manifest.json")):
        itens.append((m, m.relative_to(dados).as_posix()))
    sob_dados(dados / "log")
    pub = docs / "chave_publica.txt"
    if pub.exists():
        itens.append((pub, "log/chave_publica.txt"))
    for ev in sorted((docs / "evidencias").glob("*.json")):
        itens.append((ev, f"evidencias/{ev.name}"))
    if api:
        api_dir = dados / "api"
        for chave in sorted(_manifest_api(api_dir)):
            itens.append((api_dir / chave.removeprefix("api/"), chave))
    chaves = [c for _, c in itens]
    if len(set(chaves)) != len(chaves):
        raise ValueError("chave repetida no plano de envio")
    return itens


@dataclass
class Resultado:
    enviados: int = 0
    pulados: int = 0
    removidos: int = 0
    bytes_enviados: int = 0
    bytes_total: int = 0  # dos objetos que precisaram subir


def cliente(env: dict[str, str]):
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=f"https://{env['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=env["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=env["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
        config=Config(
            signature_version="s3v4",
            retries={"max_attempts": 8, "mode": "adaptive"},
            max_pool_connections=64,
        ),
    )


def aplicar_cors(s3, bucket: str) -> dict:
    s3.put_bucket_cors(Bucket=bucket, CORSConfiguration=CORS)
    return s3.get_bucket_cors(Bucket=bucket)["CORSRules"][0]


def conferir_cors(url_publica: str, chave: str, abrir=None) -> dict:
    """Preflight OPTIONS com Range, como faz o DuckDB-WASM no navegador. Sem credenciais."""
    import urllib.request

    req = urllib.request.Request(
        f"{url_publica.rstrip('/')}/{chave}",
        method="OPTIONS",
        headers={
            "Origin": "https://exemplo.org",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "range",
            "User-Agent": "car-aberto/0.1",
        },
    )
    try:
        with (abrir or urllib.request.urlopen)(req, timeout=20) as r:
            h = {k.lower(): v for k, v in r.headers.items()}
    except Exception as e:
        return {"ok": False, "erro": type(e).__name__}
    metodos = {m.strip().upper() for m in h.get("access-control-allow-methods", "").split(",")}
    cabec = h.get("access-control-allow-headers", "").lower()
    ok = (
        h.get("access-control-allow-origin") in ("*", "https://exemplo.org")
        and {"GET", "HEAD"} <= metodos
        and ("range" in cabec or cabec == "*")
    )
    return {"ok": ok, "metodos": sorted(metodos), "headers": cabec}


def chave_manifest(uf: str) -> str:
    return f"publicacao/manifest_{uf.lower()}.json"


def manifest_publicado(url_publica: str, uf: str, abrir=None) -> dict[str, str] | None:
    """Manifest remoto (chave -> sha256) pela URL publica, sem credenciais. None se nao houver."""
    import urllib.error
    import urllib.request

    req = urllib.request.Request(
        f"{url_publica.rstrip('/')}/{chave_manifest(uf)}",
        headers={"User-Agent": "car-aberto/0.1", "Cache-Control": "no-cache"},
    )
    try:
        with (abrir or urllib.request.urlopen)(req, timeout=60) as r:
            return json.loads(r.read())["objetos"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def ler_manifest_remoto(s3, bucket: str, uf: str) -> dict[str, str] | None:
    try:
        corpo = s3.get_object(Bucket=bucket, Key=chave_manifest(uf))["Body"].read()
    except Exception as e:
        if "NoSuchKey" in type(e).__name__ or "NoSuchKey" in str(e) or "404" in str(e):
            return None
        raise
    return json.loads(corpo)["objetos"]


def estado_remoto(s3, bucket: str, uf: str) -> tuple[dict[str, str], str]:
    """O que esta publicado: manifest remoto; na primeira vez, o estado local do envio antigo
    (data/.envio_r2.json), que registrou o SHA-256 de cada objeto enviado."""
    m = ler_manifest_remoto(s3, bucket, uf)
    if m is not None:
        return m, "manifest remoto"
    if ARQUIVO_ESTADO.exists():
        return json.loads(ARQUIVO_ESTADO.read_text(encoding="utf-8")), "estado local legado"
    return {}, "vazio"


def enviar(
    s3,
    bucket: str,
    itens: list[tuple[Path, str]],
    remoto: dict[str, str],
    shas: dict[str, str] | None = None,
    simular: bool = False,
    threads: int = 48,
    remover: bool = True,
) -> tuple[Resultado, dict[str, str]]:
    """Sobe so o que tem SHA-256 diferente do publicado e remove do bucket o que saiu do plano.
    Devolve o resultado e o novo manifest (chave -> sha256)."""
    shas = shas or {}
    res = Resultado()
    novo: dict[str, str] = {}

    def um(item: tuple[Path, str]) -> tuple[str, str, int, bool]:
        arq, chave = item
        sha = shas.get(chave) or sha256_arquivo(arq)
        enviar_ = remoto.get(chave) != sha
        if not enviar_:  # igual ao publicado: o arquivo local nem precisa existir
            return chave, sha, 0, False
        tam = arq.stat().st_size
        if not simular:
            with arq.open("rb") as f:
                s3.put_object(
                    Bucket=bucket,
                    Key=chave,
                    Body=f,
                    ContentType=tipo_conteudo(chave),
                    CacheControl=cache_control(chave),
                    Metadata={"sha256": sha},
                )
        return chave, sha, tam, enviar_

    with ThreadPoolExecutor(threads) as ex:
        for chave, sha, tam, enviado in ex.map(um, itens):
            res.bytes_total += tam
            novo[chave] = sha
            if enviado:
                res.enviados += 1
                res.bytes_enviados += tam
            else:
                res.pulados += 1

    sumiram = sorted(set(remoto) - set(novo)) if remover else []
    res.removidos = len(sumiram)
    if sumiram and not simular:
        for i in range(0, len(sumiram), 1000):
            lote = [{"Key": k} for k in sumiram[i : i + 1000]]
            s3.delete_objects(Bucket=bucket, Delete={"Objects": lote, "Quiet": True})
    return res, novo


def gravar_manifest(s3, bucket: str, uf: str, manifest: dict[str, str]) -> None:
    corpo = json.dumps({"objetos": manifest}, sort_keys=True, separators=(",", ":")).encode()
    s3.put_object(
        Bucket=bucket,
        Key=chave_manifest(uf),
        Body=corpo,
        ContentType="application/json",
        CacheControl="no-cache",
    )


def executar_envio(uf: str, api: bool = True, so_cors: bool = False, simular: bool = False) -> dict:
    env = ler_env()
    s3 = cliente(env)
    bucket = env["R2_BUCKET"]
    t0 = time.perf_counter()
    cors = CORS["CORSRules"][0]
    if not simular:
        try:
            cors = aplicar_cors(s3, bucket)
        except Exception as e:  # token so de objetos nao administra o bucket
            if so_cors:
                raise
            cors = {
                "put_bucket_cors": type(e).__name__,
                "preflight": conferir_cors(env["R2_PUBLIC_URL"], "log/checkpoint"),
            }
    if so_cors:
        return {"cors": cors}
    remoto, origem = estado_remoto(s3, bucket, uf)
    itens, shas = plano(uf, api=api), shas_api()
    if not api:  # sem a API, nao remove o que esta publicado em api/
        itens_api = {k: v for k, v in remoto.items() if k.startswith("api/")}
    res, novo = enviar(s3, bucket, itens, remoto, shas, simular=simular, remover=api)
    if not api:
        novo.update(itens_api)
    if not simular:
        gravar_manifest(s3, bucket, uf, novo)
    return {
        "uf": uf.lower(),
        "estado_anterior": origem,
        "objetos": len(itens),
        "enviados": res.enviados,
        "pulados": res.pulados,
        "removidos": res.removidos,
        "mb_enviados": round(res.bytes_enviados / 1e6, 1),
        "mb_total": round(res.bytes_total / 1e6, 1),
        "segundos": round(time.perf_counter() - t0, 1),
        "cors": cors,
        "simulado": simular,
    }
