# Plano de adoção em fases

O CAR Aberto foi desenhado para começar sem depender do governo e terminar como o jeito oficial de publicar a base.
Cada fase funciona sozinha e pode ser revertida sem perda para quem usa o Sicar hoje.

Custos marcados "a medir na S5" serão medidos na sessão de implantação, com o bucket e a máquina reais. Não estimamos
números sem medição.

## Fase 0: espelho independente com prova de observação (protótipo atual)

- O que é: o CAR Aberto baixa a base de downloads por UF, publica GeoParquet, guarda o histórico e registra cada snapshot
  no log assinado com a chave do projeto.
- O que exige do governo: nada. Usa só a consulta pública, com download manual e sem contornar captcha.
- Critério de sucesso: GO publicado com pelo menos dois snapshots no log; qualquer pessoa verifica offline uma prova de
  presença, uma de ausência e a consistência do log usando só `docs/chave_publica.txt`.
- Custo estimado: armazenamento e transferência do bucket público, a medir na S5. A ordem de grandeza do armazenamento é
  171,7 MB publicados por snapshot de GO ([metricas.md](metricas.md)).
- Como reverter: apagar o bucket. Nada no Sicar muda.
- Limite: a prova atesta o que o CAR Aberto observou, não o que o SFB publicou ([limites.md](limites.md)).

## Fase 1: o SFB roda o publicador sobre o arquivo da base de downloads (meta da aceleração)

- O que é: o mesmo código roda dentro do SFB ou do MGI, sobre o arquivo que já vai para a base de downloads, e o checkpoint
  passa a ser assinado com uma chave do SFB.
- O que exige do governo: uma máquina ou função agendada com acesso ao arquivo da base de downloads, um bucket público e a
  guarda da chave Ed25519 do órgão. Não muda o Sicar nem o fluxo de inscrição.
- Critério de sucesso: um mês de publicações com checkpoint assinado pelo SFB, raiz de cada UF batendo com a da Fase 0 para
  o mesmo arquivo, e o log consistente entre os meses.
- Custo estimado: horas de equipe para implantar e custo de bucket e execução mensal, a medir na S5.
- Como reverter: parar o agendamento. O log já publicado continua verificável; a base de downloads continua como está.

## Fase 2: exportação diária ou incremental do Sicar

- O que é: o Sicar passa a exportar mudanças com mais frequência que a mensal, e cada exportação vira um snapshot no log.
- O que exige do governo: uma rotina de exportação no Sicar (completa diária ou só os registros alterados) e a decisão de
  quais colunas públicas entram.
- Critério de sucesso: atraso entre a mudança no Sicar e a publicação menor que um dia, com o diff por registro igual ao de
  uma exportação completa do mesmo dia.
- Custo estimado: desenvolvimento no Sicar e custo de execução diária, a medir na S5.
- Como reverter: voltar à exportação mensal da Fase 1. O log aceita qualquer frequência.

## Fase 3: downloads e bancos migram para o CAR Aberto

- O que é: o download oficial e as consultas automatizadas (bancos, órgãos, pesquisadores) passam a usar os arquivos e as
  provas do CAR Aberto, com a chave do SFB.
- O que exige do governo: comunicação oficial, URL estável e compromisso de manter o log append-only.
- Critério de sucesso: queda mensurável no tráfego de download completo por UF e uso das provas em pelo menos uma instituição
  financeira ou órgão, a definir com o SFB.
- Custo estimado: a medir na S5 com o tráfego real. A leitura mediana de 4,0 MB por consulta contra 168,6 MB do zip da UF
  ([metricas.md](metricas.md)) indica a direção, não o valor.
- Como reverter: reativar o download por UF, que nunca precisa ser desligado.
