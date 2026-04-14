#!/usr/bin/env bash
# =============================================================================
# run_experiment.sh  —  QBeacon FiT-IoT Experiment Runner
# =============================================================================
# Run from the FiT-IoT frontend. Requires deploy.sh to have been run first.
# settings.py is DYNAMIC — nodes are auto-discovered via TCP probe at startup.
# No manual settings.py editing needed between runs.
#
# Usage:
#   bash run_experiment.sh --mode <qrng|prng> --epochs <N> [options]
#
# Options:
#   --mode      qrng or prng                           (required)
#   --epochs    number of epochs                       (default: 100)
#   --nodes     node IDs to use e.g. "1 2 3 4"        (default: all 15)
#   --vdf       VDF T value                            (default: 65536)
#   --tag       extra label for results folder         (default: none)
#
# Examples:
#   bash run_experiment.sh --mode qrng --epochs 100 --nodes "1 2 3 4" --tag n4
#   bash run_experiment.sh --mode prng --epochs 100 --nodes "1 2 3 4" --tag n4
#   bash run_experiment.sh --mode qrng --epochs 100 --nodes "1 2 3 4 5 7 8 9" --tag n8
#   bash run_experiment.sh --mode qrng --epochs 50  --nodes "1 2 3 4" --vdf 16384 --tag vdf14
# =============================================================================

# ── Defaults ──────────────────────────────────────────────────────────────────
MODE=""
EPOCHS=100
NODES=(1 2 3 4 5 7 8 9 10 11 12 13 14 15 16)
VDF_T=65536
TAG=""
RESULTS_DIR="${HOME}/results"
QBEACON_DIR="${HOME}/QBeacon"

# ── Colours ───────────────────────────────────────────────────────────────────
GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; RED='\033[0;31m'; NC='\033[0m'
info()    { echo -e "${GREEN}[run]${NC} $*"; }
warning() { echo -e "${YELLOW}[run]${NC} $*"; }
status()  { echo -e "${CYAN}[run]${NC} $*"; }
error()   { echo -e "${RED}[run]${NC} $*"; exit 1; }

# ── Parse arguments ───────────────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
    case $1 in
        --mode)   MODE="$2";                          shift 2 ;;
        --epochs) EPOCHS="$2";                        shift 2 ;;
        --nodes)  IFS=' ' read -ra NODES <<< "$2";   shift 2 ;;
        --vdf)    VDF_T="$2";                         shift 2 ;;
        --tag)    TAG="_$2";                          shift 2 ;;
        *) error "Unknown argument: $1" ;;
    esac
done

# ── Validate ──────────────────────────────────────────────────────────────────
[[ "$MODE" == "qrng" || "$MODE" == "prng" ]] || error "--mode must be 'qrng' or 'prng'"
[[ "$EPOCHS" =~ ^[0-9]+$ ]]                  || error "--epochs must be a number"
N=${#NODES[@]}

# ── Build BEACON_NODES env string (IPs from node IDs) ────────────────────────
BEACON_NODES_ENV=""
for node in "${NODES[@]}"; do
    BEACON_NODES_ENV+="10.0.12.${node},"
done
BEACON_NODES_ENV="${BEACON_NODES_ENV%,}"   # strip trailing comma

# ── Derived values ────────────────────────────────────────────────────────────
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
LABEL="${TIMESTAMP}_${MODE}_n${N}${TAG}"
OUT_DIR="${RESULTS_DIR}/${LABEL}"
EPOCH_SEC=110
TOTAL_MIN=$(( EPOCHS * EPOCH_SEC / 60 ))
TOTAL_HR=$(echo "scale=1; $TOTAL_MIN / 60" | bc)
MONITOR_NODE="${NODES[0]}"
MONITOR_ID=0

# ── Banner ────────────────────────────────────────────────────────────────────
echo ""
echo "========================================================"
echo "  QBeacon Experiment Runner"
echo "  Mode        : ${MODE^^}"
echo "  Epochs      : ${EPOCHS}"
echo "  Nodes       : ${NODES[*]}  (n=${N})"
echo "  VDF T       : ${VDF_T}"
echo "  BEACON_NODES: ${BEACON_NODES_ENV}"
echo "  Output      : ${OUT_DIR}"
echo "  ETA         : ~${TOTAL_MIN} min (~${TOTAL_HR} hr)"
echo "========================================================"
echo ""

# ── Step 1: Kill existing processes ──────────────────────────────────────────
info "Step 1/5 — Stopping any existing beacon processes..."
for node in "${NODES[@]}"; do
    ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=no \
        root@node-a8-${node} "pkill -f 'python3 main.py' 2>/dev/null || true" || true
done
sleep 2
info "  Done."

# ── Step 2: Clear old logs ────────────────────────────────────────────────────
info "Step 2/5 — Clearing old logs..."
for node in "${NODES[@]}"; do
    ssh -o StrictHostKeyChecking=no root@node-a8-${node} \
        "rm -f ~/QBeacon/logs/*.log ~/QBeacon/logs/*.csv 2>/dev/null || true"
done
info "  Done."

# ── Step 3: Launch beacon on all nodes ───────────────────────────────────────
info "Step 3/5 — Launching beacon (mode=${MODE}, epochs=${EPOCHS}, n=${N})..."
for i in "${!NODES[@]}"; do
    node="${NODES[$i]}"
    LOG="logs/node_${i}.log"
    ssh -n -f -o StrictHostKeyChecking=no root@node-a8-${node} \
        "cd ~/QBeacon && \
         BEACON_NODES=${BEACON_NODES_ENV} \
         ENTROPY_MODE=${MODE} \
         VDF_DELAY_T=${VDF_T} \
         python3 main.py \
             --node-id ${i} \
             --bench \
             --epochs ${EPOCHS} \
             --mode ${MODE} \
             > ${LOG} 2>&1"
    echo "  Launched node-a8-${node} as node-id ${i} → ${LOG}"
done

START_TIME=$(date +%s)
info "  All ${N} nodes launched at $(date '+%H:%M:%S')"

# ── Step 4: Monitor progress ──────────────────────────────────────────────────
info "Step 4/5 — Monitoring (Ctrl+C to detach — experiment keeps running)..."
echo ""

while true; do
    sleep 30

    COMPLETED=$(ssh -o StrictHostKeyChecking=no root@node-a8-${MONITOR_NODE} \
        "grep -c 'Epoch [0-9]* OK' ~/QBeacon/logs/node_${MONITOR_ID}.log 2>/dev/null" \
        2>/dev/null || echo "0")

    # Sanitise — strip whitespace/newlines
    COMPLETED=$(echo "$COMPLETED" | tr -d '[:space:]')
    [[ "$COMPLETED" =~ ^[0-9]+$ ]] || COMPLETED=0

    ELAPSED=$(( $(date +%s) - START_TIME ))
    ELAPSED_MIN=$(( ELAPSED / 60 ))

    if [ "$COMPLETED" -gt 0 ]; then
        RATE=$(echo "scale=2; $ELAPSED / $COMPLETED" | bc 2>/dev/null || echo "0")
        REMAINING=$(echo "scale=0; ($EPOCHS - $COMPLETED) * $RATE / 60" | bc 2>/dev/null || echo "?")
        status "  Epoch ${COMPLETED}/${EPOCHS}  |  elapsed: ${ELAPSED_MIN}m  |  ~${REMAINING}m remaining"
    else
        status "  Waiting for first epoch...  |  elapsed: ${ELAPSED_MIN}m"
    fi

    if [ "$COMPLETED" -ge "$EPOCHS" ]; then
        echo ""
        info "All ${EPOCHS} epochs complete!"
        break
    fi

    # Crash check
    for i in "${!NODES[@]}"; do
        node="${NODES[$i]}"
        ALIVE=$(ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 root@node-a8-${node} \
            "pgrep -f 'python3 main.py' > /dev/null 2>&1 && echo yes || echo no" 2>/dev/null || echo "unknown")
        if [ "$ALIVE" = "no" ] && [ "$COMPLETED" -lt "$EPOCHS" ]; then
            warning "  node-a8-${node} process not running — may have crashed"
        fi
    done
done

END_TIME=$(date +%s)
TOTAL_ELAPSED_MIN=$(( (END_TIME - START_TIME) / 60 ))

# ── Step 5: Collect results ───────────────────────────────────────────────────
info "Step 5/5 — Collecting results → ${OUT_DIR}"
mkdir -p "${OUT_DIR}"

for i in "${!NODES[@]}"; do
    node="${NODES[$i]}"
    NODE_OUT="${OUT_DIR}/node-${node}"
    mkdir -p "${NODE_OUT}"
    scp -r -o StrictHostKeyChecking=no \
        root@node-a8-${node}:~/QBeacon/logs/ "${NODE_OUT}/" 2>/dev/null \
        && echo "  Collected node-a8-${node} → ${NODE_OUT}/logs/" \
        || warning "  Failed to collect from node-a8-${node}"
done

# Write metadata
cat > "${OUT_DIR}/experiment_info.txt" << EOF
Experiment  : ${LABEL}
Date        : $(date)
Mode        : ${MODE}
Epochs      : ${EPOCHS}
Node IDs    : ${NODES[*]}
n_nodes     : ${N}
VDF_T       : ${VDF_T}
BEACON_NODES: ${BEACON_NODES_ENV}
Duration    : ${TOTAL_ELAPSED_MIN} minutes
EOF

# ── Summary ───────────────────────────────────────────────────────────────────
echo ""
echo "========================================================"
echo "  Experiment Complete"
echo "  Total time : ${TOTAL_ELAPSED_MIN} minutes"
echo "  Results    : ${OUT_DIR}"
echo ""

CSV=$(ls "${OUT_DIR}/node-${MONITOR_NODE}/logs/"*.csv 2>/dev/null | head -1)
if [ -n "$CSV" ]; then
    echo "  Quick stats (node-a8-${MONITOR_NODE}):"
    python3 - "$CSV" << 'PYEOF'
import sys, csv
rows = list(csv.DictReader(open(sys.argv[1])))
if not rows:
    print("  No data in CSV"); sys.exit(0)
def mean(col):
    v = [float(r[col]) for r in rows if r.get(col)]
    return sum(v)/len(v) if v else 0
n    = len(rows)
lat  = mean('total_latency_ms')
vdf  = mean('vdf_eval_ms')
comm = mean('commit_phase_ms')
n_nodes = int(rows[0].get('n_nodes', 0))
full = sum(1 for r in rows if int(r.get('n_contributors','0')) == n_nodes)
print(f"  Epochs completed   : {n}")
print(f"  n_nodes (protocol) : {n_nodes}")
print(f"  Avg total latency  : {lat/1000:.1f}s")
print(f"  Avg VDF time       : {vdf/1000:.1f}s")
print(f"  Avg commit phase   : {comm/1000:.1f}s")
print(f"  Full participation : {full}/{n}  ({100*full//n if n else 0}%)")
PYEOF
fi

echo ""
echo "  Next steps:"
if [ "$MODE" = "qrng" ]; then
    echo "    bash run_experiment.sh --mode prng --epochs ${EPOCHS} --nodes \"${NODES[*]}\" --tag n${N}${TAG}"
else
    echo "    bash run_experiment.sh --mode qrng --epochs ${EPOCHS} --nodes \"${NODES[*]}\" --tag n${N}${TAG}"
fi
echo "    scp -r userid@grenoble.iot-lab.info:~/results/${LABEL}/ ~/qbeacon_results/"
echo "========================================================"
