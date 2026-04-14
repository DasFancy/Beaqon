"""
Cryptographic Primitives
- Hash-based commitments (hiding + binding)
- Shamir (t,n) secret sharing over a prime field
- Beacon output derivation
"""

import hashlib
import hmac
import os
import secrets
from typing import List, Tuple, Dict, Optional

from beacon_config.settings import HASH_ALGORITHM, SHAMIR_PRIME


# ── Commitment Scheme ─────────────────────────────────────────────────────────

class Commitment:
    """
    Pedersen-style hash commitment using SHA3-256.
    Com(value, nonce) = H(nonce || value)
    Hiding: nonce is 256-bit random
    Binding: collision resistance of SHA3-256
    """

    @staticmethod
    def commit(value: bytes) -> Tuple[bytes, bytes]:
        """
        Returns (commitment, nonce).
        commitment = H(nonce || value)
        """
        nonce = os.urandom(32)
        h = hashlib.new(HASH_ALGORITHM)
        h.update(nonce)
        h.update(value)
        return h.digest(), nonce

    @staticmethod
    def verify(commitment: bytes, value: bytes, nonce: bytes) -> bool:
        """Verify a revealed (value, nonce) pair against a commitment."""
        h = hashlib.new(HASH_ALGORITHM)
        h.update(nonce)
        h.update(value)
        expected = h.digest()
        # constant-time compare to prevent timing attacks
        return hmac.compare_digest(commitment, expected)

    @staticmethod
    def hash_entropy(epoch: int, contributions: List[bytes]) -> bytes:
        """
        Aggregate multiple entropy contributions into a single beacon seed.
        H(epoch || len || c1 || c2 || ... || cn)
        Domain-separated to prevent cross-epoch attacks.
        """
        h = hashlib.new(HASH_ALGORITHM)
        h.update(b"QRNG_BEACON_v1")
        h.update(epoch.to_bytes(8, "big"))
        h.update(len(contributions).to_bytes(4, "big"))
        for c in sorted(contributions):   # sort for determinism regardless of arrival order
            h.update(len(c).to_bytes(4, "big"))
            h.update(c)
        return h.digest()


# ── Shamir Secret Sharing ─────────────────────────────────────────────────────

class ShamirSharing:
    """
    (t+1)-of-n threshold secret sharing over Z_p.
    Used so nodes can reconstruct a withheld entropy contribution.

    Prime p = SHAMIR_PRIME (256-bit, from settings)
    """

    P = SHAMIR_PRIME

    @classmethod
    def share(cls, secret: int, n: int, t: int) -> List[Tuple[int, int]]:
        """
        Split secret into n shares, any t+1 can reconstruct.
        Returns list of (x, y) pairs where x = node_index+1.
        secret must be in [0, P).
        """
        assert 0 <= secret < cls.P, "Secret out of field range"
        assert t < n, "Threshold must be less than n"

        # random polynomial of degree t: p(x) = secret + a1*x + ... + at*x^t
        coeffs = [secret] + [
            secrets.randbelow(cls.P) for _ in range(t)
        ]

        shares = []
        for x in range(1, n + 1):
            y = cls._eval_poly(coeffs, x)
            shares.append((x, y))
        return shares

    @classmethod
    def reconstruct(cls, shares: List[Tuple[int, int]]) -> int:
        """
        Lagrange interpolation to reconstruct secret = p(0).
        Requires at least t+1 valid shares.
        """
        secret = 0
        for i, (xi, yi) in enumerate(shares):
            numerator   = 1
            denominator = 1
            for j, (xj, _) in enumerate(shares):
                if i != j:
                    numerator   = (numerator   * (-xj)) % cls.P
                    denominator = (denominator * (xi - xj)) % cls.P
            lagrange = (numerator * pow(denominator, cls.P - 2, cls.P)) % cls.P
            secret   = (secret + yi * lagrange) % cls.P
        return secret

    @classmethod
    def verify_share(cls, share: Tuple[int, int],
                     commitments: List[int], g: int = 2) -> bool:
        """
        Feldman VSS verification: check g^y_i == product(C_k^(i^k)) mod P.
        commitments = [g^a0, g^a1, ..., g^at] mod P
        Note: shares and commitments MUST be generated from the same polynomial
              via make_feldman_commitments_and_shares().
        """
        x, y = share
        # g has order (P-1) in Z_P* for safe prime P,
        # so take y mod (P-1) when computing g^y
        lhs = pow(g, y % (cls.P - 1), cls.P)
        rhs = 1
        for k, ck in enumerate(commitments):
            exp = pow(x, k, cls.P - 1) if k > 0 else 1
            rhs = (rhs * pow(ck, exp, cls.P)) % cls.P
        return lhs == rhs

    @classmethod
    def make_feldman_commitments(cls, secret: int, t: int,
                                  g: int = 2) -> Tuple[List[int], List[int]]:
        """
        Generate Feldman VSS commitments alongside the polynomial coefficients.
        Returns (coefficients, commitments) where commitments[k] = g^a_k mod P.
        Use make_feldman_shares() to get the corresponding shares.
        """
        coeffs = [secret] + [secrets.randbelow(cls.P) for _ in range(t)]
        coms   = [pow(g, a % (cls.P - 1), cls.P) for a in coeffs]
        return coeffs, coms

    @classmethod
    def make_feldman_shares(cls, coeffs: List[int], n: int) -> List[Tuple[int, int]]:
        """Generate n shares from a polynomial defined by coeffs (from make_feldman_commitments)."""
        return [(x, cls._eval_poly(coeffs, x)) for x in range(1, n + 1)]

    # ── Internal ──────────────────────────────────────────────────────────────

    @classmethod
    def _eval_poly(cls, coeffs: List[int], x: int) -> int:
        """Horner's method for polynomial evaluation mod P."""
        result = 0
        for coeff in reversed(coeffs):
            result = (result * x + coeff) % cls.P
        return result


# ── Beacon Output Derivation ──────────────────────────────────────────────────

def derive_beacon_output(epoch: int,
                          entropy_seed: bytes,
                          vdf_output: Optional[bytes] = None) -> bytes:
    """
    Final beacon output derivation.

    With VDF:    H("BEACON" || epoch || vdf_output)
    Without VDF: H("BEACON" || epoch || entropy_seed)

    Always 256 bits. The "BEACON" domain separator prevents
    the output being used as a pre-image for commitments.
    """
    h = hashlib.new(HASH_ALGORITHM)
    h.update(b"BEACON_OUTPUT_v1")
    h.update(epoch.to_bytes(8, "big"))
    if vdf_output is not None:
        h.update(b"VDF")
        h.update(vdf_output)
    else:
        h.update(b"DIRECT")
        h.update(entropy_seed)
    return h.digest()
