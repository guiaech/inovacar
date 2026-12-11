# Limites: o que o CAR Aberto não substitui

## Atraso

Enquanto a fonte for a base de downloads, que até agora mostra indício de ciclo mensal ([fontes.md](fontes.md)), o CAR
Aberto pode estar até um mês atrás do Sicar. Uma retificação feita hoje só aparece no snapshot seguinte.

## Situação para crédito e para fiscalização

A situação final de um imóvel para crédito rural continua sendo conferida no Sicar ou no SICOR. Os indicadores do CAR
Aberto são informativos e não substituem a análise do órgão estadual.

## O que a prova atesta

A prova atesta observação e integridade: que o CAR Aberto viu exatamente aqueles registros na fonte pública, naquela data,
e que o histórico publicado não foi reescrito depois.

A prova não atesta:

- veracidade do dado declarado: o CAR é autodeclaratório;
- posse ou titularidade: o código CAR não prova nenhuma das duas;
- valor de certidão oficial: enquanto o checkpoint for assinado com a chave do CAR Aberto, e não com uma chave do SFB, a
  prova vale como registro independente, não como documento do governo ([adocao.md](adocao.md), Fase 1).

## O que o log não impede

- Um publicador desonesto poderia registrar um snapshot que não corresponde à fonte. O log impede reescrever o passado
  depois de publicado, não impede registrar errado na primeira vez. Por isso cada compromisso traz o SHA-256 do manifest
  do arquivo original, e qualquer pessoa que tenha guardado o mesmo arquivo pode recalcular a raiz.
- Quem guarda um checkpoint antigo detecta reescrita com a prova de consistência. Quem nunca guardou nenhum checkpoint
  depende de comparar com outras cópias (por exemplo um carimbo RFC 3161 ou um depósito com DOI).

## Cobertura

O protótipo cobre GO. Outras UFs usam o mesmo código, mas ainda não foram medidas.
