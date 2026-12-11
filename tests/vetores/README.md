# Vetores de teste da árvore Merkle

Origem: repositório público transparency-dev/merkle (Apache-2.0, Google LLC),
commit 29b90f24a06d3f3fc564771b568414cb76227931, baixado em 2026-12-11.

| Arquivo aqui | Origem no repositório |
|---|---|
| `transparency_dev_inclusao.json` | `testdata/inclusion/**/*.json`, todos os casos, com o caminho original em `arquivo` |
| `transparency_dev_consistencia.json` | `testdata/consistency/**/*.json`, todos os casos, com o caminho original em `arquivo` |
| raízes e entradas em `tests/test_merkle.py` | `testonly/constants.go` (LeafInputs, RootHashes) |

Os casos com `wantErr: true` são provas adulteradas (bit trocado, lixo no fim, raiz errada, tamanho errado)
e precisam ser rejeitadas. Hashes em base64, como no JSON original. Conteúdo não alterado, só agrupado em um arquivo por tipo.
