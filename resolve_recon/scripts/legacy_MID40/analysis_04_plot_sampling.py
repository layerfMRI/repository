#!/usr/bin/env python3
"""Summary figure of the RESOLVE sampling pattern decoded from the twix headers.

Panels
  A  k-space coverage: the 3 kx readout segments, sampled ky lines (R=3),
     GRAPPA reference block and 2D navigator
  B  acquisition order: what each slice gets in each TR (PC, REF, segment 0/1/2)
  C  timing within one shot: ky line vs time for imaging echo (TE1) and navigator (TE2)
  D  measured echo position inside each 240-sample ADC (locates kx = 0 per segment)

Usage: python3 -I analysis_04_plot_sampling.py <mdh_table.csv> <kx_profiles.npz> <out.png>
"""
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import ListedColormap
from matplotlib.patches import Rectangle

table, prof_npz, out_png = sys.argv[1:4]

# Reference palette (dataviz skill), categorical slots 1-3 for the 3 segments
SEG_COL = {0: "#2a78d6", 1: "#eb6834", 2: "#1baf7a"}
NAV_COL = "#0b0b0b"
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e4e3df"
plt.rcParams.update({"font.size": 9, "axes.edgecolor": INK2, "axes.labelcolor": INK,
                     "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False,
                     "axes.spines.right": False})

d = pd.read_csv(table)
fl = d["flags"].fillna("")
adc = d[d.samples == 240].copy()
afl = adc["flags"].fillna("")
adc["kind"] = np.select([afl.str.contains("PATREFSCAN"), afl.str.contains("PHASCOR")],
                        ["REF", "PC"], "IMG")

# Protocol numbers (from the twix MeasYaps of this measurement)
N_BASE, N_SEG, ES, TE1, TE2 = 156, 3, 0.32, 34.16, 63.3
# Segment kx extent, inferred from where kx=0 falls inside each ADC (panel D):
# outer segments have kx=0 at their edge, the centre one in its middle -> 50 % overlap
W = 2 * N_BASE / (N_SEG + 1)                 # 78 px
SEG_KX = {0: (-W, 0), 1: (-W / 2, W / 2), 2: (0, W)}

fig = plt.figure(figsize=(13, 9.5))
gs = fig.add_gridspec(2, 2, width_ratios=[1, 1.25], hspace=0.38, wspace=0.25)

# ---------------- A: k-space coverage ----------------
ax = fig.add_subplot(gs[0, 0])
img = adc[(adc.kind == "IMG") & (adc.Eco == 0)]
lines = np.sort(img.Lin.unique()) - N_BASE // 2
for p, (k0, k1) in SEG_KX.items():
    off = (p - 1) * 1.6  # small vertical offset so overlapping segments stay visible
    for ky in lines:
        ax.plot([k0 + 1, k1 - 1], [ky + off, ky + off], color=SEG_COL[p], lw=1.1,
                solid_capstyle="round", alpha=0.9)
    ax.text((k0 + k1) / 2, 84 + 7 * p, f"segment Phs={p}\nkx {k0:+.0f} … {k1:+.0f}",
            color=INK, ha="center", va="bottom", fontsize=8)
    ax.plot([k0, k1], [81 + 7 * p, 81 + 7 * p], color=SEG_COL[p], lw=4, solid_capstyle="round")
nav = adc[adc.Eco == 1]
nl = np.sort(nav[nav.kind == "IMG"].Lin.unique()) - N_BASE // 2
ax.add_patch(Rectangle((-W / 2, nl.min() - 1.5), W, nl.max() - nl.min() + 3, fill=False,
                       ec=NAV_COL, lw=1.6, ls="--"))
ax.text(W / 2 + 2, nl.max(), f"navigator\n{len(nl)} echoes, ky {nl.min()}…{nl.max()}\ncentral kx segment",
        fontsize=8, color=INK, va="top")
ref = adc[adc.kind == "REF"].Lin.unique() - N_BASE // 2
ax.add_patch(Rectangle((-W / 2, ref.min() - 0.5), W, ref.max() - ref.min() + 1,
                       color="#b9b8b2", alpha=0.35, lw=0, zorder=0))
ax.text(-W - 2, ref.min() + 2, f"GRAPPA ref\n{len(ref)} lines\n(central kx\nsegment only)",
        fontsize=8, color=INK2, ha="right", va="bottom")
ax.set_xlim(-W - 30, W + 45); ax.set_ylim(-82, 112)
ax.set_xlabel("kx (pixels, Δk = 1/FOV)"); ax.set_ylabel("ky line − 78")
ax.set_title("A  k-space coverage: 3 kx segments × 52 ky lines (R = 3)", loc="left", color=INK)
ax.grid(color=GRID, lw=0.5)

# ---------------- B: acquisition order ----------------
ax = fig.add_subplot(gs[0, 1])
t0 = adc.timestamp_ms.min()
first = adc.sort_values("timestamp_ms").groupby(["kind", "Eco", "Sli", "Phs", "Lin"]).head(10**6)
shot = adc[(adc.Eco == 0) & ((adc.Seg == 0) | (adc.kind == "REF"))].sort_values("timestamp_ms")
shot = shot.groupby(((shot.timestamp_ms.diff().fillna(99) > 5)).cumsum()).first()
shot["TR"] = ((shot.timestamp_ms - t0) // 2540).astype(int)
shot["slot"] = shot.groupby("TR").cumcount()
code = {"PC": 0, "REF": 1}
M = np.full((shot.TR.max() + 1, 26), np.nan)
for _, r in shot.iterrows():
    M[r.TR, r.slot] = code.get(r.kind, 2 + r.Phs)
cmap = ListedColormap(["#d8d7d2", "#9c9b95", SEG_COL[0], SEG_COL[1], SEG_COL[2]])
ax.imshow(M, cmap=cmap, vmin=-0.5, vmax=4.5, aspect="auto")
for tr in range(M.shape[0]):
    for s in range(26):
        v = M[tr, s]
        ax.text(s, tr, {0: "", 1: "", 2: "0", 3: "1", 4: "2"}[int(v)], ha="center", va="center",
                fontsize=7, color="white")
ax.set_yticks(range(M.shape[0]))
ax.set_yticklabels(["TR1  phase corr.", "TR2  GRAPPA ref", "TR3  segment 0", "TR4  segment 1",
                    "TR5  segment 2", "TR6  reacquired", "TR7  reacquired"])
ax.set_xticks(range(0, 26, 5))
ax.set_xlabel("slice, in acquisition order within TR (interleaved, ~97.5 ms each)")
ax.set_title("B  Acquisition order (number = kx segment Phs)", loc="left", color=INK)
for s in ax.spines.values():
    s.set_visible(False)
ax.tick_params(length=0)
ax.set_xticks(np.arange(-0.5, 26, 1), minor=True); ax.set_yticks(np.arange(-0.5, 7, 1), minor=True)
ax.grid(which="minor", color="white", lw=2); ax.grid(which="major", visible=False)

# ---------------- C: timing within one shot ----------------
ax = fig.add_subplot(gs[1, 0])
one = adc[(adc.kind == "IMG") & (adc.Sli == 0) & (adc.Phs == 1)].drop_duplicates(["Eco", "Seg"])
for eco, te, lab, col in [(0, TE1, "imaging echo train (TE1)", SEG_COL[1]),
                          (1, TE2, "navigator echo train (TE2)", NAV_COL)]:
    x = one[one.Eco == eco].sort_values("Seg")
    # echo index -> time: the ky-centre echo (Lin 78, Seg 26) sits at TE
    t = te + (x.Seg.values - 26) * ES
    ax.plot(t, x.Lin.values - 78, "o-", ms=3, lw=1, color=col)
    ax.text(t[-1] + 0.8, x.Lin.values[-1] - 78, lab, fontsize=8, color=INK, va="center")
ax.axvline(TE1, color=GRID, lw=1); ax.axvline(TE2, color=GRID, lw=1)
ax.text(TE1, -82, "TE1 34.2 ms", ha="center", fontsize=8, color=INK2)
ax.text(TE2, -82, "TE2 63.3 ms", ha="center", fontsize=8, color=INK2)
ax.set_ylim(-88, 82); ax.set_xlim(20, 92)
ax.set_xlabel("time after excitation (ms), echo spacing 0.32 ms")
ax.set_ylabel("ky line − 78")
ax.set_title("C  One shot: linear ky order, ky = 0 at echo 26 in both trains", loc="left", color=INK)
ax.grid(color=GRID, lw=0.5)

# ---------------- D: echo position inside the ADC ----------------
ax = fig.add_subplot(gs[1, 1])
P = np.load(prof_npz)
for p in range(3):
    v = P[f"IMG_eco0_phs{p}"]
    ax.plot(v / v.max(), color=SEG_COL[p], lw=2)
    i = int(np.argmax(v))
    ax.text(i, 1.04, f"Phs={p}\nsample {i}", ha="center", fontsize=8, color=INK)
v = P["IMG_eco1_phs1"]
ax.plot(v / v.max(), color=NAV_COL, lw=1.5, ls="--")
ax.text(150, 0.55, "navigator (all Phs)\npeak ≈ sample 115", fontsize=8, color=INK)
v = P["PC_eco1_phs0"] / P["IMG_eco1_phs1"].max()
ax.plot(v, color="#9c9b95", lw=1.2)
ax.text(150, 0.14, "phase-corr. navigator:\nno echo (noise level)", fontsize=8, color=INK2)
ax.set_xlim(-5, 245); ax.set_ylim(0, 1.2)
ax.set_xlabel("ADC sample (240 per readout, 1.1 µs dwell, ramp-sampled sine lobe)")
ax.set_ylabel("RSS magnitude at ky = 0 (normalised)")
ax.set_title("D  Where kx = 0 falls in each segment's ADC", loc="left", color=INK)
ax.grid(color=GRID, lw=0.5)

fig.suptitle("RESOLVE readout-segmented EPI, sampling decoded from meas_MID00040 (twix MDH + raw ADC)",
             x=0.01, ha="left", fontsize=11, color=INK)
fig.savefig(out_png, dpi=130, bbox_inches="tight", facecolor="#fcfcfb")
print("saved", out_png)
