# Beaqon

**Verifiable Randomness Beacons with Hardware Quantum Entropy on Constrained IoT Nodes**

Beaqon is a threshold randomness beacon protocol deployed on real IoT hardware. It combines hardware quantum random number generation (QRNG) with a commit-reveal protocol, Feldman VSS, Shamir secret sharing, and a Wesolowski VDF to produce publicly verifiable, bias-resistant beacon outputs on ARM Cortex-A8 nodes.

> This repository accompanies the paper: *"Beaqon: Verifiable Randomness Beacons with Hardware Quantum Entropy on Constrained IoT Nodes"* submitted to IEEE GLOBECOM 2026.

---

## Key Properties

- **Decentralised entropy**: every node independently fetches quantum entropy from an IDQ Quantis QRNG device — no leader node
- **Threshold unpredictability**: output is unpredictable until the VDF completes, even if up to t nodes are Byzantine
- **Bias resistance**: Shamir secret sharing + Feldman VSS prevents any coalition of ≤t nodes from biasing the output
- **Output delay**: Wesolowski VDF over RSA-2048 enforces a sequential computation delay (~22s at T=2¹⁴ on A8 hardware)
- **Negligible QRNG overhead**: hardware quantum entropy adds ~101ms per epoch (~0.23% of total epoch duration)
- **Empirically validated**: 100-epoch runs at n=4/8/16/32/64 nodes on FiT-IoT Grenoble testbed

---

## Security Note

Beaqon is **quantum-aware but not fully quantum-safe**. SHA3-256 commitments provide 128-bit post-quantum security (Grover-resistant). The Wesolowski VDF over RSA-2048 does not withstand Shor's algorithm — migration to a class-group VDF is identified as future work. This limitation is shared by all currently deployed randomness beacons (drand, RANDAO).

---

## Repository Structure

```
beaqon/
├── main.py                    # Entry point — beacon orchestrator
├── beacon_core/
│   ├── epoch.py               # Epoch state machine (commit/reveal/recover/VDF)
│   └── entropy.py             # QRNG and PRNG entropy sources
├── beacon_config/
│   └── settings.py            # Configuration — node discovery, VDF, network
├── beacon_crypto/
│   ├── primitives.py          # SHA3-256 commitments, Shamir VSS, Feldman
│   └── vdf.py                 # Wesolowski VDF over RSA-2048
├── network/
│   └── transport.py           # HTTP/REST beacon network layer
├── benchmarks/
│   └── metrics.py             # Per-epoch CSV logging and benchmark summary
├── deploy.sh                  # FiT-IoT deployment script
├── run_experiment.sh          # Experiment launcher and result collector
├── requirements.txt           # Python dependencies
└── tests/                     # Unit tests
```

---

## Hardware Requirements

**QRNG hardware (for qrng mode):**
- ID Quantique Quantis QRNG device
- Exposed via HTTP endpoint (direct LAN or ngrok tunnel)
- Set `QRNG_URL` environment variable to your endpoint

**Compute nodes:**
- Any Linux node with Python 3.8+
- Tested on ARM Cortex-A8 (FiT-IoT Grenoble A8 nodes)
- Minimum: 2 nodes (t=0, no fault tolerance)
- Recommended: 4+ nodes for meaningful threshold security

**Network:**
- All nodes must be mutually reachable on port 9000
- Wired Ethernet recommended for low-latency commit/reveal phases

---

## Installation

```bash
git clone 
cd beaqon
pip install -r requirements.txt
```

---

## Configuration

All configuration is via environment variables.

| Variable | Default | Description |
|----------|---------|-------------|
| `QRNG_URL` | `Please use your own source` | IDQ Quantis HTTP endpoint |
| `BEACON_NODES` | auto-discover | Comma-separated node IPs e.g. `10.0.12.1,10.0.12.2` |
| `ENTROPY_MODE` | `qrng` | `qrng` or `prng` |
| `VDF_DELAY_T` | `2^14`  | VDF hardness — squarings count |
| `NODE_ID` | `0` | This node's ID (0-indexed) |

### Quick local test (4 nodes, PRNG mode, no QRNG hardware needed):

```bash
python main.py --local-test
```

### Single node benchmark run:

```bash
# Terminal for each node (adjust NODE_ID)
export BEACON_NODES="10.0.12.1,10.0.12.2,10.0.12.3,10.0.12.4"
export ENTROPY_MODE=qrng
export QRNG_URL=""
export VDF_DELAY_T=16384

NODE_ID=0 python main.py --bench --epochs 100
NODE_ID=1 python main.py --bench --epochs 100
NODE_ID=2 python main.py --bench --epochs 100
NODE_ID=3 python main.py --bench --epochs 100
```

### Test QRNG connectivity:

```bash
export QRNG_URL="https://your-ngrok-url.ngrok-free.app"
python main.py --test-entropy
```

---

## FiT-IoT Testbed Deployment

### Prerequisites
- IoT-LAB account at https://www.iot-lab.info
- SSH key registered at https://www.iot-lab.info/testbed/profile
- `iotlabcli` installed: `pip install iotlabcli && iotlab-auth -u YOUR_USERNAME`

### Reserve nodes

```bash
# Reserve 16 A8 nodes for 5 hours
iotlab-experiment submit -n beaqon_experiment -d 300 -l grenoble,a8,1-16

# Check status
iotlab-experiment get -i EXPERIMENT_ID -s
```

### Deploy

```bash
# SSH into frontend
ssh YOUR_USERNAME@grenoble.iot-lab.info

# Upload code from local machine
rsync -av --exclude='venv/' --exclude='__pycache__/' \
    beaqon/ YOUR_USERNAME@grenoble.iot-lab.info:~/beaqon/

# Deploy to nodes (from frontend)
bash deploy.sh 1 2 3 4 5 7 8 9 10 11 12 13 14 15 16
```

### Run scaling experiments

```bash
# Start tmux session (survives SSH disconnection)
tmux new -s beaqon_run

# Launch experiment chain
bash run_experiment.sh --mode qrng --epochs 100 --nodes "1 2 3 4" --vdf 16384 --tag n4 && \
bash run_experiment.sh --mode prng --epochs 100 --nodes "1 2 3 4" --vdf 16384 --tag n4

# Detach: Ctrl+B then D
# Results collected automatically to ~/results/TIMESTAMP_mode_nN_tag/
```

### Collect results

```bash
# Pull to local machine
scp -r YOUR_USERNAME@grenoble.iot-lab.info:~/results/ ~/beaqon_results/
```

---

## VDF Parameter Reference

| T | Time on A8 node | Use case |
|---|----------------|----------|
| 2¹² = 4,096 | ~0.005s | Testing only |
| 2¹³ = 8,192 | ~0.01s | Testing only |
| 2¹⁴ = 16,384 | ~21.7s | Paper baseline |
| 2¹⁵ = 32,768 | ~43s | Higher security |
| 2¹⁶ = 65,536 | ~87s | Default |

---

## Experimental Results

All results from the paper are reproducible using the scripts in this repository.

| n | Mode | Mean latency | VDF time | Participation |
|---|------|-------------|----------|---------------|
| 4 | QRNG | ~43s | 22.3s | 100% |
| 4 | PRNG | ~43s | 22.3s | 100% |
| 8 | QRNG | ~43s | 22.3s | 100% |
| 8 | PRNG | ~43s | 22.3s | 100% |
| 16 | QRNG | ~43s | 22.3s | 100% |
| 16 | PRNG | ~43s | 22.3s | 100% |
| 32 | QRNG | ~75s | 22.3s | ~70% |
| 32 | PRNG | ~75s | 22.3s | ~70% |
| 64 | QRNG | ~209s | 22.3s | ~30% |
| 64 | PRNG | ~223s | 22.3s | ~30% |

> Note: n=32/64 participation reduction is due to node process degradation over multi-day FiT-IoT reservations, not a protocol limitation. Run all experiments on Day 1 of a fresh reservation for best results.

---

## NIST SP 800-22 Randomness Testing

Beacon outputs pass NIST SP 800-22 tests. To reproduce:

```bash
# Extract binary files from beacon CSVs
python extract_nist_bins.py --dir ~/beaqon_results --out ~/nist_input

# Build NIST STS
cd NIST-Statistical-Test-Suite-master/sts
mkdir -p experiments/AlgorithmTesting/{Frequency,BlockFrequency,CumulativeSums,Runs,LongestRun,Rank,FFT,NonOverlappingTemplate,OverlappingTemplate,Universal,ApproximateEntropy,RandomExcursions,RandomExcursionsVariant,Serial,LinearComplexity}
make

# Run tests
./assess 25600
# Select: [0] Input File → path to .bin → 1 bitstream → [1] all tests → [1] binary
```

---

## Limitations

- **VDF is not post-quantum**: RSA-2048 modulus is vulnerable to Shor's algorithm. Migration to class-group VDF is planned for follow-on work.
- **Single QRNG device**: all nodes fetch from one IDQ Quantis device via ngrok tunnel. At n=64, concurrent fetching causes measurable queuing (~101ms vs ~89ms at n=4). Distributed QRNG infrastructure would eliminate this.
- **Liveness under crash faults**: if alive contributors drop below threshold t+1, the epoch deadlocks. A production deployment should add epoch timeouts. Further work is undergoing as part of future work/plan.
- **Pure Python**: VDF timing (~22s) is platform-specific to ARM Cortex-A8 at T=2¹⁴ and is not a universal security bound. In order to simulate large sum of nodes, we discovered this VDF value on constrained devices to be practical and reasonable for deployment analysis by not cutting down on security aspects. 
- *FitIoT Node Failures*: FitIoT nodes are mischevious. In a large scale booking several nodes silently die dampening most of the evaluation and keeping the experimentation on an infinite loop. Experimentation on fresh nodes result in better evaluation, whereas experimentation on old nodes, reserved 3 days ago, demonstrated increase cases of node dropouts.  

---

## Citation

If you use Beaqon in your research, please cite:

```bibtex
@inproceedings{beaqon2026,
  title     = {Beaqon: Verifiable Randomness Beacon with Hardware Quantum Entropy on Constrained IoT Nodes},
  author    = {Siddharth Das},
  booktitle = {Proceedings of IEEE Global Communications Conference (GLOBECOM)},
  year      = {2026},
  note      = {Communication and Information System Security Symposium}
}
```

---

## License

MIT License — see LICENSE file.

---

## Acknowledgements

Experiments conducted on the FiT-IoT Grenoble testbed (https://www.iot-lab.info). QRNG hardware provided by ID Quantique Quantis.
