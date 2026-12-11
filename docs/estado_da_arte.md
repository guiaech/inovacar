# Estado da arte: quem já publica ou usa a base do CAR

Levantamento de 2026-12-11, feito a partir das páginas públicas citadas. Descreve o que cada iniciativa faz e o que não faz,
para deixar claro o que não é diferencial do CAR Aberto. Onde a página não informa algo, está escrito "não informado".

## Resumo

| Iniciativa | O que faz | Histórico entre versões | Prova de integridade verificável por terceiros |
|---|---|---|---|
| sicar-mcp | Servidor MCP com busca por código, ponto e sobreposição | Não: um snapshot | Não informada |
| Source Cooperative (CAR nacional) | GeoParquet nacional de AREA_IMOVEL | Não informado | Não informada |
| Base dos Dados (`br_sfb_sicar`) | Snapshots empilhados por UF e data | Sim, de 2026-06-02 a 2026-08-04 | Não informada |
| Zenodo | Acervo citável com DOI | Não localizado depósito do CAR | O DOI fixa o arquivo depositado |
| consulta.car.gov.br | Download oficial por UF, município e tema | Não: só a versão vigente | Não |
| Conecta gov.br | APIs SICAR para órgãos públicos | Não informado | Não informada |
| Registro Rural | Consulta, relatórios e alerta de mudança, pago | Alerta de mudança, sem histórico publicado | Não informada |
| MapBiomas Monitor do Crédito Rural | Cruza operações do Sicor com o CAR e camadas ambientais | Não se aplica | Não se aplica |

O que o CAR Aberto acrescenta é a combinação: histórico por registro entre disponibilizações, com cada snapshot
comprometido num log append-only assinado, e prova offline de presença ou ausência de um imóvel. Não encontramos uso público
desse tipo de log para o CAR nas iniciativas acima.

## sicar-mcp

Fonte: https://github.com/bnovarini/sicar-mcp (README consultado em 2026-12).

- Faz: servidor MCP com sete ferramentas, entre elas busca por código, imóveis que contêm um ponto, sobreposição entre
  imóveis e resumo por município. Dados em Parquet por município, ordenados por Hilbert, consultados com DuckDB.
- Origem declarada: GeoServer do SFB, coletado em 8 e 9 de outubro de 2026 (8.537.561 imóveis), mais totais por camada
  vindos da Base dos Dados. Em 2026-11-20 o GeoServer não oferecia camadas para acesso anônimo ([fontes.md](fontes.md)).
- Não faz: guarda um único snapshot; não descreve hash nem prova de integridade. O próprio README diz que os termos de
  redistribuição não foram confirmados com o SFB e que o código CAR não prova posse nem titularidade.

## Source Cooperative: CAR nacional

Fonte: https://source.coop/tristangruppwri/cadastral/brazil-car-area-imovel/AGENTS.md

- Faz: GeoParquet 1.1 nacional da camada AREA_IMOVEL (8.453.552 linhas, EPSG:4326, zstd, cerca de 3,26 GB), dentro de uma
  coleção de dados cadastrais de vários países.
- Não faz: a página não informa a data de extração do Sicar, não descreve versões nem hash. Licença marcada como "other",
  com a observação de que o Sicar não publica licença nem termos de uso para AREA_IMOVEL.

## Base dos Dados

Fontes: https://basedosdados.org/dataset/6b687e32-32bb-4dd6-ac8b-7dfa011ac619 e
https://github.com/basedosdados/pipelines/issues/2184

- Faz: "snapshots empilhados por data de disponibilização por Unidade da Federação", com perímetros e feições ambientais em
  WGS84. Cobertura temporal declarada: 2026-06-02 a 2026-08-04.
- Situação: a issue 2184, aberta em 2026-10-07, relata que as nove tabelas não são atualizadas desde 2026-08-21 porque o
  fluxo está pausado.
- Não faz: não descreve hash, raiz por snapshot nem prova verificável fora do BigQuery. Para o CAR Aberto é a melhor fonte de
  backfill do período de junho a agosto.

## Zenodo

- Faz: acervo científico com DOI e arquivo fixo por versão.
- Nesta busca não localizamos um depósito com snapshots do CAR. Continua como destino possível para depositar snapshots e
  checkpoints do CAR Aberto, e como fonte de backfill se alguém tiver depositado versões antigas.

## consulta.car.gov.br

Fonte: levantamento próprio em [fontes.md](fontes.md).

- Faz: download oficial por UF na base de downloads (com captcha) e, na nova plataforma, por UF, município e tema em CSV e
  GPKG, com login gov.br.
- Não faz: acesso anônimo e automatizável, consulta pontual, leitura parcial por HTTP, versões anteriores.

## Conecta gov.br: APIs SICAR

Fontes: https://www.gov.br/conecta/catalogo/apis/sicar-imovel,
https://www.gov.br/conecta/catalogo/apis/sicar-tema, https://www.gov.br/conecta/catalogo/apis/consulta-sicar-cpf-cnpj

- Faz: consulta por código do imóvel com situação (ativo, pendente, cancelado, retificado), tipo, município, área, módulos
  fiscais, adesão ao PRA e dados do cadastrante. Provida pelo MGI, Diretoria de Cadastro Ambiental Rural.
- Público-alvo declarado: órgãos e entidades da administração pública. Não é aberta ao cidadão nem a pesquisadores.
- Não faz: histórico entre disponibilizações nem prova verificável por terceiros (não informado na página).

## Registro Rural

Fontes: https://www.registrorural.com.br/ e https://empresas.registrorural.com.br/

- Faz: consulta de imóveis por CAR, SIGEF e INCRA, mapa, relatórios em PDF, API empresarial e alerta por e-mail quando o
  Sicar muda. Diz atualizar CAR e Sicar mensalmente. Conta grátis busca e abre fichas; dados e relatórios usam créditos
  pagos, com planos a partir de R$ 49,90 por mês.
- Não faz: não publica o histórico de versões nem descreve prova de integridade. O próprio site recomenda validar nas fontes
  primárias.

## MapBiomas Monitor do Crédito Rural

Fonte: https://brasil.mapbiomas.org/en/?p=8345

- Faz: integra operações do Sicor e do Proagro (desde 2019, atualização mensal) com camadas públicas e classifica a
  sobreposição entre a gleba financiada e o CAR declarado (incluída a partir de 95% de sobreposição).
- Não faz: a página diz que as classificações não são avaliação jurídica nem regulatória e que o monitor não valida nem
  corrige o Sicor. Usa o CAR vigente; não publica o histórico do CAR nem prova de qual versão foi usada.
- Relação com o CAR Aberto: é um consumidor natural. Uma prova de snapshot permitiria dizer com qual versão do CAR cada
  cruzamento foi feito.
