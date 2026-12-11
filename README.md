# CAR Aberto

Pipeline e padrão aberto para publicar a base do Cadastro Ambiental Rural (CAR) em formato cloud-native.

Hoje, consultar um único imóvel de Goiás exige baixar o zip da UF inteira (168,6 MB) e abrir 860 MB de shapefile.
No CAR Aberto, a mesma consulta lê em mediana 4,0 MB de um GeoParquet otimizado, com p50 de 42 ms
(medição local, [docs/metricas.md](docs/metricas.md)), sem tocar no Sicar.

Pronto: ingestão validada, GeoParquet 1.1 (Hilbert, bbox, zstd), índice H3, consultas por código, ponto, bbox e filtros.
Histórico: diff por registro entre disponibilizações ([docs/historico.md](docs/historico.md)).
Log verificável: cada snapshot vira uma raiz Merkle registrada num log append-only com checkpoint assinado,
e qualquer pessoa verifica offline se um registro estava ou não naquele snapshot ([docs/protocolo.md](docs/protocolo.md)).
Em desenvolvimento: API OGC API Features e implantação pública.

Projeto inscrito no InovaCAR, Ciclo 1, Desafio 3 (Edital 299/2026).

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
uv run car-aberto publicar --uf go --snapshot 2026-11-01
uv run car-aberto provar --uf go --snapshot 2026-11-01 --cod-imovel GO-0000000-XXXX --saida prova.json
uv run car-aberto verificar prova.json --chave docs/chave_publica.txt
```

O dado bruto vem da consulta pública do Sicar (download manual por UF) e fica em
`data/raw/{uf}/{aaaa-mm-dd}/`, onde a data é a data de disponibilização.

- Dicionário de dados: [docs/dicionario.md](docs/dicionario.md)
- Métricas: [docs/metricas.md](docs/metricas.md)
- Protocolo do log: [docs/protocolo.md](docs/protocolo.md)
- Limites: [docs/limites.md](docs/limites.md)
- Adoção pelo governo: [docs/adocao.md](docs/adocao.md)
- Estado da arte: [docs/estado_da_arte.md](docs/estado_da_arte.md)

Indicadores derivados são informativos e não substituem a análise do órgão estadual.

Licença Apache-2.0.
