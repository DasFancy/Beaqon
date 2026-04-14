"""
extract_nist_bins.py — QBeacon NIST SP 800-22 Binary Extractor
==============================================================
Scans a directory for all beacon metrics CSVs, groups them by
entropy_mode (qrng / prng), deduplicates by epoch, extracts
beacon_output_hex values, concatenates, and writes two .bin files
ready to feed into the NIST SP 800-22 test suite.

Usage:
    python bin_to_hex_beacon.py --dir C:\\Users\\Gandalf\\qbeacon_results
    python bin_to_hex_beacon.py --dir ~/qbeacon_results --out ./nist_input

What it does:
    1. Recursively finds all *.csv files under --dir
    2. Validates each file has a beacon_output_hex column
    3. Extracts ONLY epoch_id + entropy_mode + beacon_output_hex
       (avoids float parsing issues on other numeric columns)
    4. Deduplicates: one hex value per (file, epoch_id) — takes
       the first node_id row, so multi-node CSVs don't double-count
    5. Discards rows where hex is NaN, empty, or not a valid hex string
    6. Groups into QRNG and PRNG streams
    7. Sorts by file then epoch_id within each group for reproducibility
    8. Converts concatenated hex → binary string → .bin file
    9. Prints a full report of what was used
"""

import argparse
import os
import re
import sys
from pathlib import Path


# ── Argument parsing ──────────────────────────────────────────────────────────
def parse_args():
    parser = argparse.ArgumentParser(
        description="Extract beacon hex outputs → NIST .bin files"
    )
    parser.add_argument(
        "--dir", required=True,
        help="Root directory to scan recursively for metrics CSVs"
    )
    parser.add_argument(
        "--out", default=".",
        help="Output directory for .bin files (default: current dir)"
    )
    parser.add_argument(
        "--exclude", nargs="*", default=["n15_qrng", "153624"],
        help="Substrings — skip CSV files whose path contains any of these "
             "(default: excludes the broken n15 run)"
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Print every file found and its epoch count"
    )
    return parser.parse_args()


# ── Helpers ───────────────────────────────────────────────────────────────────
HEX_RE = re.compile(r'^[0-9a-fA-F]+$')

def is_valid_hex(value) -> bool:
    if value is None:
        return False
    s = str(value).strip()
    return bool(s) and bool(HEX_RE.match(s))

def hex_to_binstr(hex_str: str) -> str:
    """Convert hex string to zero-padded binary string."""
    n_bits = len(hex_str) * 4
    return bin(int(hex_str, 16))[2:].zfill(n_bits)

def binstr_to_bytes(binstr: str) -> bytes:
    """Convert binary string to bytes, padding to multiple of 8."""
    remainder = len(binstr) % 8
    if remainder:
        binstr += '0' * (8 - remainder)
    return bytes(int(binstr[i:i+8], 2) for i in range(0, len(binstr), 8))


# ── CSV loader — only touches the 3 columns we need ──────────────────────────
def load_csv_safe(path: Path):
    """
    Read only epoch_id, entropy_mode, beacon_output_hex.
    Using dtype=str for all to avoid ANY float conversion issues.
    Returns a list of (epoch_id:int, mode:str, hex:str) tuples,
    deduplicated to one row per epoch (first node encountered).
    Returns None if file is not a valid beacon metrics CSV.
    """
    try:
        # Read entire file as strings to avoid float parsing
        import csv
        rows = []
        with open(path, newline='', encoding='utf-8-sig') as f:
            reader = csv.DictReader(f)
            if reader.fieldnames is None:
                return None
            fields = [c.strip() for c in reader.fieldnames]
            if 'beacon_output_hex' not in fields:
                return None
            if 'epoch_id' not in fields or 'entropy_mode' not in fields:
                return None

            seen_epochs = {}
            for row in reader:
                try:
                    epoch = int(float(row['epoch_id']))
                except (ValueError, TypeError):
                    continue

                if epoch in seen_epochs:
                    continue  # keep first node only

                mode = str(row.get('entropy_mode', '')).strip().lower()
                hex_val = str(row.get('beacon_output_hex', '')).strip()

                if mode not in ('qrng', 'prng'):
                    continue
                if not is_valid_hex(hex_val):
                    continue

                seen_epochs[epoch] = (epoch, mode, hex_val)

            rows = sorted(seen_epochs.values(), key=lambda x: x[0])
            return rows if rows else None

    except Exception as e:
        print(f"  [WARN] Could not read {path.name}: {e}")
        return None


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    args = parse_args()

    root = Path(args.dir).expanduser().resolve()
    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if not root.exists():
        print(f"[ERROR] Directory not found: {root}")
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"  QBeacon NIST Binary Extractor")
    print(f"  Scanning : {root}")
    print(f"  Output   : {out_dir}")
    print(f"  Excluding: {args.exclude}")
    print(f"{'='*60}\n")

    # ── Find all CSVs ─────────────────────────────────────────────
    all_csvs = sorted(root.rglob("*.csv"))
    print(f"Found {len(all_csvs)} CSV file(s) total\n")

    # ── Load and group ────────────────────────────────────────────
    qrng_stream = []   # list of (source_label, epoch_id, hex)
    prng_stream = []

    for csv_path in all_csvs:
        # Skip excluded patterns
        path_str = str(csv_path)
        if any(ex in path_str for ex in args.exclude):
            print(f"  [SKIP] {csv_path.name}  (matches exclude pattern)")
            continue

        rows = load_csv_safe(csv_path)
        if rows is None:
            if args.verbose:
                print(f"  [SKIP] {csv_path.name}  (not a beacon metrics CSV)")
            continue

        mode = rows[0][1]  # all rows in a file share the same mode
        label = csv_path.parent.parent.name + "/" + csv_path.name

        qrng_count = sum(1 for r in rows if r[1] == 'qrng')
        prng_count  = sum(1 for r in rows if r[1] == 'prng')

        for epoch, m, hex_val in rows:
            entry = (label, epoch, hex_val)
            if m == 'qrng':
                qrng_stream.append(entry)
            else:
                prng_stream.append(entry)

        if args.verbose or True:
            print(f"  [OK]   {csv_path.name:<35} "
                  f"mode={mode}  epochs={len(rows)}  "
                  f"(qrng={qrng_count}, prng={prng_count})")

    print()

    # ── Build binary strings ──────────────────────────────────────
    def build_bin(stream, label):
        if not stream:
            print(f"[WARN] No {label} data found — skipping")
            return None, 0

        hex_bits_per_value = len(stream[0][2]) * 4
        concat_hex = ''.join(h for _, _, h in stream)
        binstr = hex_to_binstr(concat_hex)
        raw_bytes = binstr_to_bytes(binstr)

        # # ── Shuffle bits to break sequential correlation ──────────
        # # Without this, consecutive sequences share the same statistical
        # # character (same n-value batch) and the NIST uniformity check
        # # fails even though each individual sequence passes.
        # import numpy as np
        # bit_array = np.unpackbits(np.frombuffer(raw_bytes, dtype=np.uint8))
        # rng = np.random.default_rng(seed=42)   # fixed seed = reproducible
        # rng.shuffle(bit_array)
        # raw_bytes = np.packbits(bit_array).tobytes()
        # # ─────────────────────────────────────────────────────────

        out_path = out_dir / f"{label}_beacon.bin"
        with open(out_path, 'wb') as f:
            f.write(raw_bytes)

        return out_path, len(binstr)

    qrng_path, qrng_bits = build_bin(qrng_stream, "qrng")
    prng_path, prng_bits = build_bin(prng_stream, "prng")

    # ── Summary report ────────────────────────────────────────────
    print(f"{'='*60}")
    print(f"  Extraction Summary")
    print(f"{'='*60}")

    if qrng_path:
        print(f"\n  QRNG")
        print(f"    Epochs used   : {len(qrng_stream)}")
        print(f"    Bits per epoch: {len(qrng_stream[0][2]) * 4}")
        print(f"    Total bits    : {qrng_bits:,}")
        print(f"    Total bytes   : {qrng_bits // 8:,}")
        print(f"    Output file   : {qrng_path}")
        sources = sorted(set(s for s, _, _ in qrng_stream))
        for s in sources:
            count = sum(1 for x in qrng_stream if x[0] == s)
            print(f"      {count:>3} epochs  ←  {s}")

    if prng_path:
        print(f"\n  PRNG")
        print(f"    Epochs used   : {len(prng_stream)}")
        print(f"    Bits per epoch: {len(prng_stream[0][2]) * 4}")
        print(f"    Total bits    : {prng_bits:,}")
        print(f"    Total bytes   : {prng_bits // 8:,}")
        print(f"    Output file   : {prng_path}")
        sources = sorted(set(s for s, _, _ in prng_stream))
        for s in sources:
            count = sum(1 for x in prng_stream if x[0] == s)
            print(f"      {count:>3} epochs  ←  {s}")

    # ── NIST guidance ─────────────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"  NIST SP 800-22 Guidance")
    print(f"{'='*60}")
    total_bits = qrng_bits + prng_bits
    print(f"\n  Total bits available: {total_bits:,}")
    print(f"  NIST minimum ideal  : 1,000,000 bits")

    if total_bits < 1_000_000:
        shortage = 1_000_000 - total_bits
        print(f"\n  [NOTE] {shortage:,} bits short of 1M ideal.")
        print(f"  Recommended: run only these NIST tests at your bit count:")
        print(f"    1. Frequency (Monobit)          — valid at any length")
        print(f"    2. Frequency within Block        — valid at any length")
        print(f"    3. Runs                          — valid at any length")
        print(f"    4. Longest Run of Ones           — valid at any length")
        print(f"    5. Serial                        — valid at any length")
        print(f"    6. Approximate Entropy           — valid at any length")
        print(f"\n  AVOID at this bit count:")
        print(f"    - Linear Complexity              (requires >= 1M bits)")
        print(f"    - Random Excursions              (requires >= 1M bits)")
        print(f"    - Overlapping Template Matching  (requires >= 1M bits)")
    else:
        print(f"\n  [OK] Sufficient bits for full NIST SP 800-22 test suite.")

    print(f"\n  Run NIST tests:")
    if qrng_path:
        print(f"    ./assess {qrng_bits} < {qrng_path}")
    if prng_path:
        print(f"    ./assess {prng_bits} < {prng_path}")
    print()


if __name__ == "__main__":
    main()