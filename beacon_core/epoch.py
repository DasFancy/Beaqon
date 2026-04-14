"""
Beacon Protocol — Epoch State Machine
Implements commit-reveal-recover with QRNG entropy source.

State machine per epoch:
  IDLE → COMMIT → REVEAL → RECOVER (optional) → FINALIZE

Changes from original:
  - _wait_for_commits: raises EpochSkip (not RuntimeError) on timeout so
    the caller can skip forward gracefully instead of crashing the node
  - _wait_for_commits: uses a two-tier threshold — waits for 2t+1 commits
    but proceeds with t+1 if the full window expires (avoids stalling when
    some nodes are slow)
  - _wait_for_reveals: similarly tolerant — proceeds with whatever reveals
    arrived rather than requiring t+1
  - Added EpochSkip exception so main.py can distinguish "skip forward"
    from a genuine unexpected error
"""

import time
import hashlib, math
import logging
from enum import Enum, auto
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from beacon_crypto.primitives import Commitment, ShamirSharing, derive_beacon_output
from beacon_crypto.vdf import maybe_eval_vdf, VDFProof
from beacon_core.entropy import EntropySample, QRNGSource
from beacon_config.settings import (
    COMMIT_WINDOW_SEC, REVEAL_WINDOW_SEC, RECONSTRUCTION_TIMEOUT,
    THRESHOLD_T, QRNG_BITS
)

logger = logging.getLogger(__name__)


class EpochState(Enum):
    IDLE       = auto()
    COMMITTING = auto()
    REVEALING  = auto()
    RECOVERING = auto()
    FINALIZED  = auto()
    FAILED     = auto()


class EpochSkip(Exception):
    """
    Raised when an epoch cannot proceed due to insufficient peers.
    Signals the orchestrator to skip this epoch ID and advance to the next,
    rather than terminating the node entirely.
    """


@dataclass
class NodeCommit:
    """A commitment received from a peer node during COMMIT phase."""
    node_id:      int
    commitment:   bytes
    shares:       Dict[int, Tuple[int, int]]
    feldman_coms: List[int]
    timestamp:    float


@dataclass
class NodeReveal:
    """A reveal received from a peer node during REVEAL phase."""
    node_id:     int
    entropy:     bytes
    nonce:       bytes
    sample_meta: dict
    timestamp:   float


@dataclass
class EpochResult:
    """Complete record of a finished epoch — logged for benchmarks."""
    epoch_id:      int
    beacon_output: bytes
    contributors:  List[int]
    recovered:     List[int]
    state:         EpochState
    entropy_seed:  bytes
    vdf_proof:     Optional[VDFProof]

    t_commit_start: float
    t_reveal_start: float
    t_finalize:     float

    @property
    def total_latency_ms(self) -> float:
        return (self.t_finalize - self.t_commit_start) * 1000

    @property
    def commit_phase_ms(self) -> float:
        return (self.t_reveal_start - self.t_commit_start) * 1000

    @property
    def reveal_phase_ms(self) -> float:
        return (self.t_finalize - self.t_reveal_start) * 1000


class BeaconEpoch:
    """
    Single epoch of the QRNG Beacon protocol.

    Coordinates commit-reveal among n nodes.
    Handles:
      - QRNG entropy acquisition
      - Commitment broadcast + collection
      - Reveal broadcast + verification
      - Shamir-based recovery for withholding nodes
      - VDF application to combined seed
      - Final beacon output derivation
    """

    def __init__(self,
                 epoch_id: int,
                 node_id: int,
                 all_node_ids: List[int],
                 entropy_source: QRNGSource,
                 network,
                 t: Optional[int] = None):

        self.epoch_id    = epoch_id
        self.node_id     = node_id
        self.all_nodes   = all_node_ids
        self.n           = len(all_node_ids)
        self.t           = t if t is not None else (self.n - 1) // 3
        self.entropy_src = entropy_source
        self.network     = network
        self.state       = EpochState.IDLE

        self._commits: Dict[int, NodeCommit] = {}
        self._reveals: Dict[int, NodeReveal] = {}

        self._my_entropy:    Optional[bytes] = None
        self._my_nonce:      Optional[bytes] = None
        self._my_commitment: Optional[bytes] = None
        self._my_shares:     Optional[List[Tuple[int, int]]] = None
        self._my_feldman:    Optional[List[int]] = None

        self._result: Optional[EpochResult] = None

    # ── Main Protocol Flow ────────────────────────────────────────────────────

    def run(self) -> EpochResult:
        """Execute the full epoch. Raises EpochSkip if not enough peers."""
        # Align to a 10-second wall-clock boundary so all nodes start together
        now = time.time()
        slot = math.ceil(now / 10) * 10
        wait = slot - now
        if wait > 0:
            time.sleep(wait)
            
        t_commit_start = time.time()
        self.state = EpochState.COMMITTING

        # 1. Acquire entropy
        sample = self.entropy_src.get_entropy(bits=QRNG_BITS)
        #self._my_entropy = sample.raw_bytes <-- in correspondence to the datatype issue
        self._my_entropy = hashlib.sha256(sample.raw_bytes).digest()  # normalize to field size

        # 2. Commit
        self._my_commitment, self._my_nonce = Commitment.commit(self._my_entropy)

        # 3. Generate Shamir shares
        secret_int = int.from_bytes(self._my_entropy, "big") % ShamirSharing.P
        coeffs, self._my_feldman = ShamirSharing.make_feldman_commitments(secret_int, self.t)
        self._my_shares = ShamirSharing.share(secret_int, self.n, self.t)
        share_map = {nid: self._my_shares[i] for i, nid in enumerate(self.all_nodes)}

        # 4. Broadcast commit
        logger.info(f"[Epoch {self.epoch_id}] Broadcasting commitment from node {self.node_id}")
        self.network.broadcast_commit(
            epoch_id=self.epoch_id,
            node_id=self.node_id,
            commitment=self._my_commitment,
            share_map=share_map,
            feldman_coms=self._my_feldman
        )
        # Add own commit to local state
        self.on_commit({
            "node_id":      self.node_id,
            "commitment":   self._my_commitment.hex(),
            "shares":       {self.node_id: list(share_map[self.node_id])},
            "feldman_coms": self._my_feldman,
            "timestamp":    time.time(),
        })

        # 5. Wait for commits — raises EpochSkip if not enough arrive
        self._wait_for_commits()
        t_reveal_start = time.time()
        self.state = EpochState.REVEALING

        # 6. Broadcast reveal
        logger.info(f"[Epoch {self.epoch_id}] Broadcasting reveal from node {self.node_id}")
        self.network.broadcast_reveal(
            epoch_id=self.epoch_id,
            node_id=self.node_id,
            entropy=self._my_entropy,
            nonce=self._my_nonce,
            sample_meta={
                "source":    sample.source,
                "fetch_ms":  sample.fetch_ms,
                "timestamp": sample.timestamp,
            }
        )
        # Add own reveal to local state (broadcast doesn't loop back to self)
        self.on_reveal({
            "node_id":     self.node_id,
            "entropy":     self._my_entropy.hex(),
            "nonce":       self._my_nonce.hex(),
            "sample_meta": {"source": sample.source, "fetch_ms": sample.fetch_ms, "timestamp": sample.timestamp},
            "timestamp":   time.time(),
        })

        # 7. Wait for reveals (tolerant — proceeds with whatever arrived)
        self._wait_for_reveals()
        self._recover_withheld()

        # 8. Finalize
        beacon_output, entropy_seed, vdf_proof = self._finalize()
        t_finalize = time.time()
        self.state = EpochState.FINALIZED

        contributors = list(self._reveals.keys())
        recovered    = [nid for nid in self._commits if nid not in self._reveals]

        self._result = EpochResult(
            epoch_id=self.epoch_id,
            beacon_output=beacon_output,
            contributors=contributors,
            recovered=recovered,
            state=self.state,
            entropy_seed=entropy_seed,
            vdf_proof=vdf_proof,
            t_commit_start=t_commit_start,
            t_reveal_start=t_reveal_start,
            t_finalize=t_finalize,
        )

        logger.info(
            f"[Epoch {self.epoch_id}] DONE  "
            f"output={beacon_output.hex()[:32]}...  "
            f"contributors={len(contributors)}/{self.n}  "
            f"latency={self._result.total_latency_ms:.1f}ms"
        )
        return self._result

    # ── Message Handlers ──────────────────────────────────────────────────────

    def on_commit(self, msg: dict):
        nid = msg["node_id"]
        if nid in self._commits:
            return

        share = tuple(msg["shares"].get(self.node_id, (None, None)))
        self._commits[nid] = NodeCommit(
            node_id=nid,
            commitment=bytes.fromhex(msg["commitment"]),
            shares={self.node_id: share},
            feldman_coms=msg["feldman_coms"],
            timestamp=msg["timestamp"],
        )
        logger.debug(f"[Epoch {self.epoch_id}] Got commit from {nid}, total={len(self._commits)}")

    def on_reveal(self, msg: dict):
        nid = msg["node_id"]
        if nid not in self._commits:
            logger.warning(f"[Epoch {self.epoch_id}] Reveal without prior commit from {nid}")
            return
        if nid in self._reveals:
            return

        entropy    = bytes.fromhex(msg["entropy"])
        nonce      = bytes.fromhex(msg["nonce"])
        commitment = self._commits[nid].commitment

        if not Commitment.verify(commitment, entropy, nonce):
            logger.warning(f"[Epoch {self.epoch_id}] Commitment mismatch from node {nid} — withholding detected!")
            return

        self._reveals[nid] = NodeReveal(
            node_id=nid,
            entropy=entropy,
            nonce=nonce,
            sample_meta=msg.get("sample_meta", {}),
            timestamp=msg["timestamp"],
        )
        logger.debug(f"[Epoch {self.epoch_id}] Got reveal from {nid}, total={len(self._reveals)}")

    # ── Internal Helpers ──────────────────────────────────────────────────────

    def _wait_for_commits(self):
        """
        Wait for commits with a two-tier strategy:

        Tier 1 — ideal: wait for 2t+1 commits (strong honest majority).
                 If we get them before the window expires, great.

        Tier 2 — acceptable: if the window expires with only t+1 commits,
                 proceed anyway. The protocol is still correct with t+1
                 honest contributors; we just lose some bias-resistance.

        Tier 3 — skip: if even t+1 commits don't arrive, raise EpochSkip.
                 This happens when we joined late (missed the commit window)
                 or the network has too many failures. The orchestrator will
                 skip this epoch and try the next one in sync with peers.
        """
        ideal    = 2 * self.t + 1
        needed   = self.t + 1
        deadline = time.time() + COMMIT_WINDOW_SEC

        # Always wait the full window for deterministic contributor sets
        while time.time() < deadline:
            time.sleep(0.05)

        n_commits = len(self._commits)

        if n_commits >= needed:
            logger.info(
                f"[Epoch {self.epoch_id}] Collected {n_commits} commits "
                f"(ideal={ideal}, needed={needed})"
            )
            return

        self.state = EpochState.FAILED
        raise EpochSkip(
            f"[Epoch {self.epoch_id}] Insufficient commits: "
            f"{n_commits}/{needed} — likely joined mid-epoch, skipping"
    )

    def _wait_for_reveals(self):

        """
        Wait the full reveal window. Always proceeds — recovery handles
        any nodes that didn't reveal. Never raises EpochSkip.
        """
        deadline = time.time() + REVEAL_WINDOW_SEC
        while time.time() < deadline:
            time.sleep(0.05)
        logger.info(f"[Epoch {self.epoch_id}] Collected {len(self._reveals)} reveals")

    def _recover_withheld(self):
        """
        For any committed node that didn't reveal, reconstruct its entropy
        from Shamir shares held by other nodes.
        """
        withheld = set(self._commits.keys()) - set(self._reveals.keys())
        if not withheld:
            return

        self.state = EpochState.RECOVERING
        logger.info(f"[Epoch {self.epoch_id}] Recovering {len(withheld)} withheld contributions")

        for target_nid in withheld:
            shares = self.network.collect_shares(
                epoch_id=self.epoch_id,
                target_node_id=target_nid,
                timeout=RECONSTRUCTION_TIMEOUT
            )
            if len(shares) >= self.t + 1:
                secret_int = ShamirSharing.reconstruct(shares[:self.t + 1])
                recovered_bytes = (secret_int % ShamirSharing.P).to_bytes(32, "big")
                self._reveals[target_nid] = NodeReveal(
                    node_id=target_nid,
                    entropy=recovered_bytes,
                    nonce=b"\x00" * 32,
                    sample_meta={"source": "recovered"},
                    timestamp=time.time(),
                )
                logger.info(f"[Epoch {self.epoch_id}] Recovered entropy for node {target_nid}")
            else:
                logger.warning(
                    f"[Epoch {self.epoch_id}] Could not recover node {target_nid}: "
                    f"only {len(shares)} shares available"
                )

    def _finalize(self) -> Tuple[bytes, bytes, Optional[VDFProof]]:
        """Aggregate reveals, apply VDF, derive final beacon output."""
        contributions = [r.entropy for r in self._reveals.values()]
        entropy_seed  = Commitment.hash_entropy(self.epoch_id, contributions)

        vdf_input, vdf_proof = maybe_eval_vdf(entropy_seed)
        beacon_output = derive_beacon_output(self.epoch_id, entropy_seed, vdf_input)

        return beacon_output, entropy_seed, vdf_proof