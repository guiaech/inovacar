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

## O que foi medido em GO (2026-12-20)

Evidências: [evidencias/republicacao_go_2026-12-20.json](evidencias/republicacao_go_2026-12-20.json),
[evidencias/envio_go_2026-12-20.json](evidencias/envio_go_2026-12-20.json) e
[evidencias/bench_remoto_go_2026-12-20.json](evidencias/bench_remoto_go_2026-12-20.json).

Formato atual: prova sob demanda pelos tiles, sem prova embutida no histórico.

| Conteúdo no bucket | Objetos | MB |
|---|---:|---:|
| GeoParquet e índices H3 e por código dos 2 snapshots, tabela de eventos | 7 | 342,0 |
| Tiles C2SP do log e das duas árvores de snapshot | 3.810 | 63,2 |
| Log (folhas, compromissos, checkpoints, carimbos), manifests, evidências | 19 | 25,0 |
| API estática: 245.362 imóveis (estado atual e histórico) e filtro | 490.729 | 1.357,7 |
| **Total** | **494.565** | **1.787,9** |

Na sessão 3, com a prova embutida em cada histórico, a API ocupava 4.740,5 MB. O histórico médio caiu de 15,7 KB para 1,8 KB.

Quanto muda por snapshot novo em GO (simulação com dado real: a API publicada com maio, depois chega novembro):

- Dados novos: cerca de 217 MB.
  - GeoParquet com os índices: 172 MB.
  - Folhas e tiles da árvore do snapshot: 45 MB.
- API: 41.581 objetos regravados de 490.729 (8,5%), com 40 MB a mais.
  - Históricos: só os 20.785 imóveis com evento.
  - Estados: 20.792.
  - Índices e filtro: 4.
- O intervalo simulado tem seis meses. Num mês, a fração tende a ser menor; uso o número de seis meses como teto.

## Três cenários

Fator de escala a partir de GO (246.211 imóveis).
PA e RS ou BA ainda não foram medidos, por isso os fatores são provisórios.
Valores em US$ por mês, no regime do primeiro ano (12 snapshots mensais guardados), com os preços acima e a franquia
mensal descontada.

Premissas comuns:

- Armazenamento no fim do ano 1: 1,79 GB iniciais mais 12 snapshots de 0,26 GB (217 MB de dados e 40 MB de API) por
  246 mil imóveis.
- Escrita por mês: 43,5 mil PutObject por 246 mil imóveis. São os 41.581 objetos da API e cerca de 1.940 arquivos de
  dados e tiles do snapshot novo.
- Leitura: cada consulta analítica via DuckDB faz em mediana 63,5 requisições Range (medido no benchmark remoto).
  Um GET na API estática é uma requisição.

| | Piloto GO | Adoção com alguns estados | Nacional |
|---|---:|---:|---:|
| Imóveis | 246 mil | 1,5 milhão (cerca de 6 UFs do porte de GO) | 8 milhões |
| Fator sobre GO | 1 | 6,1 | 32,5 |
| Armazenamento no fim do ano 1 | 4,9 GB | 30 GB | 160 GB |
| Consultas analíticas por mês | 10 mil | 200 mil | 1 milhão |
| GETs na API estática por mês | 100 mil | 2 milhões | 10 milhões |
| PutObject por mês | 43,5 mil | 265 mil | 1,41 milhão |
| Armazenamento (acima de 10 GB) | 0,00 | 0,37 | 2,78 |
| Classe A (acima de 1 milhão) | 0,00 | 0,00 | 1,85 |
| Classe B (acima de 10 milhões) | 0,00 | 1,69 | 22,86 |
| Egress | 0,00 | 0,00 | 0,00 |
| **Total por mês** | **US$ 0,00** | **cerca de US$ 2** | **cerca de US$ 28** |

Contas da coluna nacional:

- Armazenamento: (160 − 10) GB × 0,0185 = 2,78.
- Classe A: (1,41 − 1) milhão × 4,50 = 1,85.
- Classe B: 1 milhão × 63,5 + 10 milhões = 73,5 milhões. Descontados os 10 milhões gratuitos, (73,5 − 10) × 0,36 = 22,86.

Sem a franquia, o piloto GO custaria US$ 0,09 de armazenamento, US$ 0,20 de escrita e US$ 0,27 de leitura: US$ 0,56 por mês.

A leitura domina o custo nacional, e cresce só com o uso real.
Um domínio próprio com cache da Cloudflare atende parte dos GETs sem chegar ao R2.
O Sicar não recebe nenhuma dessas requisições.

Comparação com o formato da sessão 3 (prova embutida, todos os históricos regravados todo mês):

- A conta nacional era de cerca de US$ 79 por mês (900 GB e 8,8 milhões de PutObject por mês).
- Com tiles e republicação incremental, fica em cerca de US$ 28.

Limites desta conta:

- Não inclui a máquina que gera os arquivos. Em GO, uma máquina comum gera a API inteira em 147 s em memória e grava
  só o que mudou.
- O teste de carga leve está em [evidencias/k6_go_2026-12-20.json](evidencias/k6_go_2026-12-20.json).
  Um teste com a carga nacional não foi feito.
- O `r2.dev` não deve ser usado em produção.
