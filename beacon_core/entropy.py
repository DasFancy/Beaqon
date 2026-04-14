"""
QRNG Entropy Source — IDQ Hardware Interface
Wraps the IDQ API endpoint with retry, fallback, and quality metrics.
"""

import os
import math
import time
import logging
import requests
from collections import Counter
from dataclasses import dataclass

from beacon_config.settings import (
    QRNG_URL, QRNG_BITS, QRNG_TIMEOUT_SEC,
    QRNG_FALLBACK, ENTROPY_MODE
)

logger = logging.getLogger(__name__)


@dataclass
class EntropySample:
    """A single raw entropy sample with provenance metadata."""
    raw_bytes:  bytes
    source:     str     # "qrng" | "prng" | "hybrid"
    timestamp:  float   # unix time of acquisition
    node_id:    int
    fetch_ms:   float   # latency of the API call
    bit_length: int

    @property
    def hex(self) -> str:
        return self.raw_bytes.hex()

    @property
    def as_int(self) -> int:
        return int.from_bytes(self.raw_bytes, "big")


class QRNGSource:
    """
    ******************* Disclaimer ************************************
    THE URL LINK HAS BEEN REMOVED FOR SAFETY REASONS. THE ENTRYPOINT WAS
    SPECIFICALLY DESIGNED TO ACCESS A QRNG FROM OUR LABS AND IS NOT FOR 
    PUBLIC USAE. USERS ARE ADVISED TO CUSTOMIZE THE CODE TO THEIR OWN USAGE

    *******************************************************************
    
    Pulls entropy from the IDQ QRNG hardware via HTTP API.
    URL is read once from settings.QRNG_URL — set it there before running.
    """

    def __init__(self, node_id: int, mode: str = ENTROPY_MODE):
        self.node_id   = node_id
        self.mode      = mode
        self.session   = requests.Session()
        self._failures = 0
        self._total    = 0
        self.url       = self._resolve_url(QRNG_URL)
    def _resolve_url(self, meta_url: str) -> str:
        """
        Calls /ngrok-url on the meta server to get the real IDQ endpoint.
        Mirrors your existing fetch_latest_url() logic.
        """
        base = meta_url.rstrip("/")
        try:
            r = requests.get(f"{base}/ngrok-url", timeout=5)
            if r.status_code == 200 and r.text.strip().startswith("http"):
                resolved = r.text.strip().rstrip("/")
                logger.info(f"[QRNG] resolved real URL: {resolved}")
                return resolved
        except Exception as e:
            logger.warning(f"[QRNG] could not resolve meta URL: {e}")
        return base

    # ── Public API ────────────────────────────────────────────────────

    def get_entropy(self, bits: int = QRNG_BITS) -> EntropySample:
        """
        Primary entry point. Returns an EntropySample regardless of source.
        Raises RuntimeError only if fallback is disabled and QRNG fails.
        """
        n_bytes = bits // 8
        self._total += 1

        if self.mode == "prng":
            return self._from_prng(n_bytes)
        elif self.mode == "hybrid":
            return self._from_hybrid(n_bytes)
        else:
            return self._from_qrng(n_bytes)

    @property
    def failure_rate(self) -> float:
        return self._failures / self._total if self._total else 0.0

    # ── Internal Fetchers ─────────────────────────────────────────────

    def _from_qrng(self, n_bytes: int) -> EntropySample:
        t0 = time.perf_counter()
        try:
            resp = self.session.post(
                f"{self.url}/get_bits/",
                json={"n_bits": n_bytes * 8},
                timeout=QRNG_TIMEOUT_SEC
            )
            resp.raise_for_status()
            raw      = self._parse_response(resp, n_bytes)
            fetch_ms = (time.perf_counter() - t0) * 1000

            logger.debug(f"[QRNG] fetched {n_bytes}B in {fetch_ms:.1f}ms")
            return EntropySample(
                raw_bytes=raw, source="qrng",
                timestamp=time.time(), node_id=self.node_id,
                fetch_ms=fetch_ms, bit_length=n_bytes * 8
            )

        except (requests.RequestException, ValueError) as e:
            self._failures += 1
            logger.warning(f"[QRNG] fetch failed ({e}), failures={self._failures}")
            if QRNG_FALLBACK:
                logger.warning("[QRNG] falling back to os.urandom — flag this in paper!")
                return self._from_prng(n_bytes)
            raise RuntimeError(f"QRNG unavailable and fallback disabled: {e}") from e

    def _from_prng(self, n_bytes: int) -> EntropySample:
        """os.urandom baseline — used for comparison experiments."""
        t0 = time.perf_counter()
        raw = os.urandom(n_bytes)
        return EntropySample(
            raw_bytes=raw, source="prng",
            timestamp=time.time(), node_id=self.node_id,
            fetch_ms=(time.perf_counter() - t0) * 1000,
            bit_length=n_bytes * 8
        )

    def _from_hybrid(self, n_bytes: int) -> EntropySample:
        """XOR of QRNG and os.urandom — belt-and-suspenders mode."""
        qrng_sample = self._from_qrng(n_bytes)
        mixed = bytes(a ^ b for a, b in zip(qrng_sample.raw_bytes, os.urandom(n_bytes)))
        return EntropySample(
            raw_bytes=mixed, source="hybrid",
            timestamp=time.time(), node_id=self.node_id,
            fetch_ms=qrng_sample.fetch_ms, bit_length=n_bytes * 8
        )

    def _parse_response(self, resp: requests.Response, n_bytes: int) -> bytes:
        """
        Parse the IDQ API response.
        Endpoint returns: {"bits": "010110..."} — a bitstring of length n_bits.
        """
        data    = resp.json()
        bit_str = data.get("bits")
        if bit_str is None:
            raise ValueError(f"Unexpected IDQ response keys: {list(data.keys())}")

        bit_str = bit_str.ljust(n_bytes * 8, "0")[:n_bytes * 8]
        raw     = int(bit_str, 2).to_bytes(n_bytes, "big")

        if len(raw) < n_bytes:
            raise ValueError(f"IDQ returned {len(raw)}B, expected {n_bytes}B")
        return raw

    # ── Entropy Quality Helpers (for paper Section 5) ─────────────────

    def estimate_min_entropy(self, n_samples: int = 1000) -> float:
        """
        Empirical min-entropy estimate via most-frequent byte.
        H_min = -log2(p_max)  — ideal is 8.0 bits/byte.
        For formal analysis, pipe raw output to the NIST STS suite.
        """
        counts = Counter(
            self.get_entropy(bits=8).raw_bytes[0]
            for _ in range(n_samples)
        )
        return -math.log2(max(counts.values()) / n_samples)