"""API estatica no padrao OGC API Features, gerada a partir do GeoParquet.

Sem servidor: cada resposta e um arquivo JSON no bucket. Estrutura gerada (relativa a api/):

  index.json                               landing page com links
  conformance.json                         classes declaradas
  collections.json                         lista de colecoes
  collections/imoveis.json                 colecao, extent, CRS e links para os dados
  imoveis/{chave}.json                     estado atual do imovel (Feature GeoJSON)
  imoveis/{chave}/historico.json           eventos entre snapshots e provas do log
  filtros/mudou_situacao_ultimo_mes.json   imoveis que mudaram de situacao (ver filtros.py)

{chave} e o cod_imovel codificado por chave_codigo: letras, digitos e hifen ficam como estao;
qualquer outro byte UTF-8 vira _XX (hex maiusculo). Os codigos do Sicar (UF-IBGE-HEX32) passam
inalterados. A saida e deterministica (sem data de geracao): mesmo dado, mesmos bytes, e o envio
idempotente pula o que nao mudou.

Coordenadas em EPSG:4674 (SIRGAS 2000), como no Sicar, sem conversao para WGS 84. O membro
coordRefSys (JSON-FG) declara o CRS em cada resposta.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import geopandas as gpd
import pandas as pd
import shapely

from car_aberto import config
from car_aberto.canonico import VERSAO_ESQUEMA
from car_aberto.cli import VERSAO_PROVA, dir_snapshot_log, registro_json
from car_aberto.historico.diff import dir_eventos
from car_aberto.ingestao.para_geoparquet import dir_saida
from car_aberto.log.checkpoint import LogGlobal, ler_checkpoint
from car_aberto.log.snapshot import Snapshot

PREFIXO_API = "api"
CRS_URI = "http://www.opengis.net/def/crs/EPSG/0/4674"
AVISO = (
    "Dado declaratorio do CAR publicado pelo Sicar. Indicador informativo, nao substitui "
    "analise do orgao estadual nem certidao oficial."
)
FONTE = "Sicar, consulta publica, base de downloads por UF (camada AREA_IMOVEL)"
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
CAMPOS_RESUMO = ("id_registro", "ind_status", "des_condic", "num_area", "dat_atuali")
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

    def metadados(self, snapshot: str) -> dict:
        return {
            "fonte": FONTE,
            "uf": self.uf,
            "snapshot": snapshot,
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
                "title": "Historico de eventos e provas do log",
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

    def _ler(self, snapshot: str) -> gpd.GeoDataFrame:
        return gpd.read_parquet(dir_saida(self.uf, snapshot, self.dir_parquet))

    def _eventos(self) -> pd.DataFrame:
        partes = []
        for a, b in zip(self.snapshots, self.snapshots[1:], strict=False):
            arq = dir_eventos(self.uf, a, b, self.dir_eventos) / "part-0.parquet"
            if arq.exists():
                partes.append(pd.read_parquet(arq))
        return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()

    def feature(self, linha: dict, geometria: dict | None) -> dict:
        props = {k: _valor(v) for k, v in linha.items() if k != "geometry"}
        return {
            "type": "Feature",
            "id": linha["id_registro"],
            "geometry": geometria,
            "properties": props,
        }

    def documento_imovel(
        self, cod: str, linhas: list[dict], geoms: list[dict | None], snapshot: str
    ) -> dict:
        chave = chave_codigo(cod)
        feats = [self.feature(li, g) for li, g in zip(linhas, geoms, strict=True)]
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
            },
        ]
        comum = {
            "coordRefSys": CRS_URI,
            "cod_imovel": cod,
            "presente_no_ultimo_snapshot": snapshot == self.atual,
            "links": links,
            "metadados": self.metadados(snapshot),
        }
        if len(feats) == 1:
            return {**feats[0], **comum}
        return {
            "type": "FeatureCollection",
            "numberReturned": len(feats),
            "features": feats,
            **comum,
        }

    def gerar(self) -> Iterator[tuple[str, bytes]]:
        """Gera (caminho relativo a api/, bytes). Le cada snapshot uma vez."""
        ultimo: dict[str, str] = {}  # cod -> ultimo snapshot em que aparece
        por_snap: dict[str, dict[str, list[dict]]] = {}
        geoms_snap: dict[str, dict[str, list[dict | None]]] = {}
        bbox, n_atual = None, 0
        for s in self.snapshots:
            gdf = self._ler(s)
            linhas = defaultdict(list)
            geoms = defaultdict(list)
            gj = shapely.to_geojson(gdf.geometry.values)
            for reg, g in zip(gdf.to_dict("records"), gj, strict=True):
                cod = str(reg["cod_imovel"])
                linhas[cod].append(reg)
                geoms[cod].append(None if g is None else json.loads(g))
                ultimo[cod] = s
            por_snap[s], geoms_snap[s] = linhas, geoms
            if s == self.atual:
                bbox = [round(float(x), 7) for x in gdf.total_bounds]
                n_atual = len(gdf)

        colecao = self.colecao(bbox, n_atual)
        yield "index.json", _json(self.landing())
        yield "conformance.json", _json(self.conformance())
        yield "collections.json", _json(self.colecoes(colecao))
        yield "collections/imoveis.json", _json(colecao)

        eventos = self._eventos()
        ev_por_cod = {c: g for c, g in eventos.groupby("cod_imovel")} if len(eventos) else {}
        provas = Provas.carregar(self.uf, self.snapshots, self.dir_log)
        vistos: set[str] = set()
        for cod in sorted(ultimo):
            chave = chave_codigo(cod)
            if chave.lower() in vistos:  # disco sem distincao de caixa (Windows, macOS)
                raise ValueError(f"chave repetida ignorando caixa: {chave}")
            vistos.add(chave.lower())
            s = ultimo[cod]
            doc = self.documento_imovel(cod, por_snap[s][cod], geoms_snap[s][cod], s)
            yield f"imoveis/{chave}.json", _json(doc)
            hist = self.historico(cod, por_snap, ev_por_cod.get(cod), provas)
            yield f"imoveis/{chave}/historico.json", _json(hist)

        from car_aberto.api.filtros import mudou_situacao

        yield "filtros/mudou_situacao_ultimo_mes.json", _json(mudou_situacao(self, eventos))

    def historico(
        self,
        cod: str,
        por_snap: dict[str, dict[str, list[dict]]],
        eventos: pd.DataFrame | None,
        provas: Provas,
    ) -> dict:
        chave = chave_codigo(cod)
        resumo = []
        provas_cod = {}
        for s in self.snapshots:
            linhas = por_snap[s].get(cod, [])
            resumo.append(
                {
                    "snapshot": s,
                    "presente": bool(linhas),
                    "registros": [{k: _valor(li[k]) for k in CAMPOS_RESUMO} for li in linhas],
                }
            )
            p = provas.prova(s, cod, linhas)
            if p is not None:
                provas_cod[s] = p
        evs = []
        if eventos is not None:
            cols = [
                "tipo_evento",
                "escopo",
                "id_registro_anterior",
                "id_registro_atual",
                "valor_anterior",
                "valor_atual",
                "snapshot_anterior",
                "snapshot_atual",
                "data_provavel",
                "fonte_data",
            ]
            ordem = eventos.sort_values(["snapshot_atual", "tipo_evento"], kind="stable")
            evs = [{k: _valor(v) for k, v in r.items()} for r in ordem[cols].to_dict("records")]
        return {
            "cod_imovel": cod,
            "snapshots": resumo,
            "eventos": evs,
            "provas": provas_cod,
            "como_verificar": (
                "Salve provas[snapshot] num arquivo e rode: car-aberto verificar arquivo.json. "
                "A chave publica esta em log/chave_publica.txt. Presenca: o registro estava no "
                "snapshot assinado. Ausencia: o codigo nao estava. A prova diz o que foi "
                "observado na fonte, nao a veracidade do declarado."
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
            "metadados": self.metadados(self.atual),
        }

    def gravar(self, destino: Path) -> dict:
        """Grava a arvore em destino/ (normalmente data/api). Devolve contagens."""
        n, total = 0, 0
        for rel, dados in self.gerar():
            arq = destino / rel
            arq.parent.mkdir(parents=True, exist_ok=True)
            if not arq.exists() or arq.read_bytes() != dados:
                arq.write_bytes(dados)
            n += 1
            total += len(dados)
        return {"arquivos": n, "bytes": total}


class Provas:
    """Provas de presenca ou ausencia por snapshot registrado no log, no formato de
    car-aberto provar (VERSAO_PROVA), verificaveis com car-aberto verificar."""

    def __init__(self, nota: str | None, entradas: list[dict], arvore, tamanho: int):
        self.nota, self.entradas, self.arvore, self.tamanho = nota, entradas, arvore, tamanho
        self.snaps: dict[str, tuple[int, Snapshot]] = {}
        self._caminho_log: dict[int, list[str]] = {}

    @classmethod
    def carregar(cls, uf: str, snapshots: list[str], dir_log: Path) -> Provas:
        arq = dir_log / "checkpoint"
        if not arq.exists():
            return cls(None, [], None, 0)
        nota = arq.read_text(encoding="utf-8")
        tamanho = ler_checkpoint(nota.split("\n\n")[0] + "\n").tamanho
        log = LogGlobal(dir_log)
        entradas = log.entradas()[:tamanho]
        p = cls(nota, entradas, log.arvore(), tamanho)
        for s in snapshots:
            idx = next(
                (
                    i
                    for i, e in enumerate(entradas)
                    if e["uf"] == uf
                    and e["data_snapshot"] == s
                    and e["versao_esquema"] == VERSAO_ESQUEMA
                ),
                None,
            )
            folhas = dir_snapshot_log(uf, s, dir_log) / "folhas.parquet"
            if idx is not None and folhas.exists():
                p.snaps[s] = (idx, Snapshot.ler(folhas))
        return p

    def prova(self, snapshot: str, cod: str, linhas: list[dict]) -> dict | None:
        if snapshot not in self.snaps:
            return None
        idx, snap = self.snaps[snapshot]
        if idx not in self._caminho_log:
            self._caminho_log[idx] = [
                h.hex() for h in self.arvore.prova_inclusao(idx, self.tamanho)
            ]
        return {
            "versao": VERSAO_PROVA,
            "registros": [registro_json(li) for li in linhas],
            "snapshot": snap.prova(cod),
            "compromisso": self.entradas[idx],
            "log": {"indice": idx, "tamanho": self.tamanho, "caminho": self._caminho_log[idx]},
            "checkpoint": self.nota,
        }
