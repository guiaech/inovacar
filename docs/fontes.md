# Fontes de dados do CAR e geoserviços oficiais

Levantamento feito em 2026-11-20, por acesso direto aos endereços públicos (sem login e sem contornar captcha).
O que depende de login gov.br ficou marcado como pendente de conferência manual.

## 1. Base de downloads por UF (fonte usada pelo CAR Aberto)

- Consulta pública do Sicar, base de downloads por UF: shapefile zipado por camada (ex.: `AREA_IMOVEL.zip`), com data de
  disponibilização exibida na página.
- Download manual, com captcha. O CAR Aberto não automatiza o captcha.
- Na página de downloads usada em 2026-05 e 2026-11, cada UF oferece um único arquivo por camada, com a data de disponibilização
  vigente; não encontramos versões anteriores para baixar. Versões anteriores ficam com quem as guardou
  (ver [historico.md](historico.md)).
- Observação técnica: `consultapublica.car.gov.br/publico/imoveis/index` responde com redirecionamento circular
  http ↔ https para clientes automatizados (301 para https, 302 de volta para http). No navegador funciona.

## 1.1 Base nova: consulta.car.gov.br, GPKG (a partir da base de 2026-12-17)

- Endereço: `https://consulta.car.gov.br/`, tema "Perímetros dos Imóveis", um GPKG por UF (`GO_AREA_IMOVEL.gpkg`,
  `PA_AREA_IMOVEL.gpkg`). Data da base: **2026-12-17** (campo `created_date` da camada DICIONARIO: 2026-12-17 02:26).
- Baixado manualmente no navegador em 2026-12-20, sem automatizar captcha nem login. Gravado em
  `data/raw/{uf}/2026-12-17/`, com `manifest.json` (tamanho e SHA-256).
- O shapefile `AREA_IMOVEL` da base de downloads antiga deixou de ser a fonte. A ingestão lê os dois formatos
  (`car_aberto/ingestao/carregar_uf.py`).
- O GPKG traz duas camadas: `AREA_IMOVEL` (os imóveis) e `DICIONARIO` (13 linhas, uma por coluna), salva em
  [fonte/dicionario_gpkg_area_imovel_2026-12-17.csv](fonte/dicionario_gpkg_area_imovel_2026-12-17.csv).

Diferenças contra o shapefile antigo e como a ingestão trata cada uma (GO, comparando 2026-11-01 com 2026-12-17
nos 241.435 códigos únicos presentes nas duas bases):

| Item | Shapefile antigo | GPKG novo | Tratamento |
|---|---|---|---|
| Formato | `AREA_IMOVEL_1.shp` zipado, latin1, sem `.cpg` | GPKG, UTF-8 | Leitura pela camada `AREA_IMOVEL` |
| CRS | EPSG:4674 | Cabeçalho diz EPSG:4326; a camada DICIONARIO diz SRID 4674 | Rótulo corrigido para 4674 sem transformar coordenadas: 98,9% das geometrias canônicas são idênticas às de novembro, e as 2.756 diferentes acompanham mudança de `num_area` (retificação) |
| `cod_tema` | `AREA_IMOVEL` em todas as linhas | Não existe | Preenchido com o nome da camada (`AREA_IMOVEL`) |
| Texto | ASCII sem acentos (`Aguardando analise`, `Lei n 12.651/2012`) | UTF-8 com acentos (`Aguardando análise`, `Lei nº 12.651/2012`) | `nom_tema`, `des_condic` e `municipio` levados a ASCII sem acentos, como antes. `municipio` igual em 99,98% |
| `nom_tema` | `Area do Imovel` | `Área do imóvel` | Vira `Area do imovel` (só a caixa difere do antigo) |
| Datas | `dd/mm/aaaa` | `aaaa-mm-dd` | Lidas no formato de cada fonte |
| `dat_criaca` | Data da inscrição | "Data em que o arquivo .car foi submetido": muda a cada retificação | Mantida como vem. Igual em 59,5% dos imóveis; nos outros, costuma ser a `dat_atuali` antiga |
| `dat_atuali` | Data da última atualização | "Data da última atualização realizada no cadastro" com outra regra: mais nova em 143.698 imóveis (mediana de 126 dias), nula em 13.897 | Mantida como vem. No intervalo da troca, só gera evento se a data nova cair no intervalo |
| `ind_status` | AT 218.109, PE 23.931, CA 4.170, SU 1 | AT 241.934, PE 1.394, SU 1, sem CA | 22.630 PE viraram AT (só 276 com `dat_atuali` nova no intervalo); cancelados não são publicados. No intervalo da troca, mudança de status só gera evento com data no intervalo, e cancelado que some não gera |
| `des_condic` | 12 valores, 5 de cancelamento | 7 valores, sem cancelamento | Comparável depois de tirar acentos |
| `num_retific` | Não existe | Número de retificações do imóvel | Guardada no GeoParquet como coluna extra, fora do registro canônico v1 do log |
| Linhas | 246.211 | 243.329 | 3.425 códigos só em novembro (3.311 cancelados) e 1.828 só em dezembro (1.383 criados em nov ou dez/2026) |

O tratamento do intervalo que cruza a troca está em [historico.md](historico.md).

## 2. Nova plataforma de consulta pública: menu Geoserviços

Endereço: `https://consulta.car.gov.br/`, aplicação web com rota `/geoservices`, rotulada "Baixe os dados públicos do SICAR".
O que dá para afirmar a partir do código público da página (`/assets/index-DSFSP634.js`, coletado em 2026-11-20):

| Item | O que existe |
|---|---|
| Acesso | Exige login gov.br ("Faça o login com gov.br para ter acesso ao conteudo de geosserviço") e reCAPTCHA |
| Recorte | Por UF, município e tema ambiental (o front envia `{uf, city, themes}`) |
| Formatos de download | CSV e GPKG (botões da tabela de temas) |
| Como o arquivo é gerado | O backend devolve um link de GeoServer por recorte (`geoServices/getGeoServerLayerLink`, campo `linkWfs`) |
| Outras chamadas | `geoServices/getGeoServerLayerNames`, `geoServices/getImageGeoservice/{id}` (imagem), `map/getLayers` |
| Mapa | WMS do GeoServer com filtro `CQL_FILTER` e `viewParams` por código do imóvel; camadas citadas no front: imóveis rurais, terras indígenas, unidades de conservação, embargos |

## 3. GeoServer do CAR acessado sem login

`https://geoserver.car.gov.br/geoserver/ows`

| Serviço | Resposta anônima em 2026-11-20 |
|---|---|
| WMS 1.3.0 GetCapabilities | 200, mas só a camada raiz "GeoServer Web Map Service": **nenhuma camada publicada** |
| WFS 2.0.0 GetCapabilities | 200, **nenhum FeatureType publicado**; limite padrão `CountDefault = 10000`; saída GML 3.2 |

Conclusão: o GeoServer responde, mas não oferece camada OGC aberta para acesso anônimo. Pelo código da página, ele parece ser
a origem do mapa e dos links de download da nova plataforma (inferência a partir do front, a confirmar com login).
O acesso passa pela aplicação, com login e captcha.

## 4. APIs SICAR no catálogo Conecta

O catálogo Conecta gov.br lista APIs SICAR (consulta por CPF/CNPJ, por imóvel e por tema). São voltadas a órgãos públicos
integrados ao Conecta. O CAR Aberto as complementa e não concorre com elas.
- https://www.gov.br/conecta/catalogo/apis/sicar-imovel
- https://www.gov.br/conecta/catalogo/apis/sicar-tema
- https://www.gov.br/conecta/catalogo/apis/consulta-sicar-cpf-cnpj

## 5. Frequência de atualização

| Fonte | Frequência observada |
|---|---|
| Base de downloads por UF | Observação manual em nov/2026 (sem registro salvo): datas de disponibilização em 01 ou 02/11. Indício de ciclo mensal, a confirmar em 01/12 com print |
| Geoserviços da nova plataforma | **Pendente.** Não verificável sem login; conferir manualmente se os arquivos indicam data de referência |
| GeoServer anônimo | Não se aplica: sem camadas públicas |

### Registro das conferências do snapshot mensal de GO

| Data da conferência | Resultado |
|---|---|
| 2026-12-20 | Snapshot de dezembro **não obtido**. `consultapublica.car.gov.br` não resolveu no DNS (nem no resolvedor local nem no 8.8.8.8), então a página da base de downloads não abriu por cliente automatizado. A nova plataforma `consulta.car.gov.br` respondeu 200, com o mesmo código de página de 2026-11-20, e o download segue atrás de login gov.br e reCAPTCHA. Nenhuma data de disponibilização foi lida. Os dados públicos continuam com os snapshots 2026-05-03 e 2026-11-01. Próximo passo: conferir no navegador e baixar manualmente, sem automatizar o captcha. |
| 2026-12-20 (noite) | Base nova obtida manualmente no navegador em `consulta.car.gov.br`: GPKG de GO e PA com data de 2026-12-17 (seção 1.1). |

## Pendências (conferência manual com login gov.br)

1. Abrir `/geoservices` logado e anotar: temas disponíveis, se o recorte por município inclui AREA_IMOVEL, tamanho de um
   download de município, se o arquivo informa data de referência, se o `linkWfs` funciona fora da sessão e por quanto tempo.
2. Conferir se a nova plataforma oferece algum histórico ou versão anterior.
3. Registrar aqui, com print, sem mostrar o captcha.

## O que isso muda para o CAR Aberto

- Se o recorte por município da nova plataforma incluir AREA_IMOVEL, o download oficial fica menor que o zip da UF
  (a medir, ver pendência 1).
- Continua sem: acesso anônimo e automatizável, consulta pontual por código ou coordenada, API OGC aberta, histórico entre
  versões e leitura parcial por HTTP. É esse o espaço do CAR Aberto, como padrão que o próprio SFB/MGI pode adotar para publicar
  a base em formato cloud-native, reaproveitando o GeoServer existente como fonte.
