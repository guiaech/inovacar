"""Log global append-only e checkpoint assinado.

Cada entrada do log e o compromisso de um snapshot: uf, data, versao do esquema canonico, raiz,
contagem e SHA-256 do manifest da fonte original. A entrada vira folha RFC 9162 pelos bytes do
seu JSON canonico (chaves ordenadas, sem espacos, ASCII).

Checkpoint no formato C2SP tlog-checkpoint (https://c2sp.org/tlog-checkpoint): origem, tamanho e
raiz em base64, assinado como C2SP signed-note (https://c2sp.org/signed-note) com Ed25519
(tipo 0x01). A linha de assinatura comeca pelo caractere U+2014 exigido pela especificacao,
escrito aqui como escape.

Carimbo de tempo RFC 3161: pedido DER montado aqui; a resposta da TSA e guardada ao lado do
checkpoint e verificada com `openssl ts -verify`.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import secrets
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from car_aberto import config
from car_aberto.log.merkle import Arvore, ProvaInvalida, hash_folha

TRAVESSAO = "—"  # exigido pela especificacao signed-note no inicio da linha de assinatura
TIPO_ED25519 = 0x01
VERSAO_COMPROMISSO = "car-aberto/compromisso/v1"


# Compromissos e log ------------------------------------------------------------------------


def bytes_canonicos(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def compromisso(
    uf: str,
    data_snapshot: str,
    versao_esquema: str,
    raiz: bytes,
    contagem: int,
    sha256_manifest: str | None,
    fonte: str,
) -> dict:
    return {
        "versao": VERSAO_COMPROMISSO,
        "uf": uf.lower(),
        "data_snapshot": data_snapshot,
        "versao_esquema": versao_esquema,
        "raiz": raiz.hex(),
        "contagem": int(contagem),
        "sha256_manifest": sha256_manifest,
        "fonte": fonte,
    }


def hash_entrada(entrada: dict) -> bytes:
    return hash_folha(bytes_canonicos(entrada))


class LogGlobal:
    """Entradas em entradas.jsonl (uma por linha, so acrescenta) e checkpoints em checkpoints/."""

    def __init__(self, diretorio: Path | None = None, origem: str | None = None):
        self.dir = diretorio or config.DIR_LOG
        self.origem = origem or config.ORIGEM_LOG
        self.arquivo = self.dir / "entradas.jsonl"

    def entradas(self) -> list[dict]:
        if not self.arquivo.exists():
            return []
        linhas = self.arquivo.read_text(encoding="ascii").splitlines()
        return [json.loads(x) for x in linhas if x.strip()]

    def arvore(self) -> Arvore:
        return Arvore(hash_entrada(e) for e in self.entradas())

    def adicionar(self, entrada: dict) -> int:
        """Acrescenta a entrada e devolve o indice. Recusa snapshot ja publicado."""
        chave = (entrada["uf"], entrada["data_snapshot"], entrada["versao_esquema"])
        for e in self.entradas():
            if (e["uf"], e["data_snapshot"], e["versao_esquema"]) == chave:
                raise ValueError(f"snapshot ja publicado no log: {chave}")
        self.dir.mkdir(parents=True, exist_ok=True)
        indice = len(self.entradas())
        with self.arquivo.open("ab") as f:
            f.write(bytes_canonicos(entrada) + b"\n")
        return indice

    def texto_checkpoint(self) -> str:
        arv = self.arvore()
        return texto_checkpoint(self.origem, arv.tamanho, arv.raiz())

    def gravar_checkpoint(self, nota: str) -> Path:
        tamanho = ler_checkpoint(nota.split("\n\n")[0] + "\n").tamanho
        (self.dir / "checkpoints").mkdir(parents=True, exist_ok=True)
        (self.dir / "checkpoints" / f"{tamanho}.txt").write_text(
            nota, encoding="utf-8", newline="\n"
        )
        (self.dir / "checkpoint").write_text(nota, encoding="utf-8", newline="\n")
        return self.dir / "checkpoint"


# Checkpoint --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Checkpoint:
    origem: str
    tamanho: int
    raiz: bytes


def texto_checkpoint(origem: str, tamanho: int, raiz: bytes) -> str:
    return f"{origem}\n{tamanho}\n{base64.b64encode(raiz).decode()}\n"


def ler_checkpoint(texto: str) -> Checkpoint:
    linhas = texto.split("\n")
    if len(linhas) < 4 or linhas[-1] != "" or any(x == "" for x in linhas[:3]):
        raise ProvaInvalida("checkpoint mal formado")
    tamanho = linhas[1]
    if not tamanho.isdigit() or (len(tamanho) > 1 and tamanho[0] == "0"):
        raise ProvaInvalida("tamanho do checkpoint mal formado")
    raiz = _b64(linhas[2])
    if len(raiz) != 32:
        raise ProvaInvalida("raiz do checkpoint mal formada")
    return Checkpoint(linhas[0], int(tamanho), raiz)


def _b64(s: str) -> bytes:
    try:
        b = base64.b64decode(s, validate=True)
    except (binascii.Error, ValueError) as e:
        raise ProvaInvalida("base64 invalido") from e
    if base64.b64encode(b).decode() != s:
        raise ProvaInvalida("base64 nao canonico")
    return b


# Chaves e nota assinada (C2SP signed-note, Ed25519) ----------------------------------------


def id_chave(nome: str, publica: bytes) -> bytes:
    return hashlib.sha256(nome.encode() + b"\n" + bytes([TIPO_ED25519]) + publica).digest()[:4]


def _conferir_nome(nome: str) -> None:
    if not nome or any(c.isspace() or c == "+" for c in nome):
        raise ValueError("nome de chave vazio ou com espaco ou +")


def gerar_chave(nome: str) -> tuple[str, str]:
    """Devolve (chave privada, chave de verificacao) no formato texto do Go note/C2SP."""
    _conferir_nome(nome)
    priv = Ed25519PrivateKey.generate()
    semente = priv.private_bytes_raw()
    pub = priv.public_key().public_bytes_raw()
    kid = id_chave(nome, pub).hex()
    tipo = bytes([TIPO_ED25519])
    privada = f"PRIVATE+KEY+{nome}+{kid}+{base64.b64encode(tipo + semente).decode()}"
    verificacao = f"{nome}+{kid}+{base64.b64encode(tipo + pub).decode()}"
    return privada, verificacao


@dataclass(frozen=True)
class Assinante:
    nome: str
    chave: Ed25519PrivateKey

    @classmethod
    def de_texto(cls, texto: str) -> Assinante:
        partes = texto.strip().split("+", 4)
        if len(partes) != 5 or partes[:2] != ["PRIVATE", "KEY"]:
            raise ValueError("chave privada mal formada")
        nome, kid, dado = partes[2], partes[3], base64.b64decode(partes[4])
        if dado[0] != TIPO_ED25519 or len(dado) != 33:
            raise ValueError("chave privada nao e Ed25519")
        chave = Ed25519PrivateKey.from_private_bytes(dado[1:])
        if id_chave(nome, chave.public_key().public_bytes_raw()).hex() != kid:
            raise ValueError("id da chave nao confere")
        return cls(nome, chave)

    def assinar(self, texto: str) -> str:
        if not texto.endswith("\n"):
            raise ValueError("texto da nota precisa terminar em nova linha")
        pub = self.chave.public_key().public_bytes_raw()
        assinatura = self.chave.sign(texto.encode("utf-8"))
        sig = base64.b64encode(id_chave(self.nome, pub) + assinatura).decode()
        return f"{texto}\n{TRAVESSAO} {self.nome} {sig}\n"


@dataclass(frozen=True)
class Verificador:
    nome: str
    kid: bytes
    chave: Ed25519PublicKey

    @classmethod
    def de_texto(cls, texto: str) -> Verificador:
        partes = texto.strip().split("+", 2)
        if len(partes) != 3:
            raise ValueError("chave de verificacao mal formada")
        nome, kid, dado = partes[0], bytes.fromhex(partes[1]), base64.b64decode(partes[2])
        if len(dado) != 33 or dado[0] != TIPO_ED25519:
            raise ValueError("chave de verificacao nao e Ed25519")
        if id_chave(nome, dado[1:]) != kid:
            raise ValueError("id da chave de verificacao nao confere")
        return cls(nome, kid, Ed25519PublicKey.from_public_bytes(dado[1:]))

    def abrir(self, nota: str) -> str:
        """Confere a assinatura e devolve o texto da nota. Levanta ProvaInvalida."""
        i = nota.rfind("\n\n")
        if i < 0 or not nota.endswith("\n"):
            raise ProvaInvalida("nota sem bloco de assinaturas")
        texto, assinaturas = nota[: i + 1], nota[i + 2 :]
        conhecidas = 0
        for linha in assinaturas.splitlines():
            prefixo = f"{TRAVESSAO} "
            if not linha.startswith(prefixo):
                raise ProvaInvalida("linha de assinatura mal formada")
            partes = linha[len(prefixo) :].split(" ")
            if len(partes) != 2:
                raise ProvaInvalida("linha de assinatura mal formada")
            nome, sig = partes[0], _b64(partes[1])
            if nome != self.nome or sig[:4] != self.kid:
                continue
            conhecidas += 1
            try:
                self.chave.verify(sig[4:], texto.encode("utf-8"))
            except InvalidSignature as e:
                raise ProvaInvalida("assinatura invalida") from e
        if not conhecidas:
            raise ProvaInvalida("nenhuma assinatura da chave conhecida")
        return texto


def carregar_assinante() -> Assinante:
    """Chave privada fora do repositorio: CAR_ABERTO_CHAVE (texto) ou o arquivo em
    CAR_ABERTO_ARQUIVO_CHAVE (padrao ~/.car-aberto/chave_privada)."""
    texto = os.environ.get("CAR_ABERTO_CHAVE")
    if not texto:
        arq = Path(os.environ.get("CAR_ABERTO_ARQUIVO_CHAVE", config.ARQUIVO_CHAVE_PADRAO))
        arq = arq.expanduser()
        if not arq.exists():
            raise FileNotFoundError(f"chave privada nao encontrada em {arq}; rode car-aberto chave")
        texto = arq.read_text(encoding="ascii")
    return Assinante.de_texto(texto)


# Carimbo de tempo RFC 3161 -----------------------------------------------------------------

_SHA256_ALG = bytes.fromhex("300d06096086480165030402010500")


def _der(tag: int, conteudo: bytes) -> bytes:
    n = len(conteudo)
    if n < 0x80:
        return bytes([tag, n]) + conteudo
    tam = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([tag, 0x80 | len(tam)]) + tam + conteudo


def _inteiro_der(v: int) -> bytes:
    b = v.to_bytes(max(1, (v.bit_length() + 8) // 8), "big", signed=False)
    return _der(0x02, b)


def pedido_carimbo(resumo_sha256: bytes, nonce: int | None = None) -> bytes:
    """TimeStampReq DER (RFC 3161, secao 2.4.1) com certReq verdadeiro."""
    if len(resumo_sha256) != 32:
        raise ValueError("resumo SHA-256 precisa ter 32 bytes")
    imprint = _der(0x30, _SHA256_ALG + _der(0x04, resumo_sha256))
    corpo = _inteiro_der(1) + imprint
    if nonce is not None:
        corpo += _inteiro_der(nonce)
    corpo += b"\x01\x01\xff"
    return _der(0x30, corpo)


def carimbar(dado: bytes, url: str | None = None, timeout: float = 30) -> bytes:
    """Pede carimbo de tempo do SHA-256 de `dado` a uma TSA publica e devolve o TimeStampResp."""
    req = pedido_carimbo(hashlib.sha256(dado).digest(), nonce=secrets.randbits(63))
    r = urllib.request.Request(
        url or config.URL_TSA,
        data=req,
        headers={"Content-Type": "application/timestamp-query"},
    )
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        corpo = resp.read()
    if not corpo or corpo[0] != 0x30:
        raise ValueError("resposta da TSA nao e DER")
    return corpo
