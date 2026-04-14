"""
QBeacon Power Consumption Analysis
===================================
Parses OML files from FiT-IoT A8 nodes and correlates with epoch timeline
from beacon CSV metrics. Extracts per-phase energy consumption.

Usage:
    python analyze_power.py \
        --oml-dir  ~/qbeacon_power_oml/ \
        --csv-dir  ~/qbeacon_power_results/ \
        --out-dir  ~/qbeacon_power_figures/

Directory structure expected:
    oml-dir/
        a8_1.oml
        a8_2.oml
        ...
    csv-dir/
        <run_folder>/node-1/logs/metrics_n8_qrng.csv
        <run_folder>/node-1/logs/metrics_n8_prng.csv
        ...
"""

import os
import glob
import argparse
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from pathlib import Path

# ── OML Parser ────────────────────────────────────────────────────────────────

def parse_oml(filepath: str) -> pd.DataFrame:
    """
    Parse a FiT-IoT OML consumption file.
    Returns DataFrame with columns: timestamp, power_w, voltage_v, current_a
    """
    rows = []
    with open(filepath, 'r') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith(('protocol:', 'domain:', 'start-time:',
                                            'sender-id:', 'app-name:', 'schema:',
                                            'content:')):
                continue
            parts = line.split()
            if len(parts) != 8:
                continue
            try:
                schema = int(parts[1])
                if schema != 1:
                    continue
                ts_s  = int(parts[3])
                ts_us = int(parts[4])
                power   = float(parts[5])
                voltage = float(parts[6])
                current = float(parts[7])
                timestamp = ts_s + ts_us / 1e6
                rows.append({
                    'timestamp': timestamp,
                    'power_w':   power,
                    'voltage_v': voltage,
                    'current_a': current,
                })
            except (ValueError, IndexError):
                continue

    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values('timestamp').reset_index(drop=True)
    return df


# ── CSV Loader ────────────────────────────────────────────────────────────────

def load_metrics_csv(path: str) -> pd.DataFrame:
    """Load beacon metrics CSV handling merged lines and blank lines."""
    cols = [
        'epoch_id','node_id','n_nodes','t_threshold','entropy_mode',
        'total_latency_ms','commit_phase_ms','reveal_phase_ms','vdf_eval_ms',
        'n_contributors','n_recovered','n_withheld','avg_qrng_fetch_ms',
        'beacon_output_hex','commit_bytes_sent','reveal_bytes_sent','total_bytes_sent'
    ]
    good_lines = []
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            fields = line.split(',')
            if fields[0] == 'epoch_id':
                continue
            if len(fields) == 17:
                good_lines.append(line)
            elif len(fields) == 34:
                good_lines.append(','.join(fields[:17]))
                good_lines.append(','.join(fields[17:]))

    import io
    df = pd.read_csv(io.StringIO('\n'.join(good_lines)), names=cols)
    return df


def find_csv(csv_dir: str, mode: str, n: int) -> str | None:
    """Find metrics CSV for given mode and node count."""
    pattern = os.path.join(csv_dir, '**', f'metrics_n{n}_{mode}.csv')
    matches = glob.glob(pattern, recursive=True)
    if matches:
        return matches[0]
    return None


# ── Phase Energy Extraction ───────────────────────────────────────────────────

def extract_phase_power(oml_df: pd.DataFrame, epoch_start: float,
                         commit_ms: float, vdf_ms: float,
                         reveal_ms: float) -> dict:
    """
    Given OML data and epoch timing, extract mean power per phase.
    epoch_start: Unix timestamp of epoch start
    All phase durations in milliseconds.
    """
    commit_end  = epoch_start + commit_ms / 1000
    vdf_end     = commit_end  + vdf_ms    / 1000
    reveal_end  = vdf_end     + reveal_ms / 1000

    def mean_power(t_start, t_end):
        mask = (oml_df['timestamp'] >= t_start) & (oml_df['timestamp'] < t_end)
        subset = oml_df.loc[mask, 'power_w']
        return subset.mean() if len(subset) > 0 else np.nan

    return {
        'commit_power_w': mean_power(epoch_start, commit_end),
        'vdf_power_w':    mean_power(commit_end,  vdf_end),
        'reveal_power_w': mean_power(vdf_end,      reveal_end),
        'total_power_w':  mean_power(epoch_start,  reveal_end),
    }


# ── Main Analysis ─────────────────────────────────────────────────────────────

def analyze(oml_dir: str, csv_dir: str, out_dir: str):
    os.makedirs(out_dir, exist_ok=True)

    # ── Load OML files ────────────────────────────────────────────────────────
    print("Loading OML files...")
    oml_files = glob.glob(os.path.join(oml_dir, 'a8_*.oml'))
    if not oml_files:
        print(f"No OML files found in {oml_dir}")
        return

    oml_data = {}
    for f in sorted(oml_files):
        node_num = int(os.path.basename(f).replace('a8_', '').replace('.oml', ''))
        df = parse_oml(f)
        if not df.empty:
            oml_data[node_num] = df
            print(f"  a8_{node_num}: {len(df)} samples, "
                  f"{df['timestamp'].max() - df['timestamp'].min():.0f}s duration, "
                  f"mean power={df['power_w'].mean():.3f}W")

    if not oml_data:
        print("No valid OML data found.")
        return

    # ── Basic power statistics ────────────────────────────────────────────────
    print("\n── Per-node Power Statistics ──")
    all_powers = []
    for node_num, df in sorted(oml_data.items()):
        mean_p = df['power_w'].mean()
        std_p  = df['power_w'].std()
        min_p  = df['power_w'].min()
        max_p  = df['power_w'].max()
        all_powers.append(mean_p)
        print(f"  Node {node_num:2d}: mean={mean_p:.3f}W  std={std_p:.3f}W  "
              f"min={min_p:.3f}W  max={max_p:.3f}W")

    print(f"\n  Grand mean across all nodes: {np.mean(all_powers):.3f}W ± {np.std(all_powers):.3f}W")

    # ── Load CSV metrics ──────────────────────────────────────────────────────
    results = {}
    for mode in ['qrng', 'prng']:
        csv_path = find_csv(csv_dir, mode, args.n)
        if csv_path:
            df = load_metrics_csv(csv_path)
            results[mode] = df
            print(f"\nLoaded {mode} CSV: {len(df)} epochs from {csv_path}")
        else:
            print(f"\nNo CSV found for mode={mode} n=8 in {csv_dir}")

    # ── Phase-correlated analysis ─────────────────────────────────────────────
    # Use node 1 as reference (it's in both OML and CSV)
    ref_node = min(oml_data.keys())
    ref_oml  = oml_data[ref_node]

    phase_results = {}
    for mode, csv_df in results.items():
        print(f"\n── Phase Power Analysis ({mode.upper()}) ──")

        # Get experiment start time from OML
        oml_start = ref_oml['timestamp'].min()

        phase_rows = []
        for _, row in csv_df.iterrows():
            # Estimate epoch start time from OML start + epoch offset
            # epoch_id * avg_epoch_duration gives approximate wall time
            avg_epoch_s = csv_df['total_latency_ms'].mean() / 1000
            epoch_start = oml_start + (row['epoch_id'] * avg_epoch_s)

            phases = extract_phase_power(
                ref_oml,
                epoch_start,
                commit_ms  = row['commit_phase_ms'],
                vdf_ms     = row['vdf_eval_ms'],
                reveal_ms  = row['reveal_phase_ms'],
            )
            phases['epoch_id']       = row['epoch_id']
            phases['total_latency_s'] = row['total_latency_ms'] / 1000
            phase_rows.append(phases)

        phase_df = pd.DataFrame(phase_rows).dropna()
        phase_results[mode] = phase_df

        if not phase_df.empty:
            print(f"  Commit phase:  {phase_df['commit_power_w'].mean():.3f}W")
            print(f"  VDF phase:     {phase_df['vdf_power_w'].mean():.3f}W")
            print(f"  Reveal phase:  {phase_df['reveal_power_w'].mean():.3f}W")
            print(f"  Overall mean:  {phase_df['total_power_w'].mean():.3f}W")

            # Energy per epoch
            avg_epoch_s = csv_df['total_latency_ms'].mean() / 1000
            energy_j    = phase_df['total_power_w'].mean() * avg_epoch_s
            print(f"  Energy/epoch:  {energy_j:.2f}J  ({energy_j*1000:.0f}mJ)")
            print(f"  Avg epoch dur: {avg_epoch_s:.1f}s")

# ══════════════════════════════════════════════════════════════════════════════
    #  STYLE  — uniform with scaling figures (Times New Roman / TeX Gyre Termes)
    # ══════════════════════════════════════════════════════════════════════════════
    plt.rcParams.update({
        "font.family":        "serif",
        "font.serif":         ["Times New Roman", "TeX Gyre Termes", "DejaVu Serif"],
        "mathtext.fontset":   "stix",
        "font.size":          11,
        "axes.titlesize":     12,
        "axes.labelsize":     11,
        "xtick.labelsize":    10,
        "ytick.labelsize":    10,
        "legend.fontsize":    10,
        "legend.framealpha":  0.92,
        "legend.edgecolor":   "#DDDDDD",
        "figure.dpi":         150,
        "figure.facecolor":   "white",
        "axes.facecolor":     "white",
        "axes.grid":          True,
        "grid.alpha":         0.25,
        "grid.color":         "#CCCCCC",
        "grid.linestyle":     "--",
        "axes.spines.top":    False,
        "axes.spines.right":  False,
        "axes.edgecolor":     "#BBBBBB",
        "axes.linewidth":     0.8,
        "xtick.color":        "#555555",
        "ytick.color":        "#555555",
        "text.color":         "#222222",
    })

    # ── TU Delft corporate palette — uniform with scaling figures ────────────
    TU_BLUE      = "#00305D"   # TU Blue      — PRNG baseline
    TU_MID_BLUE  = "#2C94CC"   # Middle Blue  — QRNG primary
    TU_MAGENTA   = "#E20074"   # Magenta      — recovery / alerts

    BLUE   = TU_MID_BLUE       # QRNG
    ORANGE = TU_BLUE           # PRNG baseline
    GREEN  = "#009988"         # VDF computation
    GREY   = "#BBBBBB"         # Reveal / fixed phases
    RED    = "#CC3311"         # Reference lines / outliers

    # ── Figure 1: Power trace — two panels, QRNG top / PRNG bottom ───────────────
    print("\nGenerating figures...")
    fig, axes = plt.subplots(2, 1, figsize=(11, 6), sharex=False)

    for ax, (mode, csv_df), color in zip(
            axes, results.items(),
            [BLUE, ORANGE]):

        oml_start = ref_oml["timestamp"].min()
        t_rel     = ref_oml["timestamp"] - oml_start

        # Raw power trace — thin, semi-transparent
        ax.plot(t_rel, ref_oml["power_w"],
                color=color, linewidth=0.5, alpha=0.75)

        # Epoch boundary lines (first 30 only, very faint)
        avg_epoch_s = csv_df["total_latency_ms"].mean() / 1000
        for eid in csv_df["epoch_id"].values[:30]:
            t_start = eid * avg_epoch_s
            ax.axvline(t_start, color="#CCCCCC", linewidth=0.4, zorder=1)

        # Steady-state mean line (epoch 2 onwards to skip cold-start)
        t_steady = 2 * avg_epoch_s
        mask     = t_rel >= t_steady
        if mask.any():
            steady_mean = ref_oml.loc[mask, "power_w"].mean()
            ax.axhline(steady_mean, color=RED, linestyle="--",
                       linewidth=1.2, alpha=0.85,
                       label=f"Steady mean = {steady_mean:.3f} W")

        ax.set_ylabel("Power (W)")
        ax.set_xlim(0, min(30 * avg_epoch_s, t_rel.max()))
        ax.set_ylim(1.4, 3.1)
        ax.legend(loc="lower right")

        # Mode label as text annotation instead of title
        ax.text(0.01, 0.94, mode.upper(),
                transform=ax.transAxes, fontsize=11,
                fontweight="bold", color=color, va="top")

    axes[-1].set_xlabel("Time (s)")
    fig.tight_layout()
    fig.savefig(os.path.join(out_dir, "fig_power_trace.png"),
                dpi=600, bbox_inches="tight", facecolor="white", edgecolor="none")
    plt.close(fig)
    print("  Saved fig_power_trace.png")

    # ── Figure 2: Phase power — difference from baseline ─────────────────────────
    # The absolute stacked bar was visually uninformative (all phases ~2.75W).
    # Instead: show delta from commit-phase baseline to highlight VDF overhead.
    if len(phase_results) >= 1:
        fig, ax = plt.subplots(figsize=(7.5, 4.8))

        modes_list = list(phase_results.keys())
        x          = np.arange(len(modes_list))
        w          = 0.32

        for i, (mode, color) in enumerate(
                zip(modes_list, [BLUE, ORANGE])):
            if mode not in phase_results or phase_results[mode].empty:
                continue
            ph = phase_results[mode]
            baseline = ph["commit_power_w"].mean()
            vdf_delta    = ph["vdf_power_w"].mean()    - baseline
            reveal_delta = ph["reveal_power_w"].mean() - baseline

            xi = x[i]
            # Baseline bar (commit phase)
            ax.bar(xi - w/2, baseline, w,
                   color=color, alpha=0.88, label=f"{mode.upper()} — Commit baseline")
            # VDF delta stacked
            ax.bar(xi - w/2, vdf_delta, w, bottom=baseline,
                   color=GREEN, alpha=0.88,
                   label="VDF overhead" if i == 0 else "_nolegend_")
            # Reveal delta stacked
            ax.bar(xi - w/2, reveal_delta, w,
                   bottom=baseline + vdf_delta,
                   color=GREY, alpha=0.75,
                   label="Reveal overhead" if i == 0 else "_nolegend_")

            total = ph["total_power_w"].mean()
            ax.annotate(f"{total:.3f} W",
                        xy=(xi - w/2, total),
                        xytext=(0, 6), textcoords="offset points",
                        ha="center", fontsize=8.5, color=color)

        # Grand mean line
        ax.axhline(np.mean(all_powers), color=RED, linestyle="--",
                   linewidth=1.2, label=f"Node idle mean = {np.mean(all_powers):.3f} W")

        ax.set_xticks(x - w/2)
        ax.set_xticklabels([m.upper() for m in modes_list])
        ax.set_ylabel("Mean Power (W)")
        ax.set_ylim(0, 3.2)
        ax.legend(fontsize=9, loc="lower right")
        fig.tight_layout()
        fig.savefig(os.path.join(out_dir, "fig_phase_power.png"),
                    dpi=600, bbox_inches="tight", facecolor="white", edgecolor="none")
        plt.close(fig)
        print("  Saved fig_phase_power.png")

    # ── Figure 3: Energy per epoch ────────────────────────────────────────────────
    if results:
        fig, ax = plt.subplots(figsize=(5.5, 4.8))

        energy_vals = {}
        for mode, csv_df in results.items():
            avg_epoch_s = csv_df["total_latency_ms"].mean() / 1000
            mean_power  = (phase_results[mode]["total_power_w"].mean()
                           if mode in phase_results and not phase_results[mode].empty
                           else np.mean(all_powers))
            energy_vals[mode] = mean_power * avg_epoch_s

        modes_list = list(energy_vals.keys())
        vals       = [energy_vals[m] for m in modes_list]
        colors_bar = [BLUE if m == "qrng" else ORANGE for m in modes_list]

        bars = ax.bar(modes_list, vals, color=colors_bar,
                      width=0.42, alpha=0.90)

        for bar, v in zip(bars, vals):
            ax.annotate(f"{v:.1f} J",
                        xy=(bar.get_x() + bar.get_width()/2, v),
                        xytext=(0, 6), textcoords="offset points",
                        ha="center", fontsize=9.5,
                        color=bar.get_facecolor())

        # Difference annotation
        if len(vals) == 2:
            diff = vals[0] - vals[1]
            pct  = 100 * diff / vals[1]
            ax.annotate(f"+{diff:.1f} J  ({pct:.1f}%)",
                        xy=(0.5, max(vals) * 0.92),
                        xytext=(0, 0), textcoords="offset points",
                        ha="center", fontsize=8.5, color="#555555")

        ax.set_xticks(range(len(modes_list)))
        ax.set_xticklabels([m.upper() for m in modes_list])
        ax.set_ylabel("Energy per Epoch (J)")
        ax.set_ylim(0, max(vals) * 1.22)
        fig.tight_layout()
        fig.savefig(os.path.join(out_dir, "fig_energy_per_epoch.png"),
                    dpi=600, bbox_inches="tight", facecolor="white", edgecolor="none")
        plt.close(fig)
        print("  Saved fig_energy_per_epoch.png")

    # fig_node_power_dist removed — misleading for n=8 experiment

        # ── Summary table ─────────────────────────────────────────────────────────
    print("\n" + "="*60)
    print("  POWER CONSUMPTION SUMMARY")
    print("="*60)
    print(f"  Platform:          FiT-IoT A8 (OMAP3530)")
    print(f"  Nodes measured:    {len(oml_data)}")
    print(f"  Grand mean power:  {np.mean(all_powers):.3f}W ± {np.std(all_powers):.3f}W")
    print(f"  Voltage:           {ref_oml['voltage_v'].mean():.3f}V")
    print(f"  Current:           {ref_oml['current_a'].mean()*1000:.1f}mA")
    print()
    for mode, csv_df in results.items():
        avg_epoch_s = csv_df['total_latency_ms'].mean() / 1000
        if mode in phase_results and not phase_results[mode].empty:
            p = phase_results[mode]['total_power_w'].mean()
        else:
            p = np.mean(all_powers)
        e = p * avg_epoch_s
        print(f"  {mode.upper()} epoch energy:   {e:.2f}J  "
              f"(power={p:.3f}W × duration={avg_epoch_s:.1f}s)")
    print("="*60)
    print(f"\nAll figures saved to: {out_dir}")


# ── CLI ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="QBeacon Power Analysis")
    parser.add_argument('--oml-dir',  required=True, help='Directory containing a8_N.oml files')
    parser.add_argument('--n', type=int, default=8, help='Node count to look for in CSV filenames')
    parser.add_argument('--csv-dir',  required=True, help='Directory containing beacon metrics CSVs')
    parser.add_argument('--out-dir',  default='./power_figures', help='Output directory for figures')
    args = parser.parse_args()

    analyze(args.oml_dir, args.csv_dir, args.out_dir)