"""Arvore Merkle da RFC 9162 (Certificate Transparency 2.0), secao 2.1, com SHA-256.

Folha: SHA-256(0x00 || dado). No: SHA-256(0x01 || esquerda || direita). Arvore vazia: SHA-256("").
Provas de inclusao (secao 2.1.3) e de consistencia (secao 2.1.4), e os algoritmos de verificacao
das secoes 2.1.3.2 e 2.1.4.2. Validado contra os vetores publicos de transparency-dev/merkle
(ver tests/vetores/README.md).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence

TAMANHO_HASH = 32


class ProvaInvalida(ValueError):
    """A prova nao confere."""


def hash_folha(dado: bytes) -> bytes:
    return hashlib.sha256(b"\x00" + dado).digest()


def hash_no(esquerda: bytes, direita: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + esquerda + direita).digest()


RAIZ_VAZIA = hashlib.sha256(b"").digest()


def _k(n: int) -> int:
    """Maior potencia de 2 estritamente menor que n (n >= 2)."""
    return 1 << ((n - 1).bit_length() - 1)


class Arvore:
    """Arvore em memoria a partir dos hashes das folhas. Guarda os niveis completos para que raiz
    e provas saiam sem recalcular a arvore inteira a cada pedido."""

    def __init__(self, hashes_folhas: Iterable[bytes]):
        nivel = list(hashes_folhas)
        self.tamanho = len(nivel)
        self.niveis = [nivel]
        while len(nivel) > 1:
            nivel = [hash_no(nivel[i], nivel[i + 1]) for i in range(0, len(nivel) - 1, 2)] + (
                [nivel[-1]] if len(nivel) % 2 else []
            )
            self.niveis.append(nivel)

    @classmethod
    def de_dados(cls, dados: Iterable[bytes]) -> Arvore:
        return cls(hash_folha(d) for d in dados)

    def _no(self, nivel: int, indice: int) -> bytes:
        """Hash da subarvore completa de 2**nivel folhas que comeca em indice * 2**nivel."""
        return self.niveis[nivel][indice]

    def _mth(self, inicio: int, fim: int) -> bytes:
        """MTH(D[inicio:fim]). Subarvore completa e alinhada sai direto dos niveis."""
        n = fim - inicio
        if n == 0:
            return RAIZ_VAZIA
        if n & (n - 1) == 0 and inicio % n == 0:
            return self._no(n.bit_length() - 1, inicio // n)
        k = _k(n)
        return hash_no(self._mth(inicio, inicio + k), self._mth(inicio + k, fim))

    def raiz(self, tamanho: int | None = None) -> bytes:
        tamanho = self.tamanho if tamanho is None else tamanho
        if not 0 <= tamanho <= self.tamanho:
            raise ValueError("tamanho fora da arvore")
        return self._mth(0, tamanho)

    def prova_inclusao(self, indice: int, tamanho: int | None = None) -> list[bytes]:
        """PATH(m, D[0:n]) da RFC 9162, secao 2.1.3.1."""
        tamanho = self.tamanho if tamanho is None else tamanho
        if not 0 <= indice < tamanho <= self.tamanho:
            raise ValueError("indice ou tamanho fora da arvore")

        def path(m: int, inicio: int, fim: int) -> list[bytes]:
            n = fim - inicio
            if n == 1:
                return []
            k = _k(n)
            if m < k:
                return path(m, inicio, inicio + k) + [self._mth(inicio + k, fim)]
            return path(m - k, inicio + k, fim) + [self._mth(inicio, inicio + k)]

        return path(indice, 0, tamanho)

    def prova_consistencia(self, tamanho_antigo: int, tamanho: int | None = None) -> list[bytes]:
        """PROOF(m, D[0:n]) da RFC 9162, secao 2.1.4.1."""
        tamanho = self.tamanho if tamanho is None else tamanho
        if not 0 <= tamanho_antigo <= tamanho <= self.tamanho:
            raise ValueError("tamanhos fora da arvore")
        if tamanho_antigo in (0, tamanho):
            return []

        def subproof(m: int, inicio: int, fim: int, b: bool) -> list[bytes]:
            n = fim - inicio
            if m == n:
                return [] if b else [self._mth(inicio, fim)]
            k = _k(n)
            if m <= k:
                return subproof(m, inicio, inicio + k, b) + [self._mth(inicio + k, fim)]
            return subproof(m - k, inicio + k, fim, False) + [self._mth(inicio, inicio + k)]

        return subproof(tamanho_antigo, 0, tamanho, True)


def _conferir_hashes(*hs: bytes | Sequence[bytes]) -> None:
    for h in hs:
        for x in [h] if isinstance(h, bytes | bytearray) else h:
            if not isinstance(x, bytes | bytearray) or len(x) != TAMANHO_HASH:
                raise ProvaInvalida("hash com tamanho diferente de 32 bytes")


def raiz_por_inclusao(indice: int, tamanho: int, hash_da_folha: bytes, prova: Sequence[bytes]):
    """Recalcula a raiz a partir da folha e do caminho (RFC 9162, secao 2.1.3.2)."""
    _conferir_hashes(hash_da_folha, prova)
    if indice >= tamanho or indice < 0:
        raise ProvaInvalida("indice fora da arvore")
    fn, sn, r = indice, tamanho - 1, hash_da_folha
    for p in prova:
        if sn == 0:
            raise ProvaInvalida("prova maior que o esperado")
        if fn & 1 or fn == sn:
            r = hash_no(p, r)
            if not fn & 1:
                while not fn & 1 and fn != 0:
                    fn >>= 1
                    sn >>= 1
        else:
            r = hash_no(r, p)
        fn >>= 1
        sn >>= 1
    if sn != 0:
        raise ProvaInvalida("prova menor que o esperado")
    return r


def verificar_inclusao(
    indice: int, tamanho: int, hash_da_folha: bytes, prova: Sequence[bytes], raiz: bytes
) -> None:
    """Levanta ProvaInvalida se a folha nao estiver na arvore de raiz `raiz`."""
    if raiz_por_inclusao(indice, tamanho, hash_da_folha, prova) != raiz:
        raise ProvaInvalida("raiz calculada difere da raiz informada")


def verificar_consistencia(
    tamanho1: int, tamanho2: int, prova: Sequence[bytes], raiz1: bytes, raiz2: bytes
) -> None:
    """Levanta ProvaInvalida se a arvore 2 nao for extensao append-only da arvore 1
    (RFC 9162, secao 2.1.4.2). Exige 0 < tamanho1 <= tamanho2, como transparency-dev/merkle."""
    _conferir_hashes(prova)
    if tamanho2 < tamanho1:
        raise ProvaInvalida("tamanho novo menor que o antigo")
    if tamanho1 <= 0:
        raise ProvaInvalida("consistencia a partir da arvore vazia nao tem sentido")
    if tamanho1 == tamanho2:
        if prova:
            raise ProvaInvalida("prova deveria ser vazia")
        if raiz1 != raiz2:
            raise ProvaInvalida("mesmo tamanho com raizes diferentes")
        return
    if not prova:
        raise ProvaInvalida("prova vazia")
    caminho = list(prova)
    if tamanho1 & (tamanho1 - 1) == 0:
        caminho = [raiz1, *caminho]
    fn, sn = tamanho1 - 1, tamanho2 - 1
    while fn & 1:
        fn >>= 1
        sn >>= 1
    fr = sr = caminho[0]
    for c in caminho[1:]:
        if sn == 0:
            raise ProvaInvalida("prova maior que o esperado")
        if fn & 1 or fn == sn:
            fr = hash_no(c, fr)
            sr = hash_no(c, sr)
            if not fn & 1:
                while not fn & 1 and fn != 0:
                    fn >>= 1
                    sn >>= 1
        else:
            sr = hash_no(sr, c)
        fn >>= 1
        sn >>= 1
    if sn != 0:
        raise ProvaInvalida("prova menor que o esperado")
    if fr != raiz1 or sr != raiz2:
        raise ProvaInvalida("raizes calculadas diferem das informadas")
