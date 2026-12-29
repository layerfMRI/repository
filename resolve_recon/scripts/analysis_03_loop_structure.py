#!/usr/bin/env python3
"""Explode the loop structure of a RESOLVE twix file (MID233/246).

Decoding from the scan headers (analysis_02):
  NOISEADJSCAN 576 samples     noise-adjust scan (pure noise)
  NOISEADJSCAN 1024 samples    RxNorm receiver-normalisation calibrations (contain signal)
  PHASCOR, Eco 0 / Eco 1       per slice: non-blipped imaging (36) / navigator (22) echo trains
  PATREFSCAN                   per slice: 36 GRAPPA reference lines (Lin 36-71), central kx
  Rep 0..3                     diffusion volumes; ICE para[6]-16384 = b, para[7] = direction
  Phs 0..3                     readout segment (Phs 2 = central kx; 5th segment skipped by
                               readout partial Fourier 7/8)
  Eco 0 / Eco 1                imaging echo train (36 echoes, Lin 0..105 step 3) / 2D navigator
                               (22 echoes, Lin 21..84 step 3, central kx)
  Sli                          slice in acquisition order (interleaved) -> sorted spatially here
  repeated (Rep, Phs, Sli)     reacquisitions, acquired after the regular loop

Outputs (<outdir>): shot_order.csv (one row per imaging shot), loop_structure.png
Usage: python3 -I analysis_03_loop_structure.py <mdh_table.csv> <outdir> <label>
"""
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

table, outdir, label = sys.argv[1:4]
d = pd.read_csv(table)
d["fl"] = d["flags"].fillna("")
d = d[d.samples > 0].copy()
d["kind"] = np.select(
    [d.fl.str.contains("NOISEADJ"), d.fl.str.contains("PATREFSCAN"), d.fl.str.contains("PHASCOR"),
     d.fl.str.contains("RTFEEDBACK") & (d.Eco == 1)], ["NOISE", "REF", "PC", "NAV"], "IMG")
t0 = d.timestamp_ms.min()
d["t_s"] = (d.timestamp_ms - t0) / 1000
ice = d.ice_para.str.split(" ", expand=True)
d["b"] = ice[6].astype(int) - 16384
d["dir"] = ice[7].astype(int)

# spatial slice order (projection of slice centres on the stack direction)
pos = d.groupby("Sli")[["slice_x", "slice_y", "slice_z"]].first()
ax_ = pos.values[pos.slice_z.values.argmax()] - pos.values[pos.slice_z.values.argmin()]
proj = pos.values @ (ax_ / np.linalg.norm(ax_))
spatial = pd.Series(np.argsort(np.argsort(proj)), index=pos.index)      # 0 = most inferior

im = d[d.kind == "IMG"].sort_values("idx")
sh = im[im.Seg == 0][["idx", "t_s", "Rep", "Phs", "Sli", "b", "dir"]].copy()
sh["slice_spatial"] = sh.Sli.map(spatial)
sh["copy"] = sh.groupby(["Rep", "Phs", "Sli"]).cumcount()
sh["reacquired"] = sh["copy"] > 0
sh.to_csv(f"{outdir}/shot_order.csv", index=False)
n_sl = d.Sli.nunique()
vt = sh.groupby("Rep").agg(b=("b", "first"), dir=("dir", "first"))
print(f"{label}: {n_sl} slices, volumes:", ", ".join(
    f"Rep{r}=b{int(v.b)}" + (f"/dir{int(v.dir) + 1}" if v.b else "") for r, v in vt.iterrows()))
print(f"imaging shots {len(sh)}: regular {int((~sh.reacquired).sum())}, reacquired "
      f"{int(sh.reacquired.sum())} ({sh.reacquired.mean() * 100:.0f} %), max copies "
      f"{sh.groupby(['Rep', 'Phs', 'Sli']).size().max()}")
print("reacquisitions per volume x segment:\n",
      sh[sh.reacquired].groupby(["Rep", "Phs"]).size().unstack(fill_value=0).to_string())
for k in ("NOISE", "PC", "REF"):
    x = d[d.kind == k]
    print(f"{k:5s} {len(x):5d} readouts, t = {x.t_s.min():.2f}-{x.t_s.max():.2f} s")

# ---------------------------------------------------------------- figure
SEG = {0: "#2a78d6", 1: "#eb6834", 2: "#1baf7a", 3: "#eda100"}
SEGLAB = {0: "segment −2 (Phs 0)", 1: "segment −1 (Phs 1)", 2: "central (Phs 2)",
          3: "segment +1 (Phs 3)"}
fig = plt.figure(figsize=(14, 10))
gs = fig.add_gridspec(2, 2, height_ratios=[1.25, 1], hspace=0.42, wspace=0.18)

# A: every shot in time
ax = fig.add_subplot(gs[0, :])
for p in sorted(sh.Phs.unique()):
    s = sh[(sh.Phs == p) & ~sh.reacquired]
    ax.scatter(s.t_s, s.slice_spatial, s=9, color=SEG[p], label=SEGLAB[p], lw=0)
    s = sh[(sh.Phs == p) & sh.reacquired]
    ax.scatter(s.t_s, s.slice_spatial, s=34, facecolor="none", edgecolor=SEG[p], lw=1.4)
ax.scatter([], [], s=34, facecolor="none", edgecolor="#555", lw=1.4, label="reacquired shot")
reg = sh[~sh.reacquired]
for r in sorted(sh.Rep.unique()):
    tt = reg[reg.Rep == r].t_s
    ax.axvspan(tt.min() - 0.05, tt.max() + 0.05, color="#f2f2f2" if r % 2 else "#e6e6e6", zorder=0)
    v = vt.loc[r]
    ax.text(tt.mean(), n_sl + 0.6, f"vol {r}: b {int(v.b)}" + (f", dir {int(v.dir) + 1}" if v.b else ""),
            ha="center", fontsize=9)
ra = sh[sh.reacquired].t_s
ax.axvspan(reg.t_s.max() + 0.1, sh.t_s.max() + 0.1, color="#fbe3d6", zorder=0)
ax.text((reg.t_s.max() + sh.t_s.max()) / 2, n_sl + 0.6, "reacquisitions", ha="center", fontsize=9)
pcref = d[d.kind.isin(["PC", "REF"])].t_s
ax.axvspan(pcref.min(), pcref.max(), color="#dcefe6", zorder=0)
ax.text(pcref.mean(), n_sl + 0.6, "PC + GRAPPA ref", ha="center", fontsize=9)
ax.set_ylim(-1, n_sl + 2.2)
ax.set_xlabel("time (s)", labelpad=2)
ax.set_ylabel("slice (spatial, 0 = inferior)")
ax.set_title(f"A  {label}: every imaging shot (one per slice per TR); each TR = one segment of one "
             "volume, segment changes every TR", loc="left", fontsize=10)
ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=5, fontsize=8, frameon=False)
for s_ in ("top", "right"):
    ax.spines[s_].set_visible(False)

# B: k-space coverage of the segments
ax = fig.add_subplot(gs[1, 0])
W, STEP = 36, 27
for p in range(5):
    x0 = (p - 2) * STEP - W / 2
    acq = p in SEG
    ax.add_patch(plt.Rectangle((x0, -54 + (p % 2) * 2), W, 108, facecolor=SEG[p] if acq else "none",
                               alpha=0.35 if acq else 1, edgecolor=SEG.get(p, "#999"),
                               ls="-" if acq else "--", lw=1.2))
    ax.text(x0 + W / 2, 58, SEGLAB[p].split(" (")[0] if acq else "segment +2\nnot acquired\n(RO PF 7/8)",
            ha="center", va="bottom", fontsize=8)
ax.add_patch(plt.Rectangle((-W / 2, -33), W, 66, facecolor="none", edgecolor="#333", lw=1.6, ls=":"))
ax.text(0, -40, "navigator\n(Eco 1)", ha="center", va="top", fontsize=8)
ax.set_xlim(-80, 80)
ax.set_ylim(-60, 80)
ax.set_xlabel("kx (pixels, 144 = full)")
ax.set_ylabel("ky (lines, 108 = full)")
ax.set_title("B  Segments: 36 px wide, 27 px step (9 px overlap)", loc="left", fontsize=10)
for s_ in ("top", "right"):
    ax.spines[s_].set_visible(False)

# C: one shot, echo by echo
ax = fig.add_subplot(gs[1, 1])
r0 = sh[~sh.reacquired].iloc[len(sh) // 3]
g = d[(d.Sli == r0.Sli) & (d.Rep == r0.Rep) & (d.Phs == r0.Phs) & d.kind.isin(["IMG", "NAV"])]
g = g[(g.idx >= r0.idx) & (g.idx < r0.idx + 200)].sort_values("idx").iloc[:58]
e = np.arange(len(g))
isnav = (g.kind == "NAV").values
ky = g.Lin.values - 54
ax.plot(e, ky, color="#cccccc", lw=0.8, zorder=1)
ax.scatter(e[~isnav], ky[~isnav], s=14, color="#2a78d6", label="imaging echoes (Eco 0), TE 44 ms")
ax.scatter(e[isnav], ky[isnav], s=14, color="#555555", label="navigator echoes (Eco 1), TE 68 ms")
ax.axhline(0, color="#444", lw=0.8, ls=":")
ax.set_xlabel("echo index within the shot (echo spacing 0.32 ms)")
ax.set_ylabel("ky line (0 = centre)")
ax.legend(frameon=False, fontsize=8, loc="upper left")
ax.set_title("C  One shot: 36 imaging echoes (R = 3), then 22 navigator echoes", loc="left",
             fontsize=10)
for s_ in ("top", "right"):
    ax.spines[s_].set_visible(False)
fig.savefig(f"{outdir}/loop_structure.png", dpi=150, bbox_inches="tight")
print("saved", f"{outdir}/loop_structure.png")
