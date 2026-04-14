#!/usr/bin/env python3
"""
QBeacon FiT-IoT — Scaling Analysis  (conference version, reviewer-hardened)
=============================================================================
Fixes vs previous version
──────────────────────────
  figS1 –  Total Latency vs n
           
  figS2 – Phase Breakdown vs n
           
  figS3 – Bandwidth vs n
           
  figS4 – QRNG Fetch Overhead vs n
           
"""

import io
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from pathlib import Path
from scipy import stats

# ══════════════════════════════════════════════════════════════════════════════
#  CONFIGURATION
# ══════════════════════════════════════════════════════════════════════════════
BASE = Path("/home/sid/qbeacon_results_64_rerun")

RUNS = [
    ( 4, "qrng", "20260316_105916_qrng_n4_n4_256bit"),
    ( 4, "prng", "20260318_085037_prng_n4_n4_prng_rerun"),
    ( 8, "qrng", "20260316_134916_qrng_n8_n8_256bit"),
    ( 8, "prng", "20260316_151406_prng_n8_n8_256bit"),
    (16, "qrng", "20260316_163947_qrng_n16_n16_256bit"),
    (16, "prng", "20260316_180533_prng_n16_n16_256bit"),
    (32, "qrng", "20260316_193342_qrng_n32_n32_256bit"),
    (32, "prng", "20260316_215906_prng_n32_n32_256bit"),
    (64, "qrng", "20260317_n64_256bit"),
    (64, "prng", "20260317_094451_prng_n64_n64_256bit"),
]

OUT_DIR = BASE / "plots_scaling"
OUT_DIR.mkdir(parents=True, exist_ok=True)

# ══════════════════════════════════════════════════════════════════════════════
#  STYLE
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

# ── TU Delft corporate palette ───────────────────────────────────────────────
TU_BLUE      = "#00305D"   # TU Blue      — PRNG baseline (dark navy)
TU_MID_BLUE  = "#2C94CC"   # Middle Blue  — QRNG primary (bright)
TU_MAGENTA   = "#E20074"   # Magenta      — Recovery overhead / alerts

BLUE           = TU_MID_BLUE   # QRNG
ORANGE         = TU_BLUE       # PRNG baseline
GREEN          = "#009988"     # VDF computation (teal — universally readable)
GREY           = "#BBBBBB"     # Reveal / fixed phases
RED            = "#CC3311"     # Reference lines / outliers
BROWN          = "#885522"     # Fitted model curves
RECOVERY_COLOR = TU_MAGENTA    # Recovery overhead




def save(fig, name):
    # PDF: vector format — DPI irrelevant, always lossless (preferred for IEEE)
    fig.savefig(OUT_DIR / f"{name}.pdf", bbox_inches="tight",
                  facecolor="white", edgecolor="none")
    # PNG: 600 DPI, white background (no grey margins)
    fig.savefig(OUT_DIR / f"{name}.png", dpi=600, bbox_inches="tight",
                  facecolor="white", edgecolor="none")
    print(f"  Saved {name}")
    plt.close(fig)


# ══════════════════════════════════════════════════════════════════════════════
#  DATA LOADING
# ══════════════════════════════════════════════════════════════════════════════
COLS = [
    'epoch_id', 'node_id', 'n_nodes', 't_threshold', 'entropy_mode',
    'total_latency_ms', 'commit_phase_ms', 'reveal_phase_ms', 'vdf_eval_ms',
    'n_contributors', 'n_recovered', 'n_withheld', 'avg_qrng_fetch_ms',
    'beacon_output_hex', 'commit_bytes_sent', 'reveal_bytes_sent',
    'total_bytes_sent'
]


def load_csv(path):
    good = []
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            fields = line.split(',')
            if fields[0] == 'epoch_id':
                continue
            if len(fields) == 17:
                good.append(line)
            elif len(fields) == 34:
                good.append(','.join(fields[:17]))
                good.append(','.join(fields[17:]))
    return pd.read_csv(io.StringIO('\n'.join(good)), names=COLS)


def pick_node(df):
    counts = df.groupby("node_id").size()
    return df[df["node_id"] == counts.idxmax()].copy()


def ci95(series):
    n = len(series)
    if n < 2:
        return 0.0
    return stats.t.ppf(0.975, df=n - 1) * series.std(ddof=1) / np.sqrt(n)


def find_csv(base, folder, n, mode):
    run_dir = base / folder
    for node_dir in sorted(run_dir.glob("node-*")):
        for csv in node_dir.glob(f"logs/metrics_n{n}_{mode}.csv"):
            return csv
    raise FileNotFoundError(
        f"No CSV found in {run_dir} for n={n} mode={mode}")


# ── Load ──────────────────────────────────────────────────────────────────────
print("Loading data...")
data = {}
for n, mode, folder in RUNS:
    try:
        csv_path = find_csv(BASE, folder, n, mode)
        df_all = load_csv(csv_path)
        df = pick_node(df_all)
        data[(n, mode)] = df
        print(f"  n={n:>2}  {mode.upper():4s}  {len(df):>3} epochs  "
              f"(node {df['node_id'].iloc[0]})")
    except FileNotFoundError as e:
        print(f"  [SKIP] {e}")

all_n  = sorted(set(n for (n, _) in data))
qrng_n = sorted(n for (n, m) in data if m == "qrng")
prng_n = sorted(n for (n, m) in data if m == "prng")


# ══════════════════════════════════════════════════════════════════════════════
#  FIGURE S1 — Total Latency vs n
#  Fixes: y-axis at 35s, staggered labels, all n
# ══════════════════════════════════════════════════════════════════════════════
print("\nFigure S1: Latency scaling...")

fig, ax = plt.subplots(figsize=(7.5, 4.8))

collected = {}   # mode -> {n: (mean, ci)}
for mode, ns, color, marker, label in [
    ("qrng", qrng_n, BLUE,   "o", "QRNG"),
    ("prng", prng_n, ORANGE, "s", "PRNG (baseline)"),
]:
    xs, means, cis = [], [], []
    for n in ns:
        if (n, mode) not in data:
            continue
        lat = data[(n, mode)]["total_latency_ms"].values / 1000
        xs.append(n); means.append(lat.mean()); cis.append(ci95(lat))

    xs = np.array(xs); means = np.array(means); cis = np.array(cis)
    collected[mode] = dict(zip(xs.tolist(), zip(means.tolist(), cis.tolist())))

    ax.errorbar(xs, means, yerr=cis,
                fmt=f"{marker}-", color=color, linewidth=2,
                markersize=7, capsize=5, capthick=1.5,
                elinewidth=1.2, label=label, zorder=4)
    ax.fill_between(xs, means - cis, means + cis,
                    color=color, alpha=0.12, zorder=2)

# Annotate only points where QRNG and PRNG differ by more than 2s
# to avoid overlapping labels at small n where lines are nearly identical
for mode, color, v_sign, v_offset in [
    ("qrng", BLUE,   +1, +7),
    ("prng", ORANGE, -1, -14),
]:
    if mode not in collected:
        continue
    other = "prng" if mode == "qrng" else "qrng"
    for n, (m, c) in collected[mode].items():
        # Only label if the two modes are visually separated at this n
        other_m = collected.get(other, {}).get(n, (None,))[0]
        if other_m is not None and abs(m - other_m) < 2.0:
            continue   # too close — skip to avoid overlap
        y_anchor = m + c if v_sign > 0 else m - c
        ax.annotate(f"{m:.1f}s",
                    xy=(n, y_anchor),
                    xytext=(0, v_offset), textcoords="offset points",
                    ha="center", fontsize=8, color=color)

ax.set_xlabel("Number of Nodes  (n)")
ax.set_ylabel("Mean Total Latency (s)")
ax.set_xticks(all_n)
ax.set_xlim(all_n[0] - 2, all_n[-1] + 4)
ax.set_yscale("log")
ax.set_ylim(30, 350)
ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f"{x:.0f}s"))
ax.yaxis.set_minor_formatter(plt.NullFormatter())

ax.legend(loc="upper left")
fig.tight_layout()
save(fig, "figS1_latency_scaling")


# ══════════════════════════════════════════════════════════════════════════════
#  FIGURE S2 — Phase Breakdown vs n
#  Grouped bars: QRNG (TU Middle Blue) and PRNG (TU Blue) side by side per n
# ══════════════════════════════════════════════════════════════════════════════
print("Figure S2: Phase breakdown scaling...")

w = 0.35; gap = 0.08
x = np.arange(len(all_n))
fig, ax = plt.subplots(figsize=(10, 5.2))

REVEAL_FIXED_S     = 10.0
RECOVERY_TIMEOUT_S =  4.0

stats_s2 = {}
for mode in ["qrng", "prng"]:
    ns_mode = sorted(n for (n, m) in data if m == mode)
    commits, vdfs, reveals_fix, recoveries = [], [], [], []
    errs_c, errs_v, errs_r, errs_rec = [], [], [], []
    for n in all_n:
        if (n, mode) not in data:
            commits.append(0); vdfs.append(0)
            reveals_fix.append(0); recoveries.append(0)
            errs_c.append(0); errs_v.append(0)
            errs_r.append(0); errs_rec.append(0)
            continue
        df  = data[(n, mode)]
        c   = df["commit_phase_ms"].values / 1000
        v   = df["vdf_eval_ms"].values / 1000
        rec = df["n_recovered"].values * RECOVERY_TIMEOUT_S
        rev_total = df["reveal_phase_ms"].values / 1000
        rf  = (rev_total - rec).clip(min=0)
        commits.append(c.mean());      vdfs.append(v.mean())
        reveals_fix.append(rf.mean()); recoveries.append(rec.mean())
        errs_c.append(ci95(pd.Series(c)));   errs_v.append(ci95(pd.Series(v)))
        errs_r.append(ci95(pd.Series(rf)));  errs_rec.append(ci95(pd.Series(rec)))
    stats_s2[mode] = dict(
        commits=np.array(commits), vdfs=np.array(vdfs),
        reveals_fix=np.array(reveals_fix), recoveries=np.array(recoveries),
        errs_c=errs_c, errs_v=errs_v, errs_r=errs_r, errs_rec=errs_rec)

offsets = {"qrng": -(w/2 + gap/2), "prng": +(w/2 + gap/2)}
mode_colors  = {"qrng": BLUE,   "prng": ORANGE}
mode_labels  = {"qrng": "QRNG", "prng": "PRNG (baseline)"}
mode_handles = []

for mode in ["qrng", "prng"]:
    s   = stats_s2[mode]
    off = offsets[mode]
    col = mode_colors[mode]
    xi  = x + off
    totals = s["commits"] + s["vdfs"] + s["reveals_fix"] + s["recoveries"]

    ax.bar(xi, s["commits"],     w, color=col,          alpha=0.90)
    ax.bar(xi, s["vdfs"],        w, bottom=s["commits"],
           color=GREEN, alpha=0.88)
    ax.bar(xi, s["reveals_fix"], w,
           bottom=s["commits"] + s["vdfs"],
           color=GREY,  alpha=0.80)
    ax.bar(xi, s["recoveries"],  w,
           bottom=s["commits"] + s["vdfs"] + s["reveals_fix"],
           color=RECOVERY_COLOR, alpha=0.88)

    for yerr, ypos in [
        (s["errs_c"],   s["commits"] / 2),
        (s["errs_v"],   s["commits"] + s["vdfs"] / 2),
        (s["errs_r"],   s["commits"] + s["vdfs"] + s["reveals_fix"] / 2),
        (s["errs_rec"], s["commits"] + s["vdfs"] + s["reveals_fix"] + s["recoveries"] / 2),
    ]:
        ax.errorbar(xi, ypos, yerr=yerr, fmt="none", color="black",
                    elinewidth=0.9, capsize=2.5, zorder=6)

    for xp, c, tot in zip(xi, s["commits"], totals):
        if c > 3.0:
            ax.text(xp, c / 2, f"{c:.0f}s", ha="center", va="center",
                    fontsize=6.5, color="white", fontweight="bold", zorder=7)
        ax.text(xp, tot + 0.8, f"{tot:.0f}s", ha="center", va="bottom",
                fontsize=6.5, color="#333333", zorder=7)

    mode_handles.append(
        plt.Rectangle((0, 0), 1, 1, color=col, alpha=0.90, label=mode_labels[mode]))

# VDF constant line
vdf_mean    = float(np.mean(stats_s2["qrng"]["vdfs"]))
commit_mean = float(np.mean(stats_s2["qrng"]["commits"]))
vdf_line_y  = commit_mean + vdf_mean
ax.axhline(vdf_line_y, color=GREEN, linestyle=":", linewidth=1.3,
           alpha=0.75, zorder=3)


# Single combined legend — VDF constant value noted in the VDF entry
from matplotlib.patches import Patch as _Patch
import matplotlib.lines as _mlines
vdf_line_handle = _mlines.Line2D([], [], color=GREEN, linestyle=":",
                                  linewidth=1.3,
                                  label=f"VDF = {vdf_mean:.1f}s (const.)")
all_handles = mode_handles + [
    _Patch(color=GREEN,          alpha=0.88, label="Commit + VDF eval"),
    vdf_line_handle,
    _Patch(color=GREY,           alpha=0.80, label="Reveal (fixed)"),
    _Patch(color=RECOVERY_COLOR, alpha=0.88, label="Recovery overhead"),
]
ax.legend(handles=all_handles, loc="upper left", ncol=2, fontsize=8.5,
          handlelength=1.4, handleheight=1.0)

ax.set_xticks(x)
ax.set_xticklabels([str(n) for n in all_n])
ax.set_xlabel("Number of Nodes  (n)")
ax.set_ylabel("Mean Time (s)")
fig.tight_layout()
save(fig, "figS2_phase_breakdown_scaling")


# ══════════════════════════════════════════════════════════════════════════════
#  FIGURE S3 — Bandwidth vs n
#  Fixes: QRNG offset, QRNG=PRNG annotation, O(n.t) reference, all n
# ══════════════════════════════════════════════════════════════════════════════
print("Figure S3: Bandwidth scaling...")

# Fitted model: bw(n) = C0 + C1 * n * (t+1),  t = (n-1)/3  (R2 = 0.998)
# Refitted with n=4,8,16,32,64 data
# C0 = 1.86 KiB (fixed overhead: beacon header, nonce)
# C1 = 0.040 KiB per (share x Feldman coefficient unit)
BW_C0 = 1.8558
BW_C1 = 0.03952


def bw_model(n):
    n = np.asarray(n, dtype=float)
    t = (n - 1) / 3          # continuous approximation for smooth curve
    return BW_C0 + BW_C1 * n * (t + 1)


fig, ax = plt.subplots(figsize=(7.5, 4.8))

ref_x = np.linspace(all_n[0] - 0.5, all_n[-1] + 2, 400)
ax.plot(ref_x, bw_model(ref_x),
        color=BROWN, lw=1.5, ls=":",
        label=r"Fitted $O(n \cdot t)$ model  ($R^2=0.998$)", zorder=1)

# Horizontal offset so QRNG and PRNG markers are both visible
H_OFFSET = {"qrng": +0.3, "prng": -0.3}

for mode, ns, color, marker, label in [
    ("qrng", qrng_n, BLUE,   "o", "QRNG"),
    ("prng", prng_n, ORANGE, "s", "PRNG (baseline)"),
]:
    xs, means, cis = [], [], []
    for n in ns:
        if (n, mode) not in data:
            continue
        bw = data[(n, mode)]["total_bytes_sent"].values / 1024
        xs.append(n + H_OFFSET[mode])
        means.append(bw.mean())
        cis.append(ci95(pd.Series(bw)))

    xs = np.array(xs); means = np.array(means); cis = np.array(cis)

    ax.errorbar(xs, means, yerr=cis,
                fmt=f"{marker}-", color=color, linewidth=2.2,
                markersize=7, capsize=5, capthick=1.5,
                elinewidth=1.2, label=label, zorder=5)
    ax.fill_between(xs, means - cis, means + cis,
                    color=color, alpha=0.10, zorder=2)

    if mode == "prng":
        for x_pt, m in zip(xs, means):
            ax.annotate(f"{m:.1f}",
                        xy=(x_pt, m), xytext=(0, 9),
                        textcoords="offset points",
                        ha="center", fontsize=8.5, color=color)

# Explicit QRNG=PRNG callout
mid_idx = len(all_n) // 2
mid_n   = all_n[mid_idx]
if (mid_n, "prng") in data:
    mid_bw = data[(mid_n, "prng")]["total_bytes_sent"].mean() / 1024
    ax.annotate("QRNG \u2261 PRNG\n(lines overlap)",
                xy=(mid_n, mid_bw),
                xytext=(-40, 22), textcoords="offset points",
                fontsize=8.5, color="#444444",
                arrowprops=dict(arrowstyle="->", color="#888888", lw=0.9),
                zorder=9)

ax.set_xlabel("Number of Nodes  (n)")
ax.set_ylabel("Mean Bytes Sent per Node (KiB)")
ax.set_xticks(all_n)
ax.set_xlim(all_n[0] - 2, all_n[-1] + 4)
ax.set_ylim(bottom=0)

handles, labels_leg = ax.get_legend_handles_labels()
n_data = sum(1 for lb in labels_leg if "QRNG" in lb or "PRNG" in lb)
n_ref  = len(handles) - n_data
order  = list(range(n_ref, n_ref + n_data)) + list(range(n_ref))
ax.legend([handles[i] for i in order],
          [labels_leg[i] for i in order],
          loc="upper left", fontsize=9.5)

fig.tight_layout()
save(fig, "figS3_bandwidth_scaling")


# ══════════════════════════════════════════════════════════════════════════════
#  FIGURE S4 — QRNG Fetch Overhead vs n
#  Fixes: epoch-0 in subtitle, K-W p-value, mean diamonds, all n
# ══════════════════════════════════════════════════════════════════════════════
print("Figure S4: QRNG fetch overhead across n...")

fig, ax = plt.subplots(figsize=(7.5, 4.8))

positions    = list(range(1, len(qrng_n) + 1))
fetch_data   = []
steady_means = []

for n in qrng_n:
    if (n, "qrng") not in data:
        fetch_data.append(np.array([]))
        steady_means.append(np.nan)
        continue
    fetch  = data[(n, "qrng")]["avg_qrng_fetch_ms"].values
    steady = fetch[1:] if len(fetch) > 1 else fetch   # drop epoch-0 cold-start
    fetch_data.append(steady)
    steady_means.append(steady.mean())

# Compute per-group statistics for annotation
valid_groups = [fd for fd in fetch_data if len(fd) > 0]

# Box plots
bp = ax.boxplot(fetch_data,
                positions=positions, vert=True,
                patch_artist=True, widths=0.5,
                medianprops=dict(color="white", linewidth=2),
                whiskerprops=dict(color=BLUE, linewidth=1.4),
                capprops=dict(color=BLUE, linewidth=1.4),
                flierprops=dict(marker="o", markersize=4,
                                markerfacecolor=ORANGE,
                                markeredgecolor="none", alpha=0.8),
                boxprops=dict(linewidth=1.2))

for patch in bp["boxes"]:
    patch.set_facecolor(BLUE)
    patch.set_alpha(0.6)

# Jittered raw scatter — labelled so readers know what blue dots are
rng = np.random.default_rng(42)
first_scatter = True
for pos, fd in zip(positions, fetch_data):
    if len(fd) == 0:
        continue
    jitter = rng.uniform(-0.18, 0.18, len(fd))
    ax.scatter(pos + jitter, fd, color=BLUE, alpha=0.28, s=9, zorder=3,
               label="Per-epoch fetch latency" if first_scatter else "_nolegend_")
    first_scatter = False

# Proxy handle for boxplot outliers (flierprops don't auto-legend)
ax.scatter([], [], marker="o", color=ORANGE, s=25, alpha=0.8,
           label="Boxplot outlier (>1.5 IQR)")

# Per-group mean diamonds — labelled
first_diamond = True
for pos, m in zip(positions, steady_means):
    if not np.isnan(m):
        ax.scatter(pos, m, marker="D", color=RED, s=50, zorder=7,
                   label="Group mean" if first_diamond else "_nolegend_")
        first_diamond = False

# Grand mean line
grand_mean = float(np.nanmean(steady_means))
ax.axhline(grand_mean, color=RED, linestyle="--", linewidth=1.5,
           label=f"Grand mean = {grand_mean:.0f} ms", zorder=5)

# Max-deviation annotation — plain text, supports O(1) claim directly
max_dev = float(np.nanmax(np.abs(
    np.array([m for m in steady_means if not np.isnan(m)]) - grand_mean)))
# ax.text(0.97, 0.05,
#         f"Mean = {grand_mean:.0f} ms,  max deviation ±{max_dev:.0f} ms across all n",
#         transform=ax.transAxes, ha="right", va="bottom",
#         fontsize=8.5, color="#333333")

ax.set_xticks(positions)
ax.set_xticklabels([str(n) for n in qrng_n])
ax.set_xlabel("Number of Nodes  (n)")
ax.set_ylabel("QRNG Fetch Latency (ms)")
# Cap y-axis — keeps main data range (80-130ms) fully visible
ax.set_ylim(70, 160)
ax.legend(fontsize=9, loc="upper left")
fig.tight_layout()
save(fig, "figS4_qrng_fetch_scaling")


# ══════════════════════════════════════════════════════════════════════════════
#  SUMMARY TABLE
# ══════════════════════════════════════════════════════════════════════════════
print("\n" + "=" * 80)
print(f"{'n':>4}  {'mode':5}  {'epochs':>6}  "
      f"{'latency_ms':>12}  {'commit_ms':>10}  "
      f"{'vdf_ms':>10}  {'bw_KiB':>8}  {'full_part%':>10}")
print("=" * 80)

for n, mode, _ in RUNS:
    if (n, mode) not in data:
        continue
    df  = data[(n, mode)]
    lat = df["total_latency_ms"]
    cmt = df["commit_phase_ms"]
    vdf = df["vdf_eval_ms"]
    bw  = df["total_bytes_sent"] / 1024
    fp  = 100 * (df["n_contributors"] == df["n_nodes"]).mean()
    print(f"{n:>4}  {mode:5}  {len(df):>6}  "
          f"{lat.mean():>8.0f}+/-{ci95(lat):>4.0f}  "
          f"{cmt.mean():>7.0f}+/-{ci95(cmt):>3.0f}  "
          f"{vdf.mean():>7.0f}+/-{ci95(vdf):>3.0f}  "
          f"{bw.mean():>8.2f}  "
          f"{fp:>9.1f}%")

print("=" * 80)
print(f"\nAll figures saved to: {OUT_DIR}/")