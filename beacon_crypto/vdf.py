"""
VDF Module — Wesolowski-style Verifiable Delay Function
Uses repeated squaring in Z_N* (RSA group of unknown order).

For FiT-IoT benchmarking this is a pure-Python implementation.
For production, swap Eval() to call a compiled binary (e.g. chiavdf).

Key property: Eval takes T sequential steps — cannot be parallelised.
              Verify is O(log T) — fast for any observer.
"""

import hashlib
import time
import logging
from dataclasses import dataclass
from typing import Optional, Tuple

from beacon_config.settings import VDF_DELAY_T, VDF_BITS, VDF_ENABLED

logger = logging.getLogger(__name__)


@dataclass
class VDFProof:
    """Output of VDF evaluation."""
    x:        int       # input
    y:        int       # output after T squarings
    pi:       int       # Wesolowski proof
    T:        int       # delay parameter
    N:        int       # modulus
    eval_ms:  float     # wall clock time for Eval (for benchmarking)


class WesolowskiVDF:
    """
    Simplified Wesolowski VDF over Z_N*.
    N = p*q where p, q are safe primes — unknown order ensures soundness.

    !! For experiments: we use a fixed test modulus N.
    !! For production: generate a fresh RSA modulus via trusted setup
    !!                 or use an existing one (RSA-2048 challenge number).

    Security parameter: VDF_BITS (modulus size)
    Delay parameter:    T (number of squarings — tune to target latency)
    """

    # RSA-2048 challenge modulus (public, no known factorisation)
    # Using this avoids needing a trusted setup for experiments
    # Source: https://en.wikipedia.org/wiki/RSA_numbers#RSA-2048
    RSA2048_N = int(
        "25195908475657893494027183240048398571429282126204"
        "03202777713783604366202070759555626401852588078440"
        "69182906412495150821892985591491761845028084891200"
        "72844992687392807287776735971418347270261896375014"
        "97182469116507761337985909570009733045974880842840"
        "17974291006424586918171951187461215151726546322822"
        "16869987549182422433637259085141865462043576798423"
        "38718477444792073993423658482382428119816381501067"
        "48104516603773060562016196762561338441436038339044"
        "14952634432190114657544454178424020924616515723350"
        "77870774981712577246796292638635637328991215483143"
        "816736268559636"
    )

    def __init__(self, N: Optional[int] = None, T: int = VDF_DELAY_T):
        self.N = N or self.RSA2048_N
        self.T = T

    def eval(self, x_bytes: bytes) -> VDFProof:
        """
        VDF.Eval(pp, x) → (y, π)
        x_bytes: input seed (typically H(entropy_contributions))
        Returns VDFProof with output y and Wesolowski proof π.
        """
        x = int.from_bytes(x_bytes, "big") % self.N
        if x == 0:
            x = 1

        logger.info(f"[VDF] starting Eval: T={self.T}, N_bits={self.N.bit_length()}")
        t0 = time.perf_counter()

        # T sequential squarings: y = x^(2^T) mod N
        y = x
        for _ in range(self.T):
            y = (y * y) % self.N

        # Wesolowski proof: π = x^(floor(2^T / l)) mod N
        # where l is a prime derived via Fiat-Shamir
        l = self._fiat_shamir_prime(x, y)
        pi = self._compute_proof(x, l)

        eval_ms = (time.perf_counter() - t0) * 1000
        logger.info(f"[VDF] Eval complete in {eval_ms:.1f}ms")

        return VDFProof(x=x, y=y, pi=pi, T=self.T, N=self.N, eval_ms=eval_ms)

    def verify(self, proof: VDFProof) -> bool:
        """
        VDF.Verify(pp, x, y, π) → bool
        O(log T) verification via Wesolowski equation:
            π^l * x^r == y  (mod N)
        where l = Fiat-Shamir prime, r = 2^T mod l
        """
        l = self._fiat_shamir_prime(proof.x, proof.y)
        r = pow(2, proof.T, l)
        lhs = (pow(proof.pi, l, self.N) * pow(proof.x, r, self.N)) % self.N
        return lhs == proof.y

    def output_bytes(self, proof: VDFProof) -> bytes:
        """Convert VDF output integer to 32 bytes for beacon derivation."""
        return proof.y.to_bytes((proof.y.bit_length() + 7) // 8, "big")[:32]

    # ── Internal ──────────────────────────────────────────────────────────────

    def _fiat_shamir_prime(self, x: int, y: int) -> int:
        """
        Derive challenge prime l via Fiat-Shamir heuristic.
        l = next_prime(H(x, y, T, N)) — deterministic from public values.
        Using a 128-bit prime suffices for Wesolowski soundness.
        """
        h = hashlib.sha3_256()
        h.update(x.to_bytes((x.bit_length() + 7) // 8, "big"))
        h.update(y.to_bytes((y.bit_length() + 7) // 8, "big"))
        h.update(self.T.to_bytes(8, "big"))
        digest = int.from_bytes(h.digest()[:16], "big") | 1   # ensure odd
        return self._next_prime(digest)

    def _compute_proof(self, x: int, l: int) -> int:
        """
        π = x^(floor(2^T / l)) mod N
        Computed iteratively without materialising 2^T.
        Long division algorithm from Wesolowski (2018).
        """
        r = 1       # 2^i mod l
        pi = 1      # running proof accumulator
        for _ in range(self.T):
            r2 = (r * 2) % l
            if r2 < r:              # overflow: quotient bit = 1
                pi = (pi * pi * x) % self.N
            else:
                pi = (pi * pi) % self.N
            r = r2
        return pi

    @staticmethod
    def _next_prime(n: int) -> int:
        """Find next prime >= n (simple trial division for 128-bit range)."""
        if n < 2:
            return 2
        candidate = n | 1   # ensure odd
        while not WesolowskiVDF._is_prime(candidate):
            candidate += 2
        return candidate

    @staticmethod
    def _is_prime(n: int, k: int = 20) -> bool:
        """Miller-Rabin primality test, k rounds."""
        if n < 2:
            return False
        if n == 2 or n == 3:
            return True
        if n % 2 == 0:
            return False

        r, d = 0, n - 1
        while d % 2 == 0:
            r += 1
            d //= 2

        import random
        rng = random.SystemRandom()
        for _ in range(k):
            a = rng.randrange(2, n - 1)
            x = pow(a, d, n)
            if x == 1 or x == n - 1:
                continue
            for _ in range(r - 1):
                x = pow(x, 2, n)
                if x == n - 1:
                    break
            else:
                return False
        return True


def maybe_eval_vdf(seed: bytes) -> Tuple[bytes, Optional[VDFProof]]:
    """
    Convenience wrapper: runs VDF if enabled in settings, passes through otherwise.
    Returns (output_bytes, proof_or_None).
    """
    if not VDF_ENABLED:
        return seed, None
    vdf   = WesolowskiVDF()
    proof = vdf.eval(seed)
    out   = vdf.output_bytes(proof)
    return out, proof
