# Plano de adoção em fases

O CAR Aberto foi desenhado para começar sem depender do governo e terminar como o jeito oficial de publicar a base.
Cada fase funciona sozinha e pode ser revertida sem perda para quem usa o Sicar hoje.

Os custos vêm de [custos.md](custos.md): preços do Cloudflare R2 de 2026-12-20 aplicados ao que foi medido em GO (publicado)
e em PA (só local), extrapolado com premissas explícitas para alguns estados e para o país.

| Cenário | Imóveis | Custo mensal do bucket (ano 1) |
|---|---:|---:|
| Piloto GO | 246 mil | US$ 0,00 (dentro da franquia; US$ 0,54 sem ela) |
| Adoção com alguns estados | 1,5 milhão | cerca de US$ 2 |
| Nacional | 8 milhões | cerca de US$ 27 |

## Fase 0: espelho independente com prova de observação (protótipo atual)

- O que é: o CAR Aberto baixa a base pública por UF (desde 2026-12-17, o GPKG da consulta nova do Sicar), publica GeoParquet, guarda o histórico e registra cada snapshot
  no log assinado com a chave do projeto.
- O que exige do governo: nada. Usa só a consulta pública, com download manual e sem contornar captcha.
- Critério de sucesso: GO publicado com pelo menos dois snapshots no log; qualquer pessoa verifica offline uma prova de
  presença, uma de ausência e a consistência do log usando só `docs/chave_publica.txt`.
- Custo medido: US$ 0,00 por mês, porque cabe na franquia do R2. GO publicado, com três snapshots, ocupa 1,81 GB e 499.217 objetos.
  Num mês típico, cada snapshot novo acrescenta cerca de 0,2 GB e regrava cerca de 43,5 mil objetos ([custos.md](custos.md)).
- Como reverter: apagar o bucket. Nada no Sicar muda.
- Limite: a prova atesta o que o CAR Aberto observou, não o que o SFB publicou ([limites.md](limites.md)).

## Fase 1: o SFB roda o publicador sobre o arquivo da base de downloads (meta da aceleração)

- O que é: o mesmo código roda dentro do SFB ou do MGI, sobre o arquivo que já vai para a base de downloads, e o checkpoint
  passa a ser assinado com uma chave do SFB.
- O que exige do governo: uma máquina ou função agendada com acesso ao arquivo da base de downloads, um bucket público e a
  guarda da chave Ed25519 do órgão. Não muda o Sicar nem o fluxo de inscrição.
- Critério de sucesso: um mês de publicações com checkpoint assinado pelo SFB, raiz de cada UF batendo com a da Fase 0 para
  o mesmo arquivo, e o log consistente entre os meses.
- Custo estimado:
  - Horas de equipe para implantar.
  - Bucket: cerca de US$ 2 por mês com alguns estados e cerca de US$ 27 por mês com o país inteiro ([custos.md](custos.md)).
  - Execução: em GO, a API inteira é gerada em 147 s em memória numa máquina comum, e só o que mudou é gravado e enviado.
- Como reverter: parar o agendamento. O log já publicado continua verificável; a base de downloads continua como está.

## Fase 2: exportação diária ou incremental do Sicar

- O que é: o Sicar passa a exportar mudanças com mais frequência que a mensal, e cada exportação vira um snapshot no log.
- O que exige do governo: uma rotina de exportação no Sicar (completa diária ou só os registros alterados) e a decisão de
  quais colunas públicas entram.
- Critério de sucesso: atraso entre a mudança no Sicar e a publicação menor que um dia, com o diff por registro igual ao de
  uma exportação completa do mesmo dia.
- Custo estimado: o desenvolvimento no Sicar não foi estimado.
  - Bucket: a republicação incremental só envia o que mudou. Snapshots mais frequentes aumentam as escritas na proporção
    dos imóveis alterados, não do tamanho da base.
  - Escala: 1,41 milhão de PutObject por mês no cenário nacional mensal, a US$ 4,50 por milhão.
- Como reverter: voltar à exportação mensal da Fase 1. O log aceita qualquer frequência.

## Fase 3: downloads e bancos migram para o CAR Aberto

- O que é: o download oficial e as consultas automatizadas (bancos, órgãos, pesquisadores) passam a usar os arquivos e as
  provas do CAR Aberto, com a chave do SFB.
- O que exige do governo: comunicação oficial, URL estável e compromisso de manter o log append-only.
- Critério de sucesso: queda mensurável no tráfego de download completo por UF e uso das provas em pelo menos uma instituição
  financeira ou órgão, a definir com o SFB.
- Custo estimado: a leitura domina.
  - No cenário nacional, 1 milhão de consultas analíticas e 10 milhões de GETs por mês custam cerca de US$ 23 de requisições.
  - Egress é zero ([custos.md](custos.md)).
  - A leitura mediana é de 4,0 MB por consulta, contra 168,6 MB do zip da UF ([metricas.md](metricas.md)).
- Como reverter: reativar o download por UF, que nunca precisa ser desligado.
