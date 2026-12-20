"""Verificacao offline de carimbo de tempo RFC 3161 (TimeStampResp) sobre um checkpoint.

Confere, sem rede e sem openssl:
1. status da resposta concedido (granted ou grantedWithMods);
2. TSTInfo.messageImprint = SHA-256 do dado carimbado (o texto do checkpoint em UTF-8);
3. atributo messageDigest dos atributos assinados = hash do TSTInfo, e content-type id-ct-TSTInfo;
4. assinatura dos atributos assinados com a chave do certificado da TSA que veio no token;
5. certificado da TSA emitido pela raiz confiavel (docs/tsa/freetsa_cacert.pem), com uso
   estendido timeStamping, valido na data do carimbo.

A raiz confiavel e um arquivo publico versionado no repositorio; trocar de TSA e trocar o arquivo.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path

from asn1crypto import cms, tsp
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID

from car_aberto import config
from car_aberto.log.merkle import ProvaInvalida

RAIZ_TSA = config.RAIZ / "docs" / "tsa" / "freetsa_cacert.pem"
_HASHES = {
    "sha1": hashes.SHA1,
    "sha256": hashes.SHA256,
    "sha384": hashes.SHA384,
    "sha512": hashes.SHA512,
}


def _hash(nome: str):
    if nome not in _HASHES:
        raise ProvaInvalida(f"algoritmo de hash nao suportado no carimbo: {nome}")
    return _HASHES[nome]()


def _resumo(nome: str, dado: bytes) -> bytes:
    h = hashes.Hash(_hash(nome))
    h.update(dado)
    return h.finalize()


def _verificar_assinatura(chave, assinatura: bytes, dado: bytes, alg_hash: str) -> None:
    try:
        if isinstance(chave, rsa.RSAPublicKey):
            chave.verify(assinatura, dado, padding.PKCS1v15(), _hash(alg_hash))
        elif isinstance(chave, ec.EllipticCurvePublicKey):
            chave.verify(assinatura, dado, ec.ECDSA(_hash(alg_hash)))
        else:
            raise ProvaInvalida("tipo de chave da TSA nao suportado")
    except ProvaInvalida:
        raise
    except Exception as e:
        raise ProvaInvalida("assinatura do carimbo invalida") from e


def verificar_carimbo(tsr: bytes, dado: bytes, raiz_pem: bytes | None = None) -> dict:
    """Levanta ProvaInvalida se o carimbo nao vale para `dado`. Devolve data e TSA."""
    try:
        return _verificar(tsr, dado, raiz_pem)
    except ProvaInvalida:
        raise
    except (ValueError, TypeError, KeyError, AttributeError) as e:
        # asn1crypto decodifica sob demanda: byte adulterado aparece aqui como erro de parse
        raise ProvaInvalida(f"carimbo malformado: {type(e).__name__}") from e


def _verificar(tsr: bytes, dado: bytes, raiz_pem: bytes | None) -> dict:
    try:
        resp = tsp.TimeStampResp.load(tsr)
        status = resp["status"]["status"].native
    except Exception as e:
        raise ProvaInvalida("carimbo nao e um TimeStampResp DER") from e
    if status not in ("granted", "granted_with_mods"):
        raise ProvaInvalida(f"carimbo recusado pela TSA: {status}")
    token = resp["time_stamp_token"]
    if token["content_type"].native != "signed_data":
        raise ProvaInvalida("token do carimbo nao e SignedData")
    sd = token["content"]
    encap = sd["encap_content_info"]
    if encap["content_type"].native != "tst_info":
        raise ProvaInvalida("conteudo do token nao e TSTInfo")
    tst_der = encap["content"].contents
    tst = tsp.TSTInfo.load(tst_der)

    imprint = tst["message_imprint"]
    alg_imprint = imprint["hash_algorithm"]["algorithm"].native
    if imprint["hashed_message"].native != _resumo(alg_imprint, dado):
        raise ProvaInvalida("carimbo e de outro dado (messageImprint difere)")

    if len(sd["signer_infos"]) != 1:
        raise ProvaInvalida("carimbo precisa ter exatamente um assinante")
    si = sd["signer_infos"][0]
    alg_digest = si["digest_algorithm"]["algorithm"].native
    attrs = si["signed_attrs"]
    valores = {a["type"].native: a["values"][0] for a in attrs}
    if valores.get("content_type") is None or valores["content_type"].native != "tst_info":
        raise ProvaInvalida("atributo content-type ausente ou errado")
    if valores.get("message_digest") is None:
        raise ProvaInvalida("atributo messageDigest ausente")
    if valores["message_digest"].native != _resumo(alg_digest, tst_der):
        raise ProvaInvalida("messageDigest nao confere com o TSTInfo")

    # certificado do assinante, pelo issuer+serial do SignerInfo
    sid = si["sid"]
    if sid.name != "issuer_and_serial_number":
        raise ProvaInvalida("identificacao do assinante nao suportada")
    serial = sid.chosen["serial_number"].native
    certs = [
        x509.load_der_x509_certificate(c.chosen.dump())
        for c in sd["certificates"] or []
        if isinstance(c.chosen, cms.Certificate)
    ]
    cert = next((c for c in certs if c.serial_number == serial), None)
    if cert is None:
        raise ProvaInvalida("certificado da TSA ausente no token (pedido sem certReq?)")

    assinado = attrs.untag().dump()  # SET OF, tag 0x31, como exige a CMS
    alg_sig = si["signature_algorithm"]["algorithm"].native
    alg_hash_sig = alg_digest
    for nome in _HASHES:
        if alg_sig.startswith(nome):
            alg_hash_sig = nome
    _verificar_assinatura(cert.public_key(), si["signature"].native, assinado, alg_hash_sig)

    raiz = x509.load_pem_x509_certificate(raiz_pem or RAIZ_TSA.read_bytes())
    try:
        cert.verify_directly_issued_by(raiz)
    except Exception as e:
        raise ProvaInvalida("certificado da TSA nao foi emitido pela raiz confiavel") from e
    try:
        eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    except x509.ExtensionNotFound as e:
        raise ProvaInvalida("certificado da TSA sem uso estendido") from e
    if ExtendedKeyUsageOID.TIME_STAMPING not in eku:
        raise ProvaInvalida("certificado da TSA sem uso timeStamping")

    quando: dt.datetime = tst["gen_time"].native
    if not cert.not_valid_before_utc <= quando <= cert.not_valid_after_utc:
        raise ProvaInvalida("carimbo fora da validade do certificado da TSA")
    return {
        "data_carimbo": quando.astimezone(dt.UTC).isoformat().replace("+00:00", "Z"),
        "tsa": ", ".join(
            a.value
            for oid in (x509.NameOID.ORGANIZATION_NAME, x509.NameOID.COMMON_NAME)
            for a in cert.subject.get_attributes_for_oid(oid)
        ),
        "serial_carimbo": tst["serial_number"].native,
        "sha256_dado": hashlib.sha256(dado).hexdigest(),
    }


def arquivo_carimbo(dir_log: Path, tamanho: int) -> Path:
    return dir_log / "checkpoints" / f"{tamanho}.tsr"
