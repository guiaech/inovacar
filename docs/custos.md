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

## Piloto GO (medido em 2026-12-20)

Evidências: [evidencias/envio_go_2026-12-20.json](evidencias/envio_go_2026-12-20.json) e
[evidencias/bench_remoto_go_2026-12-20.json](evidencias/bench_remoto_go_2026-12-20.json).

| Conteúdo no bucket | Objetos | MB |
|---|---|---|
| GeoParquet, índice H3 e índice por código dos 2 snapshots | 6 | 340,6 |
| Eventos, log (folhas, compromissos, checkpoints), manifests, evidências, chave pública | 16 | 26,1 |
| API estática: 245.362 imóveis (estado atual e histórico com provas) e filtro | 490.729 | 4.740,5 |
| **Total** | **490.751** | **5.107,2** |

- Envio inicial: 490.751 PutObject (classe A), 98 min de uma conexão doméstica.
  O reenvio sem mudanças pulou os 22 objetos de dados em 1,8 s (idempotência por SHA-256).
- **Custo do mês: US$ 0,00.** 5,1 GB e 0,49 milhão de operações classe A cabem na franquia.
- Sem franquia, o mesmo mês custaria US$ 0,09 de armazenamento e US$ 2,21 de envio inicial.

## Escala nacional (8 milhões de imóveis, extrapolado)

Fator de escala: 8.000.000 / 246.211 imóveis de GO = 32,5. GO tem perímetros de tamanho médio.
PA e RS ou BA ainda não foram medidos, por isso o fator é provisório.

Premissas:

- Um snapshot por mês e 12 snapshots guardados no primeiro ano.
- Dados por snapshot: GO tem 184 MB (GeoParquet 147, H3 9, código 15, folhas do log 13).
  Em escala nacional são 6,0 GB por snapshot e 72 GB no ano.
- Leitura: 1 milhão de consultas analíticas por mês via DuckDB.
  Cada uma faz em mediana 63,5 requisições Range (medido), o que dá 63,5 milhões de GetObject.
  Somam-se 10 milhões de GET na API estática.
- Imóveis que mudam por mês: 10% (no piloto, 8,4% dos imóveis de GO tiveram evento em seis meses).
  A premissa é folgada de propósito.

**Cenário A: formato do piloto, com as provas dentro de cada historico.json.**
O histórico de um imóvel em GO tem 16,9 KB com 2 snapshots, cerca de 8,4 KB por snapshot.
Com 12 snapshots, a API nacional chega a cerca de 830 GB.
Como o checkpoint muda todo mês, todos os 8 milhões de históricos são regravados a cada mês.

**Cenário B: provas sob demanda.** O historico.json leva só os eventos.
A prova sai das folhas do snapshot, que são públicas, e do checkpoint, calculada pelo cliente ou por `car-aberto provar`.
A API nacional fica em cerca de 40 GB, e só são regravados os imóveis que mudaram.

| Item mensal (ano 1, em regime) | Cenário A | Cenário B |
|---|---|---|
| Armazenamento | 900 GB = US$ 16,65 | 112 GB = US$ 2,07 |
| Classe A (regravação mensal) | 8,8 mi = US$ 39,60 | 1,6 mi = US$ 7,20 |
| Classe B (73,5 mi, menos 10 mi gratuitos) | US$ 22,86 | US$ 22,86 |
| Egress | US$ 0 | US$ 0 |
| **Total** | **cerca de US$ 79 por mês** | **cerca de US$ 32 por mês** |

O cenário B é o recomendado para escala nacional e é melhoria prevista do formato.
Em qualquer cenário o custo dobra só se o volume de leitura dobrar, e o Sicar não recebe nenhuma dessas requisições.

Limites desta conta:

- Não inclui o custo de quem gera os arquivos: uma máquina comum gerou GO em 23 min.
- Não inclui o teste de carga com k6, que ainda falta.
- O r2.dev não deve ser usado em produção. O domínio próprio com cache reduz as requisições classe B que chegam ao R2.
