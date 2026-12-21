// Teste de carga leve contra o bucket publico: 20 usuarios virtuais por 2 minutos.
// Mistura: 60% GET do imovel na API estatica, 10% GET do historico, 30% leitura por Range de
// 256 KB do GeoParquet (o tamanho de um pedaco de row group que o DuckDB pede).
//
// Uso:
//   k6 run -e BASE_URL=<R2_PUBLIC_URL> -e CODS=data/relatorios/k6_cods.json \
//          -e TAM_PARQUET=147161006 --summary-export docs/evidencias/k6_go_<data>.json \
//          scripts/k6_carga.js
// CODS e uma lista JSON de chaves de imovel (gerada a partir de data/api/_manifest.json).
import http from "k6/http";
import { check, sleep } from "k6";
import { SharedArray } from "k6/data";

const BASE = __ENV.BASE_URL;
const TAM = Number(__ENV.TAM_PARQUET);
const PARQUET = `${BASE}/parquet/uf=go/snapshot=2026-11-01/part-0.parquet`;
const RANGE = 256 * 1024;
const cods = new SharedArray("cods", () => JSON.parse(open(__ENV.CODS)));

export const options = {
  scenarios: { misto: { executor: "constant-vus", vus: 20, duration: "2m" } },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    "http_req_duration{tipo:imovel}": ["p(95)<1500"],
    "http_req_duration{tipo:historico}": ["p(95)<1500"],
    "http_req_duration{tipo:range}": ["p(95)<3000"],
  },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
  userAgent: "car-aberto-k6/0.1",
};

function sortear() {
  return cods[Math.floor(Math.random() * cods.length)];
}

export default function () {
  const r = Math.random();
  if (r < 0.6) {
    const res = http.get(`${BASE}/api/imoveis/${sortear()}.json`, { tags: { tipo: "imovel" } });
    check(res, { "imovel 200": (x) => x.status === 200 });
  } else if (r < 0.7) {
    const res = http.get(`${BASE}/api/imoveis/${sortear()}/historico.json`, {
      tags: { tipo: "historico" },
    });
    check(res, { "historico 200": (x) => x.status === 200 });
  } else {
    const ini = Math.floor(Math.random() * (TAM - RANGE));
    const res = http.get(PARQUET, {
      headers: { Range: `bytes=${ini}-${ini + RANGE - 1}` },
      tags: { tipo: "range" },
      responseType: "binary",
    });
    check(res, {
      "range 206": (x) => x.status === 206,
      "range 256 KB": (x) => x.body.byteLength === RANGE,
    });
  }
  sleep(Math.random() * 0.5);
}
