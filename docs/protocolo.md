# Protocolo do log verificável (v1)

Este documento especifica como o CAR Aberto registra cada snapshot de forma que qualquer pessoa possa verificar, offline,
se um imóvel estava ou não num snapshot e se o histórico publicado não foi reescrito. O código de referência está em
`car_aberto/canonico.py` e `car_aberto/log/`.

## O que o log prova e o que não prova

Prova:

- que o CAR Aberto observou na fonte pública, na data do snapshot, exatamente estes registros (bytes canônicos e hash);
- que um `cod_imovel` estava presente, com quais versões, ou ausente daquele snapshot;
- que o log só cresceu: um checkpoint mais novo contém todos os anteriores sem alteração.

Não prova:

- que o dado declarado é verdadeiro (o CAR é autodeclaratório);
- a situação atual do imóvel no Sicar nem a validade para crédito, que continuam sendo consultadas no Sicar ou no SICOR;
- nada com valor de certidão oficial: a assinatura é do CAR Aberto, não do Serviço Florestal Brasileiro.

Ver também [limites.md](limites.md).

## 1. Registro canônico v1

Cada linha do snapshot vira uma sequência de bytes determinística:

```
CARABERTO-REGISTRO-V1\n  ||  campo_1 || campo_2 || ... || campo_13
```

As colunas entram sempre nesta ordem: `cod_imovel`, `cod_tema`, `nom_tema`, `mod_fiscal`, `num_area`, `ind_status`,
`ind_tipo`, `des_condic`, `municipio`, `cod_estado`, `dat_criaca`, `dat_atuali`, `geometry`.

Cada campo é `tag (1 byte) || comprimento (uint32 big-endian) || valor`:

| Tag | Tipo | Valor |
|---:|---|---|
| 0 | nulo | vazio |
| 1 | texto | UTF-8 normalizado em NFC |
| 2 | número | float64 big-endian; NaN vira nulo, -0,0 vira 0,0 |
| 3 | data | ISO 8601 `AAAA-MM-DD` |
| 4 | geometria | WKB ISO, little-endian, 2D |

Geometria canônica: `make_valid`, conversão para MultiPolygon, `set_precision` numa grade de 1e-7 grau, MultiPolygon de
novo e `normalize`. Geometria vazia depois disso vira nulo.

### Escolha da grade

1e-7 grau equivale a cerca de 1 cm no terreno. Medido na fixture de
testes com `scripts/medir_grade.py` (200 geometrias de GO):

| Grade | Variação de área, mediana | p95 | Máximo | Geometrias perdidas |
|---|---:|---:|---:|---:|
| 1e-8 grau | 0,000055% | | | 0 |
| 1e-7 grau (escolhida) | 0,00053% | 0,0044% | 0,0084% | 0 |
| 1e-6 grau | 0,0054% | | | 0 |

A variação na grade escolhida fica duas ordens de grandeza abaixo da divergência entre a área calculada e `num_area`
(mediana 0,046%, [metricas.md](metricas.md)). A medição em GO completo está pendente.

## 2. Identidade

- `id_versao` = SHA-256 dos bytes canônicos, 64 caracteres hex. É o identificador usado em todas as provas.
- `id_registro` continua sendo a chave interna do lago (16 hex, sem `dat_atuali`, usada pelo diff). Agora é derivado de
  SHA-256 das colunas de conteúdo e nunca aparece numa prova.

## 3. Árvore Merkle

Árvore de RFC 9162, seção 2.1, com SHA-256:

- folha: `SHA-256(0x00 || dado)`
- nó: `SHA-256(0x01 || esquerda || direita)`
- árvore vazia: `SHA-256("")`

Provas de inclusão (seção 2.1.3) e de consistência (seção 2.1.4) seguem os algoritmos de verificação da RFC.
A implementação passa nos vetores de teste públicos do transparency-dev/merkle ([tests/vetores](../tests/vetores)).

## 4. Raiz por snapshot

Uma árvore por par (UF, data). As folhas são ordenadas por (`cod_imovel`, `id_versao`) e cada dado de folha é:

```
CARABERTO-FOLHA-V1\n || comprimento de cod_imovel (uint16 big-endian) || cod_imovel (UTF-8) || id_versao (32 bytes)
```

Prova de um código: todas as folhas daquele código mais a vizinha anterior e a posterior, em índices consecutivos, cada
uma com seu caminho de inclusão. Como as folhas estão ordenadas e os índices são contíguos, o verificador sabe que não há
outra versão do código escondida. Sem folhas do código, as duas vizinhas adjacentes provam a ausência (ou a primeira e a
última folha, nas pontas).

## 5. Log global

O log é append-only. Cada entrada é o compromisso de um snapshot em JSON canônico (chaves ordenadas, sem espaços, ASCII):

```json
{"contagem":246211,"data_snapshot":"2026-11-01","fonte":"...","raiz":"<hex>","sha256_manifest":"<hex>","uf":"go","versao":"car-aberto/compromisso/v1","versao_esquema":"registro-v1"}
```

A folha do log é o hash RFC 9162 desses bytes. O mesmo (UF, data, esquema) não pode entrar duas vezes.
Snapshots devem ser publicados em ordem cronológica.

## 6. Checkpoint assinado

Formato C2SP tlog-checkpoint, três linhas:

```
github.com/guiaech/inovacar/log
<tamanho do log>
<raiz em base64>
```

Assinado como C2SP signed-note com Ed25519 (tipo de chave 0x01). A linha de assinatura começa com o caractere U+2014
exigido pela especificação, um espaço, o nome da chave, um espaço e base64(id_chave || assinatura), onde
id_chave = SHA-256(nome || 0x0A || 0x01 || chave_publica)[:4].

A chave pública fica em `docs/chave_publica.txt` no formato de chave de verificação do signed-note. A chave privada nunca
entra no repositório: fica em `~/.car-aberto/chave_privada` (permissão 600) ou na variável `CAR_ABERTO_CHAVE`.

Os arquivos do log são gravados com LF em qualquer sistema operacional, porque a assinatura é sobre esses bytes.

### Carimbo de tempo RFC 3161

Cada checkpoint recebe um carimbo de tempo da FreeTSA (https://freetsa.org/tsr), gravado ao lado como
`log/checkpoints/<N>.tsr`. Há dois caminhos para isso:

- na publicação, com `car-aberto publicar --carimbo`;
- depois, com `car-aberto carimbar`, que carimba os checkpoints que ainda não têm carimbo válido.

O dado carimbado é o texto do checkpoint `log/checkpoints/<N>.txt`, em UTF-8 com LF: o SHA-256 dele vai no pedido.

`car-aberto verificar --carimbo <N>.tsr` confere, sem rede e sem openssl:

1. O status concedido pela TSA.
2. Que o messageImprint é igual ao SHA-256 do checkpoint da prova.
3. O messageDigest e o content-type nos atributos assinados.
4. A assinatura da TSA.
5. Que o certificado da TSA foi emitido pela raiz `docs/tsa/freetsa_cacert.pem`, tem uso estendido timeStamping e era
   válido na data do carimbo.

O mesmo resultado sai de
`openssl ts -verify -data <N>.txt -in <N>.tsr -CAfile docs/tsa/freetsa_cacert.pem -untrusted docs/tsa/freetsa_tsa.crt`.

O carimbo prova que o checkpoint existia naquela data. Assim, nem o operador do log consegue antedatar um snapshot.
A raiz da FreeTSA (SHA-256 A6:37:9E:7C:...:1D:18:AA:BC) fica versionada no repositório; trocar de TSA é trocar esse arquivo.

## 7. Formato da prova

`car-aberto provar` gera um JSON `car-aberto/prova/v1` com: os registros do código (com a geometria em WKB hex), a prova
de snapshot, o compromisso do snapshot, o caminho de inclusão no log e o checkpoint assinado.

`car-aberto verificar` checa, nesta ordem: a assinatura e a origem do checkpoint; a inclusão do compromisso no log; a prova
de snapshot contra a raiz do compromisso; e recalcula o `id_versao` de cada registro, que precisa bater com as folhas.
Qualquer falha encerra com código 2.

`car-aberto consistencia --desde N` gera `car-aberto/consistencia/v1`, que prova que o checkpoint atual estende o de
tamanho N.

A prova embutida continua aceita por `car-aberto verificar prova.json`. Se ela trouxer o campo `carimbo` (o `.tsr` em
base64), ou se o carimbo vier em `--carimbo`, o RFC 3161 também é conferido.

## 7.1 Tiles e prova sob demanda

As árvores são publicadas em tiles estáticos no padrão C2SP tlog-tiles (https://c2sp.org/tlog-tiles), o mesmo do
Certificate Transparency estático e do Go sumdb.

| Prefixo no bucket | Árvore | Entradas (`tile/entries/`) |
|---|---|---|
| `log/` | log global, com tiles parciais de todos os tamanhos já assinados | JSON canônico de cada compromisso |
| `log/snapshots/<uf>/<data>/` | árvore do snapshot | `dado_folha` de cada folha (prefixo, `cod_imovel`, `id_versao`) |

Regras dos tiles:

- Tile de hash `tile/<L>/<N>`: até 256 hashes do nível 8·L (altura 8).
- Tile parcial: `tile/<L>/<N>.p/<W>`.
- N em grupos de 3 dígitos, com `x` em todos menos o último: 1234067 vira `x001/x234/067`.
- Tile de entradas: as folhas cruas, cada uma com prefixo uint16 big-endian de tamanho.
- Só entram subárvores completas.
- Os tiles são gerados por `car-aberto publicar` e por `car-aberto tiles`, e enviados com o resto de `data/log`.

O `historico.json` de cada imóvel não traz mais a prova. Para cada snapshot em que uma versão do imóvel apareceu, ele leva:

- `indice_folha`: índice da primeira folha do código na árvore do snapshot;
- `folhas`: quantas folhas o código tem;
- `indice_log`: índice do compromisso no log;
- `checkpoint`: o checkpoint em que o snapshot entrou, por exemplo `log/checkpoints/2.txt`.

Snapshots sem mudança não reescrevem o histórico. Assim, um mês sem evento não regrava o arquivo do imóvel.

`car-aberto verificar --url <URL pública> --uf go --cod-imovel <cod> [--snapshot <data>]` monta a prova sozinho, só com
GETs estáticos:

1. Baixa `log/checkpoint` e, se existir, `log/checkpoints/<N>.tsr`.
2. Lê nos tiles do log a entrada do snapshot e calcula o caminho de inclusão.
3. Acha as folhas do código na árvore do snapshot, mais as vizinhas.
   - Com a dica do `historico.json`, gasta 1 ou 2 tiles de entradas.
   - Sem a dica, faz busca binária nos tiles de entradas, com cerca de 10 GETs.
4. Calcula o caminho de inclusão de cada folha a partir dos tiles de hash. Cada nó completo sai de um tile e é recomposto
   localmente.
5. Lê os registros do código no GeoParquet por Range Request (tabela por código e DuckDB httpfs).
6. Monta um `car-aberto/prova/v1` e chama a mesma verificação da prova embutida, incluindo o carimbo.

Nenhum tile precisa ser confiável: tile adulterado leva a raiz errada, e a verificação falha contra o checkpoint assinado.

## 8. Números

Ver [metricas.md](metricas.md), seção 5. Na árvore sintética do tamanho de GO (246.211 folhas) o caminho tem 18 hashes,
a prova de snapshot tem cerca de 4,3 kB e verifica em menos de 1 ms.
