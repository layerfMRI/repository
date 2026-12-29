#!/usr/bin/env python3
"""Figures for analysis_07 (navigator-correction comparison, MID233).
  fig_methods.png       one b1000 volume: methods side by side (whole slice + zoom), best shots, zf
  fig_choices.png       trace b1000 for previous / ours_zf / porter x shot choice x partial Fourier
  fig_phase.png         phase of all volumes for previous / ours_zf / porter
  metrics.csv           overlap agreement and background level per method and choice (all slices)
Usage: python3 -I analysis_08_plot_navcorr.py <compare_dir> [slice_spatial] [volume]
"""
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.ndimage import binary_dilation, binary_fill_holes

cdir = sys.argv[1]
zz = int(sys.argv[2]) if len(sys.argv) > 2 else 16
vol = int(sys.argv[3]) if len(sys.argv) > 3 else 2
Z = np.load(f"{cdir}/compare.npz")
ASP = (230 / 108) / (230 / 144)
LAB = {"nonav": "no navigator", "previous": "previous\n(old k-space grid)", "ours": "our method,\nas before",
       "ours_zf": "our method,\nedges padded", "porter": "Porter 2009", "porter_ky": "Porter + ky window"}
ORDER = ["previous", "nonav", "ours", "ours_zf", "porter", "porter_ky"]


def show(ax, a, **kw):
    ax.imshow(a[::-1], aspect=ASP, interpolation="nearest", **kw)
    ax.set_xticks([]); ax.set_yticks([])


rss = {m: Z[f"{m}_best_zf_rss"] for m in ORDER}
# ------------------------------------------------ methods side by side
fig, axs = plt.subplots(2, 6, figsize=(19, 7.6), gridspec_kw=dict(wspace=0.03, hspace=0.04))
zoom = (slice(56, 98), slice(38, 94))
for j, m in enumerate(ORDER):
    a = rss[m][vol, ..., zz]
    vm = np.percentile(a, 99.3)
    show(axs[0, j], a, cmap="gray", vmin=0, vmax=vm)
    show(axs[1, j], a[zoom], cmap="gray", vmin=0, vmax=vm)
    axs[0, j].set_title(LAB[m], fontsize=11)
axs[1, 0].set_ylabel("zoom (frontal)")
fig.savefig(f"{cdir}/fig_methods.png", dpi=100, bbox_inches="tight")
plt.close(fig)

# ------------------------------------------------ shot choice x partial Fourier, trace b1000
rows = [(m, pf) for m in ("previous", "ours_zf", "porter") for pf in ("zf", "pocs")]
CH = ["first", "last", "best", "wavg"]
fig, axs = plt.subplots(len(rows), 4, figsize=(11.5, 2.9 * len(rows)), gridspec_kw=dict(wspace=0.03, hspace=0.04))
for i, (m, pf) in enumerate(rows):
    for j, c in enumerate(CH):
        a = np.exp(np.log(Z[f"{m}_{c}_{pf}_rss"][1:, ..., zz] + 1e-12).mean(0))
        show(axs[i, j], a, cmap="gray", vmin=0, vmax=np.percentile(a, 99.3))
        if i == 0:
            axs[i, j].set_title({"wavg": "weighted average"}.get(c, c), fontsize=11)
    axs[i, 0].set_ylabel(LAB[m].replace("\n", " ") + "\n" + {"zf": "missing segment: zeros", "pocs": "missing segment: POCS"}[pf], fontsize=9)
fig.savefig(f"{cdir}/fig_choices.png", dpi=95, bbox_inches="tight")
plt.close(fig)

# ------------------------------------------------ phase
b0 = rss["ours_zf"][0]
mask = b0 > 0.12 * np.percentile(b0, 99)
PM = ["previous", "ours_zf", "porter"]
fig, axs = plt.subplots(3, 4, figsize=(12, 9.2), gridspec_kw=dict(wspace=0.03, hspace=0.04))
for i, m in enumerate(PM):
    for v in range(4):
        p = np.where(mask[..., zz], np.angle(Z[f"{m}_best_zf_cplx"][v, ..., zz]), np.nan)
        axs[i, v].set_facecolor("#7f7f7f")
        axs[i, v].imshow(p[::-1], aspect=ASP, cmap="twilight", vmin=-np.pi, vmax=np.pi, interpolation="nearest")
        axs[i, v].set_xticks([]); axs[i, v].set_yticks([])
        if i == 0:
            axs[i, v].set_title(["b0", "b1000 dir1", "b1000 dir2", "b1000 dir3"][v], fontsize=11)
    axs[i, 0].set_ylabel(LAB[m].replace("\n", " "), fontsize=10)
fig.savefig(f"{cdir}/fig_phase.png", dpi=95, bbox_inches="tight")
plt.close(fig)

# ------------------------------------------------ metrics over all slices
o = pd.read_csv(f"{cdir}/overlap.csv")
o["vol"] = np.where(o.Rep == 0, "b0", "b1000")
g = o.groupby(["method", "choice", "vol"])[["num", "ea", "eb"]].sum()
tab = (g.num / np.sqrt(g.ea * g.eb)).unstack().add_prefix("overlap_")
head = np.stack([binary_fill_holes(binary_dilation(mask[..., k], iterations=2)) for k in range(mask.shape[-1])], -1)
bg = ~np.stack([binary_dilation(head[..., k], iterations=5) for k in range(mask.shape[-1])], -1)
for (m, c) in tab.index:
    for pf in ("zf", "pocs"):
        a = Z[f"{m}_{c}_{pf}_rss"][1:]
        tab.loc[(m, c), f"bg_over_head_b1000_{pf}"] = np.mean([v[bg].mean() / v[mask].mean() for v in a])
tab.to_csv(f"{cdir}/metrics.csv")
print(tab.round(3).to_string())
real = {}
for m in PM:
    c = Z[f"{m}_best_zf_cplx"][1:]
    k = mask[None] & (np.abs(c) > 0)
    real[m] = float((np.abs(np.angle(c))[np.broadcast_to(k, c.shape)] < np.pi / 4).mean())
print("b1000 voxels with |phase| < 45 deg:", {k: round(v, 3) for k, v in real.items()})
