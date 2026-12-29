#!/usr/bin/env python3
"""Why the Porter correction gives a flat phase: image, navigator and summed phase of ONE physical coil
(central segment, navigator resolution), b0 and two b1000 volumes. Input: figdata.npz of analysis_09.
Usage: python3 -I analysis_10_plot_flat_phase.py <coilwise_dir>"""
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

outdir = sys.argv[1]
z = np.load(f"{outdir}/figdata.npz")
im, nv, c = z["im"], z["nv"], int(z["coil"])
n = im.shape[-1]
crop = lambda a: a[..., ::-1, n // 4:3 * n // 4]                  # anterior up, readout OS cropped
rss = crop(np.sqrt((np.abs(im) ** 2).sum(1)))
mask = rss[0] > 0.15 * np.percentile(rss[0], 99)
I, N = crop(im[:, c]), crop(nv[:, c])
P = I * N
ROWS = [(0, "b0"), (2, "b1000 dir 2"), (3, "b1000 dir 3")]
COLS = ["image phase\nobject + motion + coil", "navigator phase\n−(object + motion) + coil",
        "sum (Porter)\n2 × coil phase", "sum minus b0 sum\nflat"]
fig, axs = plt.subplots(3, 4, figsize=(10.5, 8.3), gridspec_kw=dict(wspace=0.03, hspace=0.04))
for i, (v, lab) in enumerate(ROWS):
    for j, a in enumerate((I[v], N[v], P[v], P[v] * np.conj(P[0]))):
        h = axs[i, j].imshow(np.where(mask, np.angle(a), np.nan), cmap="twilight", vmin=-np.pi, vmax=np.pi,
                             aspect=(230 / 108) / (230 / (n // 2)), interpolation="nearest")
        axs[i, j].set(xticks=[], yticks=[], facecolor="#7f7f7f")
        if i == 0:
            axs[i, j].set_title(COLS[j], fontsize=9)
    axs[i, 0].set_ylabel(lab, fontsize=10)
cb = fig.colorbar(h, ax=axs, shrink=0.5, ticks=[-np.pi, 0, np.pi], pad=0.015, label="phase (rad)")
cb.ax.set_yticklabels(["−π", "0", "π"])
fig.suptitle(f"MID233, slice 16, one physical coil (no. {c}), central segment", x=0.45, y=0.97, fontsize=11)
fig.savefig(f"{outdir}/fig_flat_phase.png", dpi=130, bbox_inches="tight")
