"""
QRNG Beacon — Configuration
FiT-IoT Deployment Settings
*---- Mostly taken care by the .sh files now ----*
Node list is DYNAMIC — at startup, all candidate nodes are probed and
only the reachable ones are used. No manual editing needed when changing
node count. Just launch with --node-id and the protocol self-configures.
"""

import socket
import os
import logging

# ── IDQ QRNG Hardware ────────────────────────────────────────────────
QRNG_URL         = ""  # ← update when you own entry poi
QRNG_BITS        = 256
QRNG_TIMEOUT_SEC = 5.0
QRNG_FALLBACK    = False       # keep False during benchmarks

# ── Beacon Protocol ──────────────────────────────────────────────────
EPOCH_DURATION_SEC     = 10
COMMIT_WINDOW_SEC      = 10
REVEAL_WINDOW_SEC      = 10
RECONSTRUCTION_TIMEOUT = 4
THRESHOLD_T            = None  # None = floor((n-1)/3) computed from live n

# ── VDF Parameters ───────────────────────────────────────────────────
VDF_ENABLED = True
VDF_DELAY_T = 2**16            # ~87s on A8. Already overriden via env: VDF_DELAY_T=16384
VDF_BITS    = 2048

# ── Network ──────────────────────────────────────────────────────────
NODE_ID           = None       # set via --node-id CLI arg
LISTEN_PORT       = 9000
BROADCAST_TIMEOUT = 2.0
MAX_RETRIES       = 3

# ── Crypto ───────────────────────────────────────────────────────────
HASH_ALGORITHM = "sha3_256"
SHAMIR_PRIME   = (
    0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
)

# ── Benchmarking ─────────────────────────────────────────────────────
BENCH_EPOCHS      = 100
BENCH_NODE_COUNTS = [4, 6, 8, 16]
LOG_DIR           = "logs/"
METRICS_FILE      = "logs/metrics.csv"

# ── Experiment Mode ───────────────────────────────────────────────────
# Override via env: ENTROPY_MODE=prng python main.py ...
ENTROPY_MODE = os.environ.get("ENTROPY_MODE", "qrng")

# ── VDF override via env ──────────────────────────────────────────────
_vdf_env = os.environ.get("VDF_DELAY_T")
if _vdf_env:
    VDF_DELAY_T = int(_vdf_env)

# ── Dynamic Node Discovery ────────────────────────────────────────────
# All candidate node IPs for this reservation (a8-1 to a8-16, skip a8-6)
_CANDIDATE_IPS = [
    "10.0.12.1",  "10.0.12.2",  "10.0.12.3",  "10.0.12.4",
    "10.0.12.5",  "10.0.12.7",  "10.0.12.8",  "10.0.12.9",
    "10.0.12.10", "10.0.12.11", "10.0.12.12", "10.0.12.13",
    "10.0.12.14", "10.0.12.15", "10.0.12.16",
]

def _is_reachable(host: str, port: int = 9000, timeout: float = 1.5) -> bool:
    """TCP probe — returns True if host:port accepts a connection."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False

def _discover_nodes(candidates: list, port: int = 9000) -> list:
    """
    Probe all candidates and return sorted list of reachable ones.
    Each entry: {"id": <index>, "host": <ip>, "port": <port>}

    Uses BEACON_NODES env var to override discovery entirely:
        BEACON_NODES="10.0.12.1,10.0.12.2,10.0.12.3,10.0.12.4"
    Useful for forcing a specific subset without code changes.
    """
    # Env override — explicit node list
    env_nodes = os.environ.get("BEACON_NODES")
    if env_nodes:
        ips = [ip.strip() for ip in env_nodes.split(",") if ip.strip()]
        nodes = [{"id": i, "host": ip, "port": port} for i, ip in enumerate(ips)]
        print(f"[settings] BEACON_NODES override: {len(nodes)} nodes → {ips}")
        return nodes

    # Auto-discover: probe all candidates
    alive = []
    for ip in candidates:
        if _is_reachable(ip, port):
            alive.append(ip)

    nodes = [{"id": i, "host": ip, "port": port} for i, ip in enumerate(alive)]
    print(f"[settings] Auto-discovered {len(nodes)} alive nodes: "
          f"{[n['host'] for n in nodes]}")
    return nodes


# Build NODES at import time — this runs once when the process starts
NODES = _discover_nodes(_CANDIDATE_IPS, port=LISTEN_PORT)

if not NODES:
    raise RuntimeError(
        "[settings] No nodes reachable. "
        "Check that beacon processes are running and 10.0.12.x network is up."
    )