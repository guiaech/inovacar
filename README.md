# CAR Aberto

Pipeline e padrão aberto para publicar a base do Cadastro Ambiental Rural (CAR) em formato cloud-native.

Hoje, consultar um único imóvel de Goiás exige baixar o zip da UF inteira (168,6 MB) e abrir 860 MB de shapefile.
No CAR Aberto, a mesma consulta lê em mediana 4,0 MB de um GeoParquet otimizado, com p50 de 42 ms
(medição local, [docs/metricas.md](docs/metricas.md)), sem tocar no Sicar.

Pronto: ingestão validada, GeoParquet 1.1 (Hilbert, bbox, zstd), índice H3, consultas por código, ponto, bbox e filtros.
Histórico: diff por registro entre disponibilizações ([docs/historico.md](docs/historico.md)).
Log verificável: cada snapshot vira uma raiz Merkle registrada num log append-only com checkpoint assinado,
e qualquer pessoa verifica offline se um registro estava ou não naquele snapshot ([docs/protocolo.md](docs/protocolo.md)).
Piloto público com GO: API estática no padrão OGC API Features num bucket Cloudflare R2, sem servidor (seção abaixo).
Em desenvolvimento: API dinâmica, selo de qualidade, séries orbitais e painel.

Projeto inscrito no InovaCAR Ciclo 1 (Enap/MGI), Desafio 3.

## Uso rápido

```bash
uv sync --group dev
uv run python -m car_aberto.ingestao.para_geoparquet --uf go --snapshot 2026-11-01
uv run python -m car_aberto.ingestao.indice_h3 --uf go --snapshot 2026-11-01
uv run pytest
```

Log verificável (a chave privada fica fora do repositório, em `~/.car-aberto/chave_privada`):

```bash
uv run car-aberto chave --nome github.com/guiaech/inovacar/log
uv run car-aberto publicar --uf go --snapshot 2026-11-01 --carimbo   # entrada no log, tiles e carimbo RFC 3161
uv run car-aberto carimbar                                           # carimba checkpoints antigos sem .tsr
uv run car-aberto provar --uf go --snapshot 2026-11-01 --cod-imovel GO-0000000-XXXX --saida prova.json
uv run car-aberto verificar prova.json --chave docs/chave_publica.txt
```

## Demonstração pública

URL: https://pub-4dc939f1795c41eaad2fc044706f9c63.r2.dev
Hoje tem GO, snapshots de 2026-05-03, 2026-11-01 e 2026-12-17. O último já vem da consulta nova do Sicar, em GPKG ([docs/fontes.md](docs/fontes.md), seção 1.1). Tudo são arquivos estáticos num bucket R2: não há servidor nem banco, e o Sicar não é consultado.

| Caminho | Conteúdo |
|---|---|
| `api/index.json`, `api/conformance.json`, `api/collections.json` | Landing page, conformidade e coleções (OGC API Features) |
| `api/imoveis/{cod_imovel}.json` | Estado atual do imóvel como Feature GeoJSON (EPSG:4674) |
| `api/imoveis/{cod_imovel}/historico.json` | Versões, alterações entre snapshots e dica de índice no log |
| `api/filtros/mudou_situacao_ultimo_mes.json` | Imóveis cuja situação mudou entre os dois últimos snapshots |
| `parquet/uf=go/snapshot=2026-11-01/part-0.parquet` | GeoParquet completo, lido por Range Requests |
| `log/checkpoint`, `log/checkpoints/<N>.tsr`, `log/chave_publica.txt` | Checkpoint assinado, carimbo RFC 3161 e chave pública |
| `log/tile/`, `log/snapshots/go/<data>/tile/` | Árvores Merkle em tiles C2SP, para montar a prova sob demanda |

O filtro de mudança de situação é o exemplo do próprio briefing: "imóveis que mudaram de situação no último mês".
Ele lista os imóveis com mudança de `ind_status` ou `des_condic` entre os dois últimos snapshots.
Com a republicação mensal do Sicar, esses snapshots distam um mês.
No piloto, os dois últimos distam 46 dias (2026-11-01 a 2026-12-17) e o arquivo informa o intervalo real: são 582 imóveis de GO.
Como esse intervalo cruza a troca de fonte, o arquivo traz `aviso_fonte`: mudança de `ind_status` só entra com `dat_atuali` nova no intervalo ([docs/historico.md](docs/historico.md)).

```bash
U=https://pub-4dc939f1795c41eaad2fc044706f9c63.r2.dev

# 1. Landing page OGC com os links
curl -s $U/api/index.json | jq '.links[] | {rel, href}'

# 2. Imóveis que mudaram de situação entre os dois últimos snapshots
curl -s $U/api/filtros/mudou_situacao_ultimo_mes.json | jq '{snapshot_anterior, snapshot_atual, numeroImoveis, exemplo: .imoveis[0]}'

# 3. Um desses imóveis: estado atual, histórico e prova montada pelos tiles do log
COD=$(curl -s $U/api/filtros/mudou_situacao_ultimo_mes.json | jq -r '.imoveis[0].cod_imovel')
curl -s $U/api/imoveis/$COD.json | jq '.properties'
curl -s $U/api/imoveis/$COD/historico.json | jq '.alteracoes'
uv run car-aberto verificar --url $U --uf go --cod-imovel $COD
```

O `verificar --url` não usa prova embutida. Ele confere a presença ou a ausência do imóvel em cada snapshot assim:

- baixa só os tiles do log necessários (padrão C2SP tlog-tiles, o mesmo do Certificate Transparency);
- lê os registros do imóvel no GeoParquet por Range Request;
- confere tudo contra o checkpoint assinado e o carimbo de tempo RFC 3161 da FreeTSA
  ([docs/protocolo.md](docs/protocolo.md), seção 7.1).

DuckDB, direto do bucket, lendo só os row groups necessários:

```sql
INSTALL httpfs; LOAD httpfs;
SELECT municipio, ind_status, count(*) AS imoveis, round(sum(area_ha)) AS area_ha
FROM read_parquet('https://pub-4dc939f1795c41eaad2fc044706f9c63.r2.dev/parquet/uf=go/snapshot=2026-11-01/part-0.parquet')
WHERE municipio = 'Rio Verde'
GROUP BY ALL ORDER BY imoveis DESC;
```

Medido em 2026-12-20, nas mesmas 20 consultas típicas: mediana de 4,0 MB lidos por consulta, contra 168,6 MB do zip,
e p50 de 3,1 s a frio e 0,49 s quente. O GET na API estática leva 250 ms
([docs/metricas.md](docs/metricas.md), seção 6).
Custo do piloto: US$ 0 por mês dentro da franquia do R2.
A estimativa é de cerca de US$ 2 por mês com alguns estados e cerca de US$ 27 por mês em escala nacional
([docs/custos.md](docs/custos.md)).
A demonstração usa o endereço `r2.dev` do bucket, que a Cloudflare oferece só para desenvolvimento e limita por taxa
de requisições. A operação nacional usaria um domínio próprio ligado ao bucket, com o cache da Cloudflare na frente.
Não há mudança de código: basta trocar a variável `R2_PUBLIC_URL` e rodar `car-aberto api` e `car-aberto enviar`
uma vez, porque os links dos documentos da API levam a URL base e todos eles são regravados nessa troca.
Por esse limite, o teste de carga nacional (100 req/s) não foi feito contra o `r2.dev`.
A evidência de carga atual é o k6 leve com 20 usuários virtuais
([docs/evidencias/k6_go_2026-12-20.json](docs/evidencias/k6_go_2026-12-20.json)).

Publicar (credenciais do R2 no `.env`, nunca versionado):

```bash
uv run car-aberto api --uf go      # gera data/api a partir do GeoParquet
uv run car-aberto enviar --uf go   # envia dados, log e API; pula o que tem o mesmo SHA-256
```

O dado bruto vem da consulta pública do Sicar (download manual por UF) e fica em
`data/raw/{uf}/{aaaa-mm-dd}/`, onde a data é a data de disponibilização.

- Dicionário de dados: [docs/dicionario.md](docs/dicionario.md)
- Métricas: [docs/metricas.md](docs/metricas.md)
- Custos: [docs/custos.md](docs/custos.md)
- Protocolo do log: [docs/protocolo.md](docs/protocolo.md)
- Limites: [docs/limites.md](docs/limites.md)
- Adoção pelo governo: [docs/adocao.md](docs/adocao.md)
- Estado da arte: [docs/estado_da_arte.md](docs/estado_da_arte.md)

Indicadores derivados são informativos e não substituem a análise do órgão estadual.

Licença Apache-2.0.
