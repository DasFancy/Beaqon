"""
QRNG Beacon — Main Entry Point

Usage:
    # 1. Test IDQ connection first (always do this first)
    python main.py --test-entropy

    # 2. Single-machine smoke test with 4 local processes
    python main.py --local-test

    # 3. Normal benchmark run (one terminal per node)
    NODE_ID=0 python main.py --bench --epochs 20 --mode qrng
    NODE_ID=1 python main.py --bench --epochs 20 --mode qrng
    ...

    # 4. Baseline comparison
    NODE_ID=0 python main.py --bench --epochs 20 --mode prng
"""

import os
import sys
import time
import logging
import argparse
import multiprocessing
from typing import Optional

from beacon_config.settings import (
    NODES, EPOCH_DURATION_SEC, BENCH_EPOCHS, ENTROPY_MODE, THRESHOLD_T
)
from beacon_core.entropy import QRNGSource
from beacon_core.epoch import BeaconEpoch, EpochSkip
from network.transport import BeaconNetwork
from benchmarks.metrics import MetricsCollector


def setup_logging(node_id: int) -> logging.Logger:
    os.makedirs("logs", exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(f"logs/node_{node_id}.log"),
        ]
    )
    # ── Suppress verbose loggers to reduce log file size ──────────────
    logging.getLogger("network.transport").setLevel(logging.ERROR)
    logging.getLogger("network").setLevel(logging.ERROR)
    logging.getLogger("urllib3").setLevel(logging.ERROR)
    logging.getLogger("requests").setLevel(logging.ERROR)
    # Keep epoch OK lines and metrics summary
    logging.getLogger("beacon").setLevel(logging.INFO)
    logging.getLogger("benchmarks").setLevel(logging.INFO)
    # ──────────────────────────────────────────────────────────────────
    return logging.getLogger("main")


# ── Beacon Orchestrator ───────────────────────────────────────────────────────

class QRNGBeacon:
    """Top-level orchestrator for one node. Runs epochs sequentially."""

    def __init__(self, node_id: int, entropy_mode: str = ENTROPY_MODE,
                 nodes: list = None):
        self.node_id      = node_id
        _nodes            = nodes if nodes is not None else NODES
        self.all_node_ids = [n["id"] for n in _nodes]
        self.n            = len(self.all_node_ids)
        self.t            = THRESHOLD_T if THRESHOLD_T is not None else (self.n - 1) // 3
        self.entropy_mode = entropy_mode

        self.entropy_src  = QRNGSource(node_id=node_id, mode=entropy_mode)
        self.network      = BeaconNetwork(node_id=node_id, nodes=_nodes)
        self.metrics      = MetricsCollector(
            node_id=node_id, n_nodes=self.n, t=self.t,
            entropy_mode=entropy_mode
        )
        self._epoch_id    = 0
        self.logger       = logging.getLogger(f"beacon.node{node_id}")

    def start(self, n_epochs: Optional[int] = None):
        os.makedirs("logs", exist_ok=True)
        self.network.start()

        # Two-phase peer wait — tolerates sequential SSH launches
        self._wait_for_peers()

        self.logger.info(
            f"QRNG Beacon starting — node={self.node_id}  "
            f"n={self.n}  t={self.t}  mode={self.entropy_mode}"
        )

        try:
            while True:
                if n_epochs is not None and self._epoch_id >= n_epochs:
                    break

                result, epoch_handler = self._run_epoch()

                if result is not None:
                    reveal_meta = [
                        r.sample_meta
                        for r in epoch_handler._reveals.values()
                    ]
                    self.metrics.record(result, reveal_meta)
                    elapsed = result.total_latency_ms / 1000
                    sleep_s = max(0.0, EPOCH_DURATION_SEC - elapsed)
                    if sleep_s > 0:
                        time.sleep(sleep_s)
                else:
                    # Epoch failed (e.g. we joined mid-epoch and missed the
                    # commit window). Sleep so peers finish their epoch, then
                    # advance — next epoch we will be in sync.
                    self.logger.warning(
                        f"Epoch {self._epoch_id - 1} skipped — "
                        "sleeping 5s to resync with peers"
                    )
                    time.sleep(5.0)

        except KeyboardInterrupt:
            self.logger.info("Stopped by user")
        finally:
            self.network.stop()
            self.metrics.summary()

    def _run_epoch(self):
        """Returns (EpochResult | None, BeaconEpoch)."""
        epoch = BeaconEpoch(
            epoch_id=self._epoch_id,
            node_id=self.node_id,
            all_node_ids=self.all_node_ids,
            entropy_source=self.entropy_src,
            network=self.network,
            t=self.t,
        )
        self.network.register_epoch(self._epoch_id, epoch)
        try:
            result = epoch.run()
            self.logger.info(
                f"Epoch {self._epoch_id} OK  "
                f"output={result.beacon_output.hex()[:16]}...  "
                f"latency={result.total_latency_ms:.0f}ms  "
                f"contributors={len(result.contributors)}/{self.n}"
            )
            return result, epoch
        except EpochSkip as e:
            # Expected on late join — log at WARNING not ERROR
            self.logger.warning(f"Epoch {self._epoch_id} SKIPPED: {e}")
            return None, epoch
        except Exception as e:
            self.logger.error(f"Epoch {self._epoch_id} FAILED: {e}", exc_info=True)
            return None, epoch
        finally:
            self.network.unregister_epoch(self._epoch_id)
            self._epoch_id += 1

    def _wait_for_peers(self):
        """
        Two-phase peer wait designed for sequential SSH launches on FiT-IoT.

        Phase 1 — wait up to 90s for ALL peers to be reachable.
                  This handles the normal case where all nodes start within
                  a minute of each other via sequential SSH.

        Phase 2 — if full quorum not reached, accept t+1 peers (protocol
                  minimum) and proceed. Missing nodes are handled by the
                  recovery mechanism. If not even t+1, wait 30s more.

        Result: all nodes proceed together at roughly the same wall time,
        regardless of SSH launch order, so epoch 0 sees maximum contributors.
        """
        import requests as req

        FULL_TIMEOUT   = 90.0
        QUORUM_TIMEOUT = 30.0

        peers  = [n for n in NODES if n["id"] != self.node_id]
        needed = self.t + 1  # minimum peers (not counting self)

        self.logger.info(
            f"[PeerWait] Waiting for {len(peers)} peers "
            f"(up to {FULL_TIMEOUT}s, quorum={needed})..."
        )

        # Phase 1: wait for all peers
        deadline = time.time() + FULL_TIMEOUT
        while time.time() < deadline:
            up = self._count_reachable(peers, req)
            if up == len(peers):
                self.logger.info(f"[PeerWait] All {len(peers)} peers ready")
                return
            time.sleep(1.0)

        # Phase 1 timed out — check if quorum is satisfied
        up = self._count_reachable(peers, req)
        if up >= needed:
            self.logger.warning(
                f"[PeerWait] Full timeout — {up}/{len(peers)} peers reachable, "
                f"quorum satisfied, starting"
            )
            return

        # Phase 2: wait more for at least t+1
        self.logger.warning(
            f"[PeerWait] Only {up}/{len(peers)} peers after {FULL_TIMEOUT}s "
            f"— waiting {QUORUM_TIMEOUT}s more..."
        )
        deadline2 = time.time() + QUORUM_TIMEOUT
        while time.time() < deadline2:
            up = self._count_reachable(peers, req)
            if up >= needed:
                self.logger.info(f"[PeerWait] Quorum reached: {up}/{len(peers)} peers")
                return
            time.sleep(1.0)

        up = self._count_reachable(peers, req)
        self.logger.warning(
            f"[PeerWait] Starting with {up + 1}/{self.n} nodes. "
            f"Recovery will handle missing contributions."
        )

    def _count_reachable(self, peers, req) -> int:
        return sum(1 for p in peers
                   if self._peer_reachable(p["host"], p["port"], req))

    def _peer_reachable(self, host, port, req) -> bool:
        try:
            req.get(f"http://{host}:{port}/beacon", timeout=1.0)
            return True
        except Exception:
            return False


# ── Diagnostics ───────────────────────────────────────────────────────────────

def test_entropy_source(node_id: int, mode: str) -> bool:
    src = QRNGSource(node_id=node_id, mode=mode)
    print(f"\n{'─'*58}")
    print(f"  IDQ QRNG Diagnostics   mode={mode}")
    print(f"  URL: {src.url}")
    print(f"{'─'*58}")

    latencies, ok = [], 0
    for i in range(10):
        try:
            s = src.get_entropy()
            latencies.append(s.fetch_ms)
            ok += 1
            print(f"  [{i+1:2d}] {s.hex[:32]}...  {s.fetch_ms:6.1f}ms  {s.source}")
        except Exception as e:
            print(f"  [{i+1:2d}] FAILED: {e}")

    print(f"\n  Samples OK:        {ok}/10")
    if latencies:
        print(f"  Avg fetch latency: {sum(latencies)/len(latencies):.1f}ms")
        print(f"  Min / Max:         {min(latencies):.1f}ms / {max(latencies):.1f}ms")
        print(f"  Failure rate:      {src.failure_rate:.1%}")
    print(f"{'─'*58}\n")
    return ok == 10


def run_local_test():
    LOCAL_NODES = [
        {"id": 0, "host": "127.0.0.1", "port": 9000},
        {"id": 1, "host": "127.0.0.1", "port": 9001},
        {"id": 2, "host": "127.0.0.1", "port": 9002},
        {"id": 3, "host": "127.0.0.1", "port": 9003},
    ]

    print("\n── Local 4-node test (PRNG mode, VDF disabled) ──────────")
    print("   Ports: 9000–9003 on 127.0.0.1")
    print("   Running 5 epochs then stopping")
    print("   Press Ctrl+C to stop early\n")

    def run_node(node_id):
        import beacon_config.settings as cfg
        cfg.NODES        = LOCAL_NODES
        cfg.ENTROPY_MODE = "prng"
        cfg.LISTEN_PORT  = 9000 + node_id
        cfg.VDF_ENABLED  = False

        setup_logging(node_id)
        beacon = QRNGBeacon(node_id=node_id, entropy_mode="prng", nodes=LOCAL_NODES)
        beacon.start(n_epochs=5)

    procs = []
    for nid in range(4):
        p = multiprocessing.Process(target=run_node, args=(nid,), daemon=True)
        p.start()
        procs.append(p)
        time.sleep(0.4)

    try:
        for p in procs:
            p.join(timeout=120)
    except KeyboardInterrupt:
        print("\nStopping local test...")
    finally:
        for p in procs:
            if p.is_alive():
                p.terminate()

    print("\nLocal test complete — check logs/node_*.log for details")


# ── CLI ───────────────────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(description="QRNG Randomness Beacon")
    p.add_argument("--test-entropy", action="store_true")
    p.add_argument("--local-test",   action="store_true")
    p.add_argument("--bench",        action="store_true")
    p.add_argument("--epochs",  type=int, default=BENCH_EPOCHS)
    p.add_argument("--node-id", type=int,
                   default=int(os.environ.get("NODE_ID", 0)))
    p.add_argument("--mode",    choices=["qrng", "prng", "hybrid"],
                   default=os.environ.get("ENTROPY_MODE", ENTROPY_MODE))
    return p.parse_args()


if __name__ == "__main__":
    args   = parse_args()
    logger = setup_logging(args.node_id)

    if args.test_entropy:
        ok = test_entropy_source(args.node_id, args.mode)
        sys.exit(0 if ok else 1)

    if args.local_test:
        run_local_test()
        sys.exit(0)

    beacon = QRNGBeacon(node_id=args.node_id, entropy_mode=args.mode)
    beacon.start(n_epochs=args.epochs if args.bench else None)