"""Parametros fixos do pipeline. Mudar aqui muda a base inteira."""

from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DIR_DADOS = RAIZ / "data"
DIR_RAW = DIR_DADOS / "raw"
DIR_PARQUET = DIR_DADOS / "parquet"
DIR_H3 = DIR_DADOS / "h3"
DIR_CODIGO = DIR_DADOS / "codigo"
DIR_RELATORIOS = DIR_DADOS / "relatorios"
DIR_LOG = DIR_DADOS / "log"

# Log de transparencia. A origem e o nome da chave que assina os checkpoints (C2SP signed-note).
ORIGEM_LOG = "github.com/guiaech/inovacar/log"
# Chave privada fica fora do repositorio. Ver car_aberto/log/checkpoint.py.
ARQUIVO_CHAVE_PADRAO = "~/.car-aberto/chave_privada"
ARQUIVO_CHAVE_PUBLICA = RAIZ / "docs" / "chave_publica.txt"
# TSA publica e gratuita para o carimbo RFC 3161 (so usada com --carimbo).
URL_TSA = "https://freetsa.org/tsr"

# CRS de armazenamento: SIRGAS 2000 geografico, igual ao Sicar. Nunca converter para 4326.
CRS_BASE = "EPSG:4674"

# Albers de area igual, padrao IBGE para o Brasil. Usado so para calcular area.
CRS_AREA = (
    "+proj=aea +lat_0=-12 +lon_0=-54 +lat_1=-2 +lat_2=-22 "
    "+x_0=5000000 +y_0=10000000 +ellps=GRS80 +units=m +no_defs"
)

# Grade da geometria canonica, em graus (EPSG:4674). 1e-7 grau e cerca de 1,1 cm no equador.
# Mudar a grade muda todos os id_versao e raizes: exige nova versao do esquema canonico.
GRADE_PRECISAO = 1e-7

# Casas decimais do GeoJSON servido nas fichas da API (6 casas, cerca de 11 cm). So exibicao:
# o GeoParquet e o id_versao das folhas do log continuam na grade canonica acima.
CASAS_GEOJSON = 6

# Encoding padrao quando o shapefile nao traz .cpg.
ENCODING_PADRAO = "latin1"

# Esquema da camada AREA_IMOVEL (minusculas). Falta de qualquer coluna e erro.
COLUNAS_AREA_IMOVEL = [
    "cod_tema",
    "nom_tema",
    "cod_imovel",
    "mod_fiscal",
    "num_area",
    "ind_status",
    "ind_tipo",
    "des_condic",
    "municipio",
    "cod_estado",
    "dat_criaca",
    "dat_atuali",
]
COLUNAS_DATA = ["dat_criaca", "dat_atuali"]
FORMATO_DATA = "%d/%m/%Y"

# Fonte nova (consulta.car.gov.br, a partir da base de 2026-12-17): GPKG com a camada AREA_IMOVEL,
# texto UTF-8 com acentos, datas ISO, sem cod_tema e com num_retific. Ver docs/fontes.md.
CAMADA_GPKG = "AREA_IMOVEL"
FORMATO_DATA_GPKG = "%Y-%m-%d"
# Colunas que so a fonte nova traz: guardadas no GeoParquet, fora do registro canonico v1.
COLUNAS_EXTRAS = ["num_retific"]
# Primeira base da fonte nova. Um intervalo de snapshots que cruza esta data compara fontes com
# semantica diferente em ind_status, dat_criaca e dat_atuali (docs/historico.md).
INICIO_FONTE_GPKG = "2026-12-17"

# Codigo IBGE da UF (dois primeiros digitos do municipio).
COD_IBGE_UF = {"go": "52", "pa": "15", "rs": "43", "ba": "29"}

# H3
H3_RES_COBERTURA = 7
H3_RES_CENTROIDE = 9
# Medido em GO: 500 mil linhas por row group fazia a consulta por ponto ler 3,0 MB do indice;
# com 10 mil le 0,42 MB (platô a partir de 10 a 20 mil).
ROW_GROUP_H3 = 10_000

# Tabela auxiliar ordenada por cod_imovel. Medido em GO: com 50 mil linhas a etapa auxiliar
# le 3,25 MB; com 2 mil le 0,22 MB (minimo medido).
ROW_GROUP_CODIGO = 2_000

# GeoParquet
# Medido em GO (2026-11-01): com 50 mil linhas cada row group tem ~28 MB de geometria e uma
# consulta pontual le ~31 MB; com 5 mil le ~6 MB, e o arquivo cresce menos de 1%.
ROW_GROUP = 5_000
COMPRESSAO = "zstd"
# Nivel 19: em GO reduz o arquivo de 184 MB (nivel 3) para 146 MB. Escrita mais lenta,
# feita uma vez por snapshot; a leitura nao muda.
COMPRESSAO_NIVEL = 19
