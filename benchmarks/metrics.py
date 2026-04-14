"""
Benchmarking — Metrics Collection
Records per-epoch timing, bandwidth, entropy quality.
Produces CSV files for paper plots.
"""

import csv
import json
import time
import logging
import os
from dataclasses import dataclass, asdict
from typing import List, Optional

from beacon_core.epoch import EpochResult
from beacon_config.settings import METRICS_FILE, LOG_DIR

logger = logging.getLogger(__name__)


@dataclass
class EpochMetrics:
    """Flat record written to CSV — one row per epoch."""
    epoch_id:            int
    node_id:             int
    n_nodes:             int
    t_threshold:         int
    entropy_mode:        str    # qrng / prng / hybrid

    # Timing (ms)
    total_latency_ms:    float
    commit_phase_ms:     float
    reveal_phase_ms:     float
    vdf_eval_ms:         float  # 0 if VDF disabled

    # Protocol outcomes
    n_contributors:      int
    n_recovered:         int
    n_withheld:          int

    # Entropy source quality
    avg_qrng_fetch_ms:   float  # average QRNG API latency across contributors
    beacon_output_hex:   str    # full 256-bit output (64 hex chars)

    # Bandwidth estimates (bytes)
    commit_bytes_sent:   int
    reveal_bytes_sent:   int
    total_bytes_sent:    int


class MetricsCollector:
    """
    Collects EpochResult objects, derives metrics, writes to CSV.
    One instance per node per benchmark run.
    """

    def __init__(self, node_id: int, n_nodes: int, t: int,
                 entropy_mode: str, run_label: str = ""):
        self.node_id      = node_id
        self.n_nodes      = n_nodes
        self.t            = t
        self.entropy_mode = entropy_mode
        self.run_label    = run_label
        self._records: List[EpochMetrics] = []

        os.makedirs(LOG_DIR, exist_ok=True)
        label = f"n{n_nodes}_{entropy_mode}"
        if run_label:
            label += f"_{run_label}"
        self.csv_path = os.path.join(LOG_DIR, f"metrics_{label}.csv")
        self._init_csv()

    def record(self, result: EpochResult, reveal_meta: List[dict]):
        """
        Convert an EpochResult into an EpochMetrics row and flush to CSV.
        reveal_meta: list of sample_meta dicts from NodeReveal objects.
        """
        vdf_ms = 0.0
        if result.vdf_proof is not None:
            vdf_ms = result.vdf_proof.eval_ms

        fetch_times = [
            m.get("fetch_ms", 0)
            for m in reveal_meta
            if m.get("source") == "qrng"
        ]
        avg_fetch = sum(fetch_times) / len(fetch_times) if fetch_times else 0.0

        # Rough bandwidth estimate
        # Commit: commitment(32) + nonce_hash(32) + 1 share(64) + feldman(t*32)
        # Reveal: entropy(32) + nonce(32) + meta(~50)
        commit_bytes = (32 + 32 + 64 + self.t * 32) * self.n_nodes
        reveal_bytes = (32 + 32 + 50) * self.n_nodes

        m = EpochMetrics(
            epoch_id=result.epoch_id,
            node_id=self.node_id,
            n_nodes=self.n_nodes,
            t_threshold=self.t,
            entropy_mode=self.entropy_mode,
            total_latency_ms=result.total_latency_ms,
            commit_phase_ms=result.commit_phase_ms,
            reveal_phase_ms=result.reveal_phase_ms,
            vdf_eval_ms=vdf_ms,
            n_contributors=len(result.contributors),
            n_recovered=len(result.recovered),
            n_withheld=len(result.recovered),   # same thing
            avg_qrng_fetch_ms=avg_fetch,
            beacon_output_hex=result.beacon_output.hex(),
            commit_bytes_sent=commit_bytes,
            reveal_bytes_sent=reveal_bytes,
            total_bytes_sent=commit_bytes + reveal_bytes,
        )
        self._records.append(m)
        self._append_csv(m)
        logger.debug(f"[Metrics] epoch {result.epoch_id} recorded → {self.csv_path}")

    def summary(self) -> dict:
        """Print and return aggregate stats over all recorded epochs."""
        if not self._records:
            return {}

        def avg(field):
            return sum(getattr(r, field) for r in self._records) / len(self._records)

        s = {
            "n_epochs":             len(self._records),
            "avg_total_latency_ms": avg("total_latency_ms"),
            "avg_commit_ms":        avg("commit_phase_ms"),
            "avg_reveal_ms":        avg("reveal_phase_ms"),
            "avg_vdf_ms":           avg("vdf_eval_ms"),
            "avg_qrng_fetch_ms":    avg("avg_qrng_fetch_ms"),
            "avg_bandwidth_bytes":  avg("total_bytes_sent"),
            "throughput_per_min":   60_000 / avg("total_latency_ms"),
            "recovery_rate":        avg("n_recovered") / self.n_nodes,
        }

        logger.info(f"\n{'─'*50}")
        logger.info(f"  BENCHMARK SUMMARY  n={self.n_nodes}  mode={self.entropy_mode}")
        logger.info(f"{'─'*50}")
        for k, v in s.items():
            logger.info(f"  {k:<28} {v:.2f}")
        logger.info(f"{'─'*50}\n")
        return s

    # ── CSV Helpers ───────────────────────────────────────────────────────────

    def _init_csv(self):
        with open(self.csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(EpochMetrics.__dataclass_fields__))
            writer.writeheader()

    def _append_csv(self, m: EpochMetrics):
        with open(self.csv_path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(EpochMetrics.__dataclass_fields__))
            writer.writerow(asdict(m))