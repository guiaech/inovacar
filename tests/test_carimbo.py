"""Carimbo RFC 3161 sem rede: resposta real da FreeTSA guardada em tests/fixtures/carimbo."""

import datetime as dt
import shutil
import subprocess
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from car_aberto import cli
from car_aberto.log.carimbo import RAIZ_TSA, verificar_carimbo
from car_aberto.log.merkle import ProvaInvalida

FIX = Path(__file__).parent / "fixtures" / "carimbo"
DADO = (FIX / "dado.txt").read_bytes()
TSR = (FIX / "resposta.tsr").read_bytes()


def test_carimbo_valido():
    r = verificar_carimbo(TSR, DADO)
    assert r["data_carimbo"].startswith("2026-12-20T")
    assert "Free TSA" in r["tsa"]


def test_outro_dado_falha():
    with pytest.raises(ProvaInvalida, match="messageImprint"):
        verificar_carimbo(TSR, DADO + b"x")


def test_resposta_adulterada_falha():
    i = TSR.rfind(b"\x04\x20") - 40  # um byte dentro do TSTInfo assinado
    ruim = TSR[:i] + bytes([TSR[i] ^ 1]) + TSR[i + 1 :]
    with pytest.raises(ProvaInvalida):
        verificar_carimbo(ruim, DADO)


def test_lixo_falha():
    with pytest.raises(ProvaInvalida):
        verificar_carimbo(b"nao e der", DADO)


def test_outra_raiz_falha():
    chave = ec.generate_private_key(ec.SECP256R1())
    nome = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "raiz falsa")])
    agora = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(nome)
        .issuer_name(nome)
        .public_key(chave.public_key())
        .serial_number(1)
        .not_valid_before(agora - dt.timedelta(days=1))
        .not_valid_after(agora + dt.timedelta(days=1))
        .sign(chave, hashes.SHA256())
    )
    pem = cert.public_bytes(serialization.Encoding.PEM)
    with pytest.raises(ProvaInvalida, match="raiz confiavel"):
        verificar_carimbo(TSR, DADO, raiz_pem=pem)


@pytest.mark.skipif(shutil.which("openssl") is None, reason="sem openssl")
def test_openssl_concorda():
    r = subprocess.run(
        [
            "openssl",
            "ts",
            "-verify",
            "-data",
            str(FIX / "dado.txt"),
            "-in",
            str(FIX / "resposta.tsr"),
            "-CAfile",
            str(RAIZ_TSA),
            "-untrusted",
            str(RAIZ_TSA.parent / "freetsa_tsa.crt"),
        ],
        capture_output=True,
        text=True,
    )
    assert "Verification: OK" in r.stdout


def test_carimbar_checkpoints_idempotente(tmp_path, monkeypatch):
    (tmp_path / "checkpoints").mkdir()
    (tmp_path / "checkpoints" / "1.txt").write_bytes(DADO)
    chamadas = []
    monkeypatch.setattr(cli, "carimbar", lambda dado: chamadas.append(dado) or TSR)
    r = cli.carimbar_checkpoints(tmp_path)
    assert r[0]["ja_tinha"] is False and (tmp_path / "checkpoints" / "1.tsr").read_bytes() == TSR
    r = cli.carimbar_checkpoints(tmp_path)
    assert r[0]["ja_tinha"] is True and len(chamadas) == 1


def test_carimbar_recusa_resposta_de_outro_dado(tmp_path, monkeypatch):
    (tmp_path / "checkpoints").mkdir()
    (tmp_path / "checkpoints" / "1.txt").write_bytes(DADO + b"outro")
    monkeypatch.setattr(cli, "carimbar", lambda dado: TSR)
    with pytest.raises(ProvaInvalida):
        cli.carimbar_checkpoints(tmp_path)
    assert not (tmp_path / "checkpoints" / "1.tsr").exists()
