"""Envio ao R2 sem rede: plano, tipos, cache, idempotencia e CORS com cliente falso."""

import hashlib

import pytest

from car_aberto.publicacao import r2


@pytest.fixture
def arvore(tmp_path):
    dados, docs = tmp_path / "data", tmp_path / "docs"
    arquivos = {
        "parquet/uf=go/snapshot=2026-11-01/part-0.parquet": b"PAR1",
        "parquet/eventos/uf=go/intervalo=2026-05-03_2026-11-01/part-0.parquet": b"EV",
        "parquet/uf=pa/snapshot=2026-11-01/part-0.parquet": b"outra uf",
        "h3/uf=go/snapshot=2026-11-01/part-0.parquet": b"H3",
        "codigo/uf=go/snapshot=2026-11-01/part-0.parquet": b"COD",
        "raw/go/2026-11-01/manifest.json": b"{}",
        "raw/go/2026-11-01/area_imovel/AREA_IMOVEL.zip": b"zip bruto nao vai",
        "log/checkpoint": b"nota",
        "log/checkpoints/1.txt": b"nota 1",
        "log/snapshots/go/2026-11-01/compromisso.json": b"{}",
        "api/index.json": b"{}",
        "api/imoveis/GO-1.json": b"{}",
        "api/imoveis/GO-1/historico.json": b"{}",
    }
    for rel, conteudo in arquivos.items():
        (dados / rel).parent.mkdir(parents=True, exist_ok=True)
        (dados / rel).write_bytes(conteudo)
    (docs / "evidencias").mkdir(parents=True)
    (docs / "evidencias" / "bench.json").write_bytes(b"{}")
    (docs / "chave_publica.txt").write_bytes(b"chave")
    return dados, docs


def test_ler_env_sem_vazar(tmp_path, monkeypatch):
    for k in r2.VARIAVEIS:
        monkeypatch.delenv(k, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "# comentario\nR2_ACCOUNT_ID=conta\nexport R2_ACCESS_KEY_ID='id'\n"
        'R2_SECRET_ACCESS_KEY="segredo"\nR2_BUCKET=balde\nR2_PUBLIC_URL=https://pub.test\n',
        encoding="utf-8",
    )
    v = r2.ler_env(env)
    assert v["R2_ACCESS_KEY_ID"] == "id" and v["R2_SECRET_ACCESS_KEY"] == "segredo"
    env.write_text("R2_BUCKET=balde\n", encoding="utf-8")
    with pytest.raises(r2.FaltaCredencial) as e:
        r2.ler_env(env)
    assert "segredo" not in str(e.value)


def test_plano_mantem_estrutura_e_so_a_uf(arvore):
    dados, docs = arvore
    chaves = {c for _, c in r2.plano("GO", dados, docs)}
    assert "parquet/uf=go/snapshot=2026-11-01/part-0.parquet" in chaves
    assert "parquet/eventos/uf=go/intervalo=2026-05-03_2026-11-01/part-0.parquet" in chaves
    assert "raw/go/2026-11-01/manifest.json" in chaves
    assert "log/chave_publica.txt" in chaves and "evidencias/bench.json" in chaves
    assert "api/imoveis/GO-1/historico.json" in chaves
    assert not any("uf=pa" in c or c.endswith(".zip") for c in chaves)
    sem_api = {c for _, c in r2.plano("go", dados, docs, api=False)}
    assert not any(c.startswith("api/") for c in sem_api)


@pytest.mark.parametrize(
    "chave,tipo,longo",
    [
        (
            "parquet/uf=go/snapshot=2026-11-01/part-0.parquet",
            "application/vnd.apache.parquet",
            True,
        ),
        ("h3/uf=go/snapshot=2026-11-01/part-0.parquet", "application/vnd.apache.parquet", True),
        ("log/snapshots/go/2026-11-01/compromisso.json", "application/json", True),
        ("log/checkpoints/2.txt", "text/plain; charset=utf-8", True),
        ("raw/go/2026-11-01/manifest.json", "application/json", True),
        ("log/checkpoint", "text/plain; charset=utf-8", False),
        ("log/entradas.jsonl", "application/x-ndjson", False),
        ("api/index.json", "application/json", False),
        ("api/imoveis/GO-1.json", "application/geo+json", False),
        ("api/imoveis/GO-1/historico.json", "application/json", False),
        ("api/filtros/mudou_situacao_ultimo_mes.json", "application/json", False),
        ("evidencias/bench.json", "application/json", False),
    ],
)
def test_tipo_e_cache(chave, tipo, longo):
    assert r2.tipo_conteudo(chave) == tipo
    assert r2.cache_control(chave) == (r2.CACHE_LONGO if longo else r2.CACHE_CURTO)


def test_precisa_enviar():
    assert r2.precisa_enviar("a", "s", 1, {}, {}) is True
    assert r2.precisa_enviar("a", "s", 1, {"a": 2}, {"a": "s"}) is True
    assert r2.precisa_enviar("a", "s", 1, {"a": 1}, {"a": "s"}) is False
    assert r2.precisa_enviar("a", "s", 1, {"a": 1}, {"a": "x"}) is True
    assert r2.precisa_enviar("a", "s", 1, {"a": 1}, {}) is None


class S3Falso:
    def __init__(self):
        self.objetos: dict[str, dict] = {}
        self.cors = None
        self.puts = 0
        self.heads = 0

    def get_paginator(self, _):
        falso = self

        class P:
            def paginate(self, Bucket, Prefix):
                yield {
                    "Contents": [
                        {"Key": k, "Size": len(o["Body"])}
                        for k, o in falso.objetos.items()
                        if k.startswith(Prefix)
                    ]
                }

        return P()

    def put_object(self, Bucket, Key, Body, ContentType, CacheControl, Metadata):
        self.puts += 1
        self.objetos[Key] = {
            "Body": Body.read(),
            "ContentType": ContentType,
            "CacheControl": CacheControl,
            "Metadata": Metadata,
        }

    def head_object(self, Bucket, Key):
        self.heads += 1
        return {"Metadata": self.objetos[Key]["Metadata"]}

    def put_bucket_cors(self, Bucket, CORSConfiguration):
        self.cors = CORSConfiguration

    def get_bucket_cors(self, Bucket):
        return self.cors


def test_envio_idempotente(arvore):
    dados, docs = arvore
    itens = r2.plano("go", dados, docs)
    s3, estado = S3Falso(), {}
    r = r2.enviar(s3, "b", itens, estado, threads=4)
    assert r.enviados == len(itens) and r.pulados == 0
    obj = s3.objetos["parquet/uf=go/snapshot=2026-11-01/part-0.parquet"]
    assert obj["Metadata"]["sha256"] == hashlib.sha256(b"PAR1").hexdigest()
    assert obj["CacheControl"] == r2.CACHE_LONGO

    r = r2.enviar(s3, "b", itens, estado, threads=4)
    assert r.enviados == 0 and r.pulados == len(itens)

    # sem estado local: decide pelo metadado remoto, sem reenviar
    r = r2.enviar(s3, "b", itens, {}, threads=4)
    assert r.enviados == 0 and s3.heads == len(itens)

    # um arquivo muda: so ele sobe
    (dados / "api" / "index.json").write_bytes(b'{"novo":1}')
    puts = s3.puts
    r = r2.enviar(s3, "b", itens, estado, threads=4)
    assert r.enviados == 1 and s3.puts == puts + 1


def test_simular_nao_envia(arvore):
    dados, docs = arvore
    s3, estado = S3Falso(), {}
    r = r2.enviar(s3, "b", r2.plano("go", dados, docs), estado, simular=True, threads=2)
    assert s3.puts == 0 and estado == {} and r.enviados > 0


def test_cors_para_range_requests():
    s3 = S3Falso()
    regra = r2.aplicar_cors(s3, "b")
    assert set(regra["AllowedMethods"]) == {"GET", "HEAD"}
    assert "Range" in regra["AllowedHeaders"]
    assert {"Content-Range", "Content-Length", "ETag"} <= set(regra["ExposeHeaders"])


class _Resp:
    def __init__(self, headers):
        self.headers = headers

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_conferir_cors_por_preflight():
    pedidos = []

    def abrir(req, timeout):
        pedidos.append(req)
        return _Resp(
            {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET, HEAD",
                "Access-Control-Allow-Headers": "range",
            }
        )

    r = r2.conferir_cors("https://pub.test/", "log/checkpoint", abrir=abrir)
    assert r["ok"] is True
    assert pedidos[0].get_method() == "OPTIONS"
    assert pedidos[0].full_url == "https://pub.test/log/checkpoint"

    def so_get(req, timeout):
        return _Resp({"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET"})

    assert r2.conferir_cors("https://pub.test", "x", abrir=so_get)["ok"] is False
