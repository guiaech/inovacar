"""API estatica no padrao OGC API Features, gerada a partir do GeoParquet.

Sem servidor: cada resposta e um arquivo JSON no bucket. Estrutura gerada (relativa a api/):

  index.json                               landing page com links
  conformance.json                         classes declaradas
  collections.json                         lista de colecoes
  collections/imoveis.json                 colecao, extent, CRS e links para os dados
  imoveis/{chave}.json                     estado atual do imovel (Feature GeoJSON)
  imoveis/{chave}/historico.json           versoes, alteracoes e dicas de indice no log
  filtros/mudou_situacao_ultimo_mes.json   imoveis que mudaram de situacao (ver filtros.py)

{chave} e o cod_imovel codificado por chave_codigo: letras, digitos e hifen ficam como estao;
qualquer outro byte UTF-8 vira _XX (hex maiusculo). Os codigos do Sicar (UF-IBGE-HEX32) passam
inalterados. A saida e deterministica (sem data de geracao nem snapshot corrente nos documentos
por imovel): um imovel sem evento novo gera os mesmos bytes, e so o que mudou e gravado e enviado.
A prova do log nao vai embutida: car-aberto verificar --url a monta a partir dos tiles publicados.

Coordenadas em EPSG:4674 (SIRGAS 2000), como no Sicar, sem conversao para WGS 84. O membro
coordRefSys (JSON-FG) declara o CRS em cada resposta.
"""

from __future__ import annotations

import bisect
import datetime as dt
import hashlib
import json
import math
import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import shapely

from car_aberto import config
from car_aberto.canonico import VERSAO_ESQUEMA
from car_aberto.cli import dir_snapshot_log
from car_aberto.historico.diff import PRIORIDADE, cruza_troca_de_fonte, dir_eventos
from car_aberto.ingestao.para_geoparquet import dir_saida
from car_aberto.log.checkpoint import LogGlobal

PREFIXO_API = "api"
CRS_URI = "http://www.opengis.net/def/crs/EPSG/0/4674"
AVISO = (
    "Dado declaratorio do CAR publicado pelo Sicar. Indicador informativo, nao substitui "
    "analise do orgao estadual nem certidao oficial."
)
FONTE = "Sicar, consulta publica, base de downloads por UF (camada AREA_IMOVEL)"
AVISO_TROCA_FONTE = (
    "A partir da base de {inicio} o Sicar publica pela consulta nova (consulta.car.gov.br, GPKG). "
    "Na troca, dat_atuali mudou de forma retroativa em boa parte dos imoveis, muitos PE viraram AT "
    "sem atualizacao datada e cancelados deixaram de ser publicados. Entre um snapshot anterior e "
    "um posterior a essa data, mudanca de ind_status ou dat_atuali so conta como alteracao se a "
    "dat_atuali nova cair no intervalo, e a saida de cancelados nao conta (docs/historico.md)."
)
LICENCA = "Dados publicos do Sicar; codigo do CAR Aberto sob Apache-2.0"
DICIONARIO = "https://github.com/guiaech/inovacar/blob/main/docs/dicionario.md"
CONFORMANCE = [
    "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/core",
    "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/geojson",
]
NOTA_ESTATICA = (
    "Perfil estatico: imovel por codigo, historico e filtros pre-calculados sao arquivos no "
    "bucket. Consulta por bbox e por propriedade se faz direto no GeoParquet (DuckDB httpfs ou "
    "DuckDB-WASM, com Range Requests), sem servidor."
)
CAMPOS_VERSAO = ("ind_status", "des_condic", "num_area", "dat_atuali")
COLUNAS_VERSAO = ["cod_imovel", "id_registro", *CAMPOS_VERSAO]
_SEGURO = re.compile(rb"[A-Za-z0-9-]")
_RE_SNAP = re.compile(r"snapshot=(\d{4}-\d{2}-\d{2})$")


def chave_codigo(cod: str) -> str:
    """cod_imovel -> trecho de caminho seguro e reversivel (ver docstring do modulo)."""
    return "".join(
        chr(b) if _SEGURO.fullmatch(bytes([b])) else f"_{b:02X}" for b in cod.encode("utf-8")
    )


def codigo_da_chave(chave: str) -> str:
    out = bytearray()
    i = 0
    while i < len(chave):
        if chave[i] == "_":
            out.append(int(chave[i + 1 : i + 3], 16))
            i += 3
        else:
            out.append(ord(chave[i]))
            i += 1
    return out.decode("utf-8")


def snapshots_disponiveis(uf: str, dir_parquet: Path | None = None) -> list[str]:
    raiz = (dir_parquet or config.DIR_PARQUET) / f"uf={uf.lower()}"
    achados = (_RE_SNAP.search(p.name) for p in raiz.glob("snapshot=*") if p.is_dir())
    return sorted(m.group(1) for m in achados if m)


def _valor(v):
    if v is None:
        return None
    if isinstance(v, dt.datetime | dt.date | pd.Timestamp):
        return None if pd.isna(v) else v.isoformat()[:10]
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float):
        return None if math.isnan(v) else round(v, 4)
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def _json(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


MARCA_GEO = "\u0000geometria:"


def geojson_arredondado(geoms, casas: int | None = None) -> list[str | None]:
    """GeoJSON (texto) de cada geometria com coordenadas em `casas` decimais (padrao 6).

    So para exibicao: o GeoParquet e as folhas do log usam a geometria original. A grade e
    aplicada pelo GEOS no modo que preserva validade; se um poligono colapsar (some), cai no
    arredondamento ponto a ponto. Residuos de ponto flutuante do escritor GeoJSON
    (-52.371142999999996) sao reescritos com `casas` decimais."""
    casas = config.CASAS_GEOJSON if casas is None else casas
    grade = 10.0**-casas
    g = np.asarray(geoms, dtype=object)
    r = shapely.set_precision(g, grade)
    sumiu = shapely.is_empty(r) & ~shapely.is_empty(g) & ~shapely.is_missing(g)
    if sumiu.any():
        r[sumiu] = shapely.set_precision(g[sumiu], grade, mode="pointwise")
    longo = re.compile(rf"-?\d+\.\d{{{casas + 1},}}")
    out = []
    for txt in shapely.to_geojson(r):
        if txt is None:
            out.append(None)
            continue
        txt = str(txt)
        out.append(
            longo.sub(lambda m: f"{float(m.group()):.{casas}f}".rstrip("0").rstrip("."), txt)
        )
    return out


def _json_geo(obj, geometrias: list[str | None]) -> bytes:
    """Serializa trocando cada marcador pelo GeoJSON da geometria ja em texto (shapely)."""
    texto = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    for i, g in enumerate(geometrias):
        if g is not None:
            texto = texto.replace(json.dumps(f"{MARCA_GEO}{i}"), g, 1)
    return (texto + "\n").encode("utf-8")


@dataclass
class Gerador:
    uf: str
    url_base: str
    dir_parquet: Path | None = None
    dir_eventos: Path | None = None
    dir_log: Path | None = None
    snapshots: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.uf = self.uf.lower()
        self.url_base = self.url_base.rstrip("/")
        self.dir_parquet = self.dir_parquet or config.DIR_PARQUET
        self.dir_eventos = self.dir_eventos or (self.dir_parquet / "eventos")
        self.dir_log = self.dir_log or config.DIR_LOG
        self.snapshots = self.snapshots or snapshots_disponiveis(self.uf, self.dir_parquet)
        if not self.snapshots:
            raise FileNotFoundError(f"nenhum snapshot de {self.uf} em {self.dir_parquet}")

    # URLs ----------------------------------------------------------------------------------

    def url(self, caminho: str) -> str:
        return f"{self.url_base}/{PREFIXO_API}/{caminho}"

    def url_dado(self, caminho: str) -> str:
        return f"{self.url_base}/{caminho}"

    def url_parquet(self, snapshot: str) -> str:
        return self.url_dado(f"parquet/uf={self.uf}/snapshot={snapshot}/part-0.parquet")

    @property
    def atual(self) -> str:
        return self.snapshots[-1]

    def metadados(self, snapshot: str | None) -> dict:
        """Sem snapshot nos documentos por imovel: o snapshot mais recente muda todo mes e
        regravaria todos os arquivos. Ele fica na colecao e na landing page."""
        m = {"fonte": FONTE, "uf": self.uf}
        if snapshot is not None:
            m["snapshot"] = snapshot
        return {
            **m,
            "crs": CRS_URI,
            "licenca": LICENCA,
            "dicionario": DICIONARIO,
            "aviso": AVISO,
        }

    # Documentos fixos ----------------------------------------------------------------------

    def landing(self) -> dict:
        j = "application/json"
        return {
            "title": "CAR Aberto | API estatica OGC API Features",
            "description": NOTA_ESTATICA,
            "links": [
                {"href": self.url("index.json"), "rel": "self", "type": j},
                {"href": self.url("conformance.json"), "rel": "conformance", "type": j},
                {"href": self.url("collections.json"), "rel": "data", "type": j},
                {
                    "href": self.url("filtros/mudou_situacao_ultimo_mes.json"),
                    "rel": "related",
                    "type": j,
                    "title": "Imoveis que mudaram de situacao entre os dois ultimos snapshots",
                },
                {"href": DICIONARIO, "rel": "describedby", "type": "text/html"},
            ],
            "metadados": self.metadados(self.atual),
        }

    def conformance(self) -> dict:
        return {"conformsTo": CONFORMANCE, "nota": NOTA_ESTATICA}

    def colecao(self, bbox: list[float], n: int) -> dict:
        snaps = self.snapshots
        links = [
            {
                "href": self.url("collections/imoveis.json"),
                "rel": "self",
                "type": "application/json",
            },
            {
                "href": self.url("imoveis/{cod_imovel}.json"),
                "rel": "item",
                "type": "application/geo+json",
                "templated": True,
                "title": "Imovel por codigo (cod_imovel codificado, ver nota)",
            },
            {
                "href": self.url("imoveis/{cod_imovel}/historico.json"),
                "rel": "related",
                "type": "application/json",
                "templated": True,
                "title": "Versoes, alteracoes e dicas para a prova do log",
            },
        ] + [
            {
                "href": self.url_parquet(s),
                "rel": "enclosure" if s == self.atual else "alternate",
                "type": "application/vnd.apache.parquet",
                "title": f"GeoParquet {self.uf.upper()} snapshot {s}",
            }
            for s in snaps
        ]
        return {
            "id": "imoveis",
            "title": "Perimetros dos imoveis rurais (AREA_IMOVEL)",
            "description": "Um item por registro do CAR. " + NOTA_ESTATICA,
            "itemType": "feature",
            "crs": [CRS_URI],
            "storageCrs": CRS_URI,
            "extent": {
                "spatial": {"bbox": [bbox], "crs": CRS_URI},
                "temporal": {"interval": [[f"{snaps[0]}T00:00:00Z", f"{snaps[-1]}T00:00:00Z"]]},
            },
            "numeroRegistros": n,
            "nota_chave": "cod_imovel com caracteres fora de [A-Za-z0-9-] vira _XX (hex UTF-8)",
            "links": links,
            "metadados": self.metadados(self.atual),
        }

    def colecoes(self, colecao: dict) -> dict:
        return {
            "links": [
                {"href": self.url("collections.json"), "rel": "self", "type": "application/json"}
            ],
            "collections": [colecao],
        }

    # Imoveis -------------------------------------------------------------------------------

    def _eventos(self) -> pd.DataFrame:
        partes = []
        for a, b in zip(self.snapshots, self.snapshots[1:], strict=False):
            arq = dir_eventos(self.uf, a, b, self.dir_eventos) / "part-0.parquet"
            if arq.exists():
                partes.append(pd.read_parquet(arq))
        return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()

    def _versoes(self) -> tuple[dict[str, list[dict]], dict[str, str]]:
        """Por codigo, as versoes (id_registro) com o snapshot em que apareceram e, se sairam, o
        ultimo em que estavam. So muda quando o imovel muda, entao o historico tambem."""
        obs: dict[tuple[str, str], list] = {}
        ultimo: dict[str, str] = {}
        for s in self.snapshots:
            arq = dir_saida(self.uf, s, self.dir_parquet)
            for r in pq.read_table(arq, columns=COLUNAS_VERSAO).to_pylist():
                k = (str(r["cod_imovel"]), str(r["id_registro"]))
                if k in obs:
                    obs[k][1], obs[k][2] = s, r
                else:
                    obs[k] = [s, s, r]
                ultimo[k[0]] = s
        versoes: dict[str, list[dict]] = defaultdict(list)
        for (cod, idr), (desde, ate, r) in obs.items():
            versoes[cod].append(
                {
                    "id_registro": idr,
                    "desde": desde,
                    "ate": None if ate == self.atual else ate,
                    **{k: _valor(r[k]) for k in CAMPOS_VERSAO},
                }
            )
        for v in versoes.values():
            v.sort(key=lambda x: (x["desde"], x["id_registro"]))
        return versoes, ultimo

    def _linhas(self, ultimo: dict[str, str]) -> tuple[dict, dict, list[float], int]:
        """Linhas (sem geometria) e GeoJSON da geometria, como texto, do ultimo snapshot em que
        cada codigo aparece. pyarrow direto: sem GeoDataFrame nem json.loads por geometria."""
        linhas: dict[str, list[dict]] = defaultdict(list)
        geoms: dict[str, list[str | None]] = defaultdict(list)
        bbox, n_atual = None, 0
        for s in reversed(self.snapshots):
            alvo = {c for c, u in ultimo.items() if u == s}
            if not alvo:
                continue
            arq = dir_saida(self.uf, s, self.dir_parquet)
            t = pq.read_table(arq)
            t = t.drop_columns([c for c in ("bbox",) if c in t.column_names])
            if s != self.atual:
                t = t.filter(pc.is_in(t["cod_imovel"], value_set=pa.array(sorted(alvo))))
            g = shapely.from_wkb(t["geometry"].to_numpy(zero_copy_only=False))
            if s == self.atual:
                bbox = [round(float(x), 7) for x in shapely.total_bounds(g)]
                n_atual = t.num_rows
            gj = geojson_arredondado(g)
            for reg, txt in zip(t.drop_columns(["geometry"]).to_pylist(), gj, strict=True):
                cod = str(reg["cod_imovel"])
                linhas[cod].append(reg)
                geoms[cod].append(txt)
        return linhas, geoms, bbox, n_atual

    def feature(self, linha: dict, geometria: str | dict | None) -> dict:
        props = {k: _valor(v) for k, v in linha.items() if k != "geometry"}
        return {
            "type": "Feature",
            "id": linha["id_registro"],
            "geometry": geometria,
            "properties": props,
        }

    def documento_imovel(
        self, cod: str, linhas: list[dict], geoms: list[str | None], versoes: list[dict]
    ) -> dict:
        """Documento com marcadores no lugar das geometrias; _json_geo troca pelo GeoJSON cru."""
        chave = chave_codigo(cod)
        marcas = [None if g is None else f"{MARCA_GEO}{i}" for i, g in enumerate(geoms)]
        feats = [self.feature(li, m) for li, m in zip(linhas, marcas, strict=True)]
        ids = {li["id_registro"] for li in linhas}
        links = [
            {
                "href": self.url(f"imoveis/{chave}.json"),
                "rel": "self",
                "type": "application/geo+json",
            },
            {
                "href": self.url(f"imoveis/{chave}/historico.json"),
                "rel": "related",
                "type": "application/json",
                "title": "historico",
            },
            {
                "href": self.url("collections/imoveis.json"),
                "rel": "collection",
                "type": "application/json",
                "title": "snapshot mais recente e GeoParquet",
            },
        ]
        vigentes = [v for v in versoes if v["id_registro"] in ids]
        comum = {
            "coordRefSys": CRS_URI,
            "cod_imovel": cod,
            "presente_no_ultimo_snapshot": all(v["ate"] is None for v in vigentes),
            "versao_observada_desde": min(v["desde"] for v in vigentes) if vigentes else None,
            "links": links,
            "metadados": self.metadados(None),
        }
        if len(feats) == 1:
            return {**feats[0], **comum}
        return {
            "type": "FeatureCollection",
            "numberReturned": len(feats),
            "features": feats,
            **comum,
        }

    def _dicas_log(self) -> dict[str, dict]:
        """Por snapshot registrado no log: indice no log, checkpoint em que entrou e a lista
        ordenada de codigos das folhas (para achar o indice de folha de um codigo)."""
        arq = self.dir_log / "entradas.jsonl"
        if not arq.exists():
            return {}
        out = {}
        for i, e in enumerate(LogGlobal(self.dir_log).entradas()):
            if e["uf"] != self.uf or e["versao_esquema"] != VERSAO_ESQUEMA:
                continue
            folhas = dir_snapshot_log(self.uf, e["data_snapshot"], self.dir_log) / "folhas.parquet"
            if e["data_snapshot"] in self.snapshots and folhas.exists():
                cods = pq.read_table(folhas, columns=["cod_imovel"])["cod_imovel"].to_pylist()
                out[e["data_snapshot"]] = {"indice_log": i, "checkpoint": i + 1, "cods": cods}
        return out

    def gerar(self) -> Iterator[tuple[str, bytes]]:
        """Gera (caminho relativo a api/, bytes). Deterministico: um imovel sem evento novo
        produz os mesmos bytes de antes, e o envio pula o objeto."""
        versoes, ultimo = self._versoes()
        linhas, geoms, bbox, n_atual = self._linhas(ultimo)

        colecao = self.colecao(bbox, n_atual)
        yield "index.json", _json(self.landing())
        yield "conformance.json", _json(self.conformance())
        yield "collections.json", _json(self.colecoes(colecao))
        yield "collections/imoveis.json", _json(colecao)

        eventos = self._eventos()
        ev_por_cod: dict[str, list[dict]] = defaultdict(list)
        if len(eventos):
            for r in eventos.to_dict("records"):
                ev_por_cod[r["cod_imovel"]].append(r)
        dicas = self._dicas_log()
        vistos: set[str] = set()
        for cod in sorted(versoes):
            chave = chave_codigo(cod)
            if chave.lower() in vistos:  # disco sem distincao de caixa (Windows, macOS)
                raise ValueError(f"chave repetida ignorando caixa: {chave}")
            vistos.add(chave.lower())
            doc = self.documento_imovel(cod, linhas[cod], geoms[cod], versoes[cod])
            yield f"imoveis/{chave}.json", _json_geo(doc, geoms[cod])
            hist = self.historico(cod, versoes[cod], ev_por_cod.get(cod), dicas)
            yield f"imoveis/{chave}/historico.json", _json(hist)

        from car_aberto.api.filtros import mudou_situacao

        yield "filtros/mudou_situacao_ultimo_mes.json", _json(mudou_situacao(self, eventos))

    @staticmethod
    def alteracoes(eventos: list[dict] | None) -> list[dict]:
        if not eventos:
            return []
        ordem = {t: i for i, t in enumerate(PRIORIDADE)}
        grupos: dict[str, list[dict]] = defaultdict(list)
        for r in eventos:
            grupos[r["id_alteracao"]].append(r)
        out = []
        for ida, g in grupos.items():
            g = sorted(g, key=lambda r: ordem.get(r["tipo_evento"], 99))
            p = g[0]
            out.append(
                {
                    "id_alteracao": ida,
                    "snapshot_anterior": p["snapshot_anterior"],
                    "snapshot_atual": p["snapshot_atual"],
                    "data_provavel": _valor(p["data_provavel"]),
                    "escopo": p["escopo"],
                    "id_registro_anterior": _valor(p["id_registro_anterior"]),
                    "id_registro_atual": _valor(p["id_registro_atual"]),
                    "principal": p["tipo_evento"],
                    **(
                        {"troca_de_fonte": True}
                        if cruza_troca_de_fonte(p["snapshot_anterior"], p["snapshot_atual"])
                        else {}
                    ),
                    "mudancas": [
                        {
                            "tipo": r["tipo_evento"],
                            "de": _valor(r["valor_anterior"]),
                            "para": _valor(r["valor_atual"]),
                        }
                        for r in g
                    ],
                }
            )
        out.sort(
            key=lambda a: (a["snapshot_atual"], ordem.get(a["principal"], 99), a["id_alteracao"])
        )
        return out

    def historico(
        self,
        cod: str,
        versoes: list[dict],
        eventos: list[dict] | None,
        dicas: dict[str, dict],
    ) -> dict:
        chave = chave_codigo(cod)
        log = {}
        for s in sorted({v["desde"] for v in versoes}):
            d = dicas.get(s)
            if d is None:
                continue
            lo = bisect.bisect_left(d["cods"], cod)
            hi = bisect.bisect_right(d["cods"], cod)
            log[s] = {
                "indice_folha": lo,
                "folhas": hi - lo,
                "indice_log": d["indice_log"],
                "checkpoint": f"log/checkpoints/{d['checkpoint']}.txt",
            }
        inicio = config.INICIO_FONTE_GPKG
        cruza = any(v["desde"] < inicio for v in versoes) and any(
            v["desde"] >= inicio for v in versoes
        )
        return {
            "cod_imovel": cod,
            "versoes": versoes,
            "alteracoes": self.alteracoes(eventos),
            **({"aviso_fonte": AVISO_TROCA_FONTE.format(inicio=inicio)} if cruza else {}),
            "log": log,
            "como_verificar": (
                f"car-aberto verificar --url {self.url_base} --uf {self.uf} --cod-imovel {cod}. "
                "A prova de presenca ou ausencia em cada snapshot e montada baixando so os tiles "
                "necessarios do log (C2SP tlog-tiles) e conferida contra o checkpoint assinado e "
                "o carimbo RFC 3161. indice_folha e dica: sem ela, o verificador acha a folha por "
                "busca binaria. A prova diz o que foi observado na fonte, nao a veracidade do "
                "declarado."
            ),
            "links": [
                {
                    "href": self.url(f"imoveis/{chave}/historico.json"),
                    "rel": "self",
                    "type": "application/json",
                },
                {
                    "href": self.url(f"imoveis/{chave}.json"),
                    "rel": "item",
                    "type": "application/geo+json",
                },
                {"href": self.url_dado("log/checkpoint"), "rel": "related", "type": "text/plain"},
            ],
            "metadados": self.metadados(None),
        }

    def gravar(self, destino: Path, manifest_remoto: dict[str, str] | None = None) -> dict:
        """Grava em destino/ so o que difere do manifest remoto (chave api/... -> sha256) e
        apaga localmente o que deixou de existir. Grava destino/_manifest.json com o estado
        completo e a lista do que sumiu, que o envio usa para remover do bucket."""
        anterior = manifest_remoto
        if anterior is None:
            anterior = ler_manifest_local(destino)
        anterior = {k: v for k, v in anterior.items() if k.startswith(PREFIXO_API + "/")}
        atual: dict[str, str] = {}
        escritos, total = 0, 0
        for rel, dados in self.gerar():
            chave = f"{PREFIXO_API}/{rel}"
            sha = hashlib.sha256(dados).hexdigest()
            atual[chave] = sha
            total += len(dados)
            if anterior.get(chave) == sha:  # ja publicado igual: nem toca no disco
                continue
            arq = destino / rel
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.write_bytes(dados)
            escritos += 1
        removidos = sorted(set(anterior) - set(atual))
        for chave in removidos:
            (destino / chave.removeprefix(PREFIXO_API + "/")).unlink(missing_ok=True)
        destino.mkdir(parents=True, exist_ok=True)
        (destino / ARQUIVO_MANIFEST).write_text(
            json.dumps({"objetos": atual, "removidos": removidos}, sort_keys=True),
            encoding="utf-8",
        )
        return {
            "arquivos": len(atual),
            "escritos": escritos,
            "iguais": len(atual) - escritos,
            "removidos": len(removidos),
            "bytes": total,
        }


ARQUIVO_MANIFEST = "_manifest.json"


def ler_manifest_local(destino: Path) -> dict[str, str]:
    arq = destino / ARQUIVO_MANIFEST
    if not arq.exists():
        return {}
    return json.loads(arq.read_text(encoding="utf-8"))["objetos"]
