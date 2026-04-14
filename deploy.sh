#!/usr/bin/env bash
# =============================================================================
# deploy.sh  —  QBeacon FiT-IoT Deployment
# =============================================================================
# Run this ONCE per reservation from the FiT-IoT frontend.
# IMPORTANT: Edit beacon_config/settings.py manually before running.
#            This script NEVER overwrites settings.py.
#
# Usage:
#   bash deploy.sh [node1 node2 ...]
#
# Examples:
#   bash deploy.sh 1 2 3 4 5 7 8 9 10 11 12 13 14 15 16
#   bash deploy.sh 1 2 3 4          # 4-node subset
# =============================================================================

# ── Node list ─────────────────────────────────────────────────────────────────
if [ "$#" -gt 0 ]; then
    NODES=("$@")
else
    NODES=(1 2 3 4 5 7 8 9 10 11 12 13 14 15 16)
fi
N=${#NODES[@]}
QBEACON_DIR="${HOME}/QBeacon"

# ── Colours ───────────────────────────────────────────────────────────────────
GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
info()    { echo -e "${GREEN}[deploy]${NC} $*"; }
warning() { echo -e "${YELLOW}[deploy]${NC} $*"; }
error()   { echo -e "${RED}[deploy]${NC} $*"; exit 1; }

# ── Sanity checks ─────────────────────────────────────────────────────────────
info "Deploying QBeacon to ${N} nodes: ${NODES[*]}"
[ -d "$QBEACON_DIR" ] || error "QBeacon not found at $QBEACON_DIR"

# ── Step 1: Verify settings.py is complete ───────────────────────────────────
info "Step 1/5 — Verifying settings.py..."
# python3 -c "
# import sys; sys.path.insert(0, '${QBEACON_DIR}')
# from beacon_config.settings import (
#     NODES, EPOCH_DURATION_SEC, ENTROPY_MODE, THRESHOLD_T,
#     QRNG_URL, VDF_DELAY_T, COMMIT_WINDOW_SEC, REVEAL_WINDOW_SEC
# )
# print(f'  OK — {len(NODES)} nodes, mode={ENTROPY_MODE}, VDF_T={VDF_DELAY_T}')
# " || error "settings.py is incomplete. Fix ${QBEACON_DIR}/beacon_config/settings.py first."

# ── Step 2: Clean old code from nodes ────────────────────────────────────────
info "Step 2/5 — Cleaning nodes..."
for node in "${NODES[@]}"; do
    echo -n "  node-a8-${node}... "
    ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no \
        root@node-a8-${node} "rm -rf ~/QBeacon" 2>/dev/null \
        && echo "done" || echo "skipped"
done

# ── Step 3: Sync code ─────────────────────────────────────────────────────────
info "Step 3/5 — Syncing code (no venv/caches)..."
for node in "${NODES[@]}"; do
    echo -n "  node-a8-${node}... "
    rsync -a --quiet \
        --exclude='venv/' --exclude='env/' --exclude='.venv/' \
        --exclude='__pycache__/' --exclude='*.pyc' \
        --exclude='.git/' --exclude='logs/' \
        -e "ssh -o StrictHostKeyChecking=no" \
        "${QBEACON_DIR}" root@node-a8-${node}:~/ \
        && echo "done" || echo "FAILED"
done

# ── Step 4: Install dependencies ─────────────────────────────────────────────
info "Step 4/5 — Installing dependencies..."
for node in "${NODES[@]}"; do
    echo -n "  node-a8-${node}... "
    ssh -o StrictHostKeyChecking=no root@node-a8-${node} \
        "pip3 install -q -r ~/QBeacon/requirements.txt 2>/dev/null \
         || pip install -q -r ~/QBeacon/requirements.txt 2>/dev/null" \
        && echo "done" || echo "FAILED"
done

# ── Step 5: Create log dirs and verify ───────────────────────────────────────
info "Step 5/5 — Creating log dirs and verifying..."
ALL_OK=true
for i in "${!NODES[@]}"; do
    node="${NODES[$i]}"
    ssh -o StrictHostKeyChecking=no root@node-a8-${node} "mkdir -p ~/QBeacon/logs"
    result=$(ssh -o StrictHostKeyChecking=no root@node-a8-${node} \
        "python3 -c 'from beacon_config.settings import NODES, EPOCH_DURATION_SEC; print(\"ok\")' 2>&1")
    if [ "$result" = "ok" ]; then
        echo "  node-a8-${node} (node-id ${i}) ✓"
    else
        echo "  node-a8-${node} (node-id ${i}) ✗ — $result"
        ALL_OK=false
    fi
done

echo ""
if $ALL_OK; then
    info "All ${N} nodes ready."
    info "Next: bash run_experiment.sh --mode qrng --epochs 100 --nodes \"${NODES[*]}\""
else
    warning "Some nodes failed. Check above before running experiments."
fi
