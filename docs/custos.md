# Custos de operação

Tudo estático num bucket Cloudflare R2: sem servidor de aplicação, sem banco, sem custo de egress.
A conta abaixo separa o que foi medido no piloto GO do que é extrapolado, com premissas explícitas.

## Preços do R2 (cotação de 2026-12-20)

Fonte: https://developers.cloudflare.com/r2/pricing/ (página atualizada em 2026-12-15, lida em 2026-12-20).

| Item | Standard | Franquia mensal gratuita |
|---|---|---|
| Armazenamento | US$ 0,0185 por GB-mês | 10 GB-mês |
| Classe A (PutObject, ListObjects, PutBucketCors...) | US$ 4,50 por milhão | 1 milhão |
| Classe B (GetObject, HeadObject...) | US$ 0,36 por milhão | 10 milhões |
| Egress (saída para a internet) | grátis | |

- O armazenamento Standard passa de US$ 0,015 para US$ 0,0185 por GB-mês. Contas existentes pagam 0,015 até 15/03/2027.
  Uso 0,0185 em toda a conta, que é o cenário mais caro.
- DeleteObject é gratuito. Requisição recusada por autenticação não é cobrada.
- O endereço público `r2.dev` é limitado por taxa e serve só para desenvolvimento.
  Cache, WAF e controle de bots exigem domínio próprio (https://developers.cloudflare.com/r2/buckets/public-buckets/).
  Um domínio no plano gratuito da Cloudflare não muda a conta abaixo.

## O que foi medido em GO (2026-12-21)

Evidências: [evidencias/republicacao_go_2026-12-17.json](evidencias/republicacao_go_2026-12-17.json),
[evidencias/republicacao_go_2026-12-20.json](evidencias/republicacao_go_2026-12-20.json),
[evidencias/envio_go_2026-12-20.json](evidencias/envio_go_2026-12-20.json) e
[evidencias/bench_remoto_go_2026-12-20.json](evidencias/bench_remoto_go_2026-12-20.json).

Formato atual: prova sob demanda pelos tiles, sem prova embutida no histórico, e GeoJSON das fichas com 6 casas decimais
([evidencias/arredondamento_go_2026-12-20.json](evidencias/arredondamento_go_2026-12-20.json)).
GO tem três snapshots publicados: 2026-05-03, 2026-11-01 e 2026-12-17.

| Conteúdo no bucket | Objetos | MB |
|---|---:|---:|
| GeoParquet e índices H3 e por código dos 3 snapshots, tabelas de eventos | 12 | 485,7 |
| Tiles C2SP do log e das três árvores de snapshot | 5.719 | 94,9 |
| Log (folhas, compromissos, checkpoints, carimbos), manifests, evidências | 29 | 37,6 |
| API estática: 246.726 códigos de imóvel (estado atual e histórico) e filtro | 493.457 | 1.194,0 |
| **Total** | **499.217** | **1.812,2** |

Republicação real com o snapshot de 2026-12-17:

| Etapa | Tempo |
|---|---:|
| Ingestão do GPKG (GeoParquet, índice H3, índice por código) | 185 s |
| Diff 2026-11-01 a 2026-12-17 | 50 s |
| Registro no log, tiles e carimbo da FreeTSA (checkpoint 3) | 102 s |
| Geração da API, incremental contra o manifest remoto | 500 s (493.456 de 493.457 objetos regravados) |
| Envio, incremental contra o manifest remoto | 5.729 s (495.388 objetos, 1.723,9 MB, 86,5 por segundo) |

Essa republicação regravou quase tudo e não serve de base para um mês típico, por dois motivos:

- **Migração do `id_registro`.** Os snapshots de maio e novembro migraram para o registro canônico v1
  ([historico.md](historico.md)), e o id aparece em toda ficha e todo histórico.
- **Troca de fonte.** Com a consulta nova, a ficha de quase todo imóvel mudou: `num_retific` é novo, e
  `dat_criaca` e `dat_atuali` seguem outra regra.

A taxa de envio, de 83 a 86,5 objetos por segundo, foi medida duas vezes. Para o mês típico vale a simulação abaixo.

Na sessão 3, com a prova embutida em cada histórico, a API ocupava 4.740,5 MB. O histórico médio caiu de 15,7 KB para 1,8 KB.
Com o arredondamento a 6 casas, a ficha média caiu de 3.708 B para 2.940 B (−20,7%) e a API, de 1.357,7 MB para 1.169,3 MB.
Essa troca regravou as 245.362 fichas: geração incremental em 235,7 s e envio de 245.364 objetos (721,4 MB) em
2.953,9 s, 83 objetos por segundo, com os outros 249.203 pulados por SHA-256 igual ao do manifest remoto.

Quanto muda por snapshot novo num mês típico em GO (simulação com dado real: a API publicada com maio, depois chega
novembro, mesma fonte e mesmo `id_registro`):

- Dados novos: cerca de 217 MB.
  - GeoParquet com os índices: 172 MB.
  - Folhas e tiles da árvore do snapshot: 45 MB.
- API: 41.581 objetos regravados de 490.729 (8,5%), com 40 MB a mais.
  - Históricos: só os 20.785 imóveis com evento.
  - Estados: 20.792.
  - Índices e filtro: 4.
- O intervalo simulado tem seis meses. Num mês, a fração tende a ser menor; uso o número de seis meses como teto.

## Três cenários

Fatores de escala medidos em duas UFs com a mesma fonte (consulta nova, GPKG, base de 2026-12-17):
[evidencias/escala_go_pa_2026-12-17.json](evidencias/escala_go_pa_2026-12-17.json). PA foi ingerido e teve a API
gerada só localmente, sem ir ao R2 nem ao log.

| Por UF | GO | PA |
|---|---:|---:|
| Imóveis | 243.329 | 346.704 |
| Vértices por imóvel (mediana) | 22 | 8 |
| GeoParquet | 119,0 MB | 88,4 MB |
| GeoParquet e índices H3 e por código, por snapshot | 143,4 MB (589 B por imóvel) | 123,2 MB (355 B por imóvel) |
| API estática | 493.457 objetos, 1.194,0 MB (3 snapshots) | 693.411 objetos, 1.350,5 MB (1 snapshot) |
| API por código de imóvel | 4.840 B | 3.895 B |
| Folhas e tiles do log por snapshot | 44,2 MB (181 B por imóvel) | não gerado (PA fora do log) |

Premissa de escala: linear no número de imóveis, com a média ponderada de GO e PA por imóvel.
São 452 B de dados por snapshot e 4.288 B de API por código, em 2 objetos.
Para o log, vale o medido em GO: 181 B por imóvel por snapshot.
GO tem mais vértices por imóvel que PA, e o país tem UFs dos dois perfis. Uma base com o perfil de GO ocuparia cerca
de 30% mais que a média usada aqui. Isso mexe pouco no total, porque o custo dominante é a leitura.
Valores em US$ por mês, no regime do primeiro ano (12 snapshots mensais guardados), com os preços acima e a franquia
mensal descontada.

Premissas comuns:

- Armazenamento no fim do ano 1, por imóvel: 4.921 B iniciais (452 de dados, 181 de log, 4.288 de API) mais 12
  snapshots de 796 B (452 de dados, 181 de log e 163 de crescimento da API, este medido em GO de maio para novembro).
  São 14,5 KB por imóvel.
- Escrita por mês: 43,5 mil PutObject por 246 mil imóveis (0,177 por imóvel), medido em GO de maio para novembro:
  41.581 objetos da API e cerca de 1.940 arquivos de dados e tiles do snapshot novo. A republicação de 2026-12-17 não
  serve de base para um mês típico: ela regravou tudo, pela migração do `id_registro` e pela troca de fonte (seção
  acima).
- Leitura: cada consulta analítica via DuckDB faz em mediana 63,5 requisições Range (medido no benchmark remoto).
  Um GET na API estática é uma requisição.

| | Piloto GO | Adoção com alguns estados | Nacional |
|---|---:|---:|---:|
| Imóveis | 246 mil | 1,5 milhão (GO, PA e mais quatro UFs de porte parecido) | 8 milhões |
| Fator sobre GO | 1 | 6,1 | 32,5 |
| Armazenamento no fim do ano 1 | 3,6 GB | 22 GB | 116 GB |
| Consultas analíticas por mês | 10 mil | 200 mil | 1 milhão |
| GETs na API estática por mês | 100 mil | 2 milhões | 10 milhões |
| PutObject por mês | 43,5 mil | 265 mil | 1,41 milhão |
| Armazenamento (acima de 10 GB) | 0,00 | 0,22 | 1,96 |
| Classe A (acima de 1 milhão) | 0,00 | 0,00 | 1,85 |
| Classe B (acima de 10 milhões) | 0,00 | 1,69 | 22,86 |
| Egress | 0,00 | 0,00 | 0,00 |
| **Total por mês** | **US$ 0,00** | **cerca de US$ 2** | **cerca de US$ 27** |

Contas da coluna nacional:

- Armazenamento: 8 milhões × 14,5 KB = 116 GB; (116 − 10) GB × 0,0185 = 1,96.
- Classe A: (1,41 − 1) milhão × 4,50 = 1,85.
- Classe B: 1 milhão × 63,5 + 10 milhões = 73,5 milhões. Descontados os 10 milhões gratuitos, (73,5 − 10) × 0,36 = 22,86.

Sem a franquia, o piloto GO custaria US$ 0,07 de armazenamento, US$ 0,20 de escrita e US$ 0,27 de leitura: US$ 0,54 por mês.

A leitura domina o custo nacional, e cresce só com o uso real.
Um domínio próprio com cache da Cloudflare atende parte dos GETs sem chegar ao R2.
O Sicar não recebe nenhuma dessas requisições.

Comparação com o formato da sessão 3 (prova embutida, todos os históricos regravados todo mês):

- A conta nacional era de cerca de US$ 79 por mês (900 GB e 8,8 milhões de PutObject por mês).
- Com tiles, republicação incremental e fichas arredondadas, fica em cerca de US$ 27.

Limites desta conta:

- Não inclui a máquina que gera os arquivos. Em GO, uma máquina comum gera a API inteira em 147 s em memória e grava
  só o que mudou.
- A demonstração usa o endereço `r2.dev`, que é de desenvolvimento e tem limite de requisições.
  A operação nacional usaria domínio próprio com cache da Cloudflare, sem mudança de código: só a variável
  `R2_PUBLIC_URL`, seguida de uma republicação completa da API (os links dos documentos levam a URL base).
- O teste de carga nacional (100 req/s) não foi feito, por causa do limite do `r2.dev`.
  A evidência atual é o k6 leve com 20 usuários virtuais por 2 minutos:
  [evidencias/k6_go_2026-12-20.json](evidencias/k6_go_2026-12-20.json) (41,8 req/s, 0% de falha, p95 de 407 ms).
