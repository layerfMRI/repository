#!/usr/bin/env python3
"""Split the analysis_11 time series by b-value, compute means + tSNR, compare Porter with 'no navigator'.
Outputs in <recon>/by_contrast: b<b>_{mag,phase}.nii.gz (all repetitions, TR = same-contrast spacing),
b<b>_{magmean,cplxmean,cplxmean_phase,tsnr}.nii.gz (from best_zf); <recon>/metrics.csv, qc_*.png
Usage: python3 -I analysis_13_qc_timeseries.py <recon dir> <control recon dir> <volume_timing.csv> [slice]"""
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import nibabel as nib
import numpy as np
import pandas as pd

rec, ctl, timing = sys.argv[1:4]
vt = pd.read_csv(timing)
bs = sorted(vt.b.unique())
ix = {b: np.flatnonzero(vt.b == b) for b in bs}
os.makedirs(f"{rec}/by_contrast", exist_ok=True)


def load(d, key):
    m = nib.load(f"{d}/{key}_mag.nii.gz")
    return m, m.get_fdata(dtype=np.float32) * np.exp(1j * nib.load(f"{d}/{key}_phase.nii.gz").get_fdata(dtype=np.float32))


def tsnr(x):
    """after removing a linear drift"""
    x = np.abs(x)
    t = np.linspace(-1, 1, x.shape[-1])
    r = x - x.mean(-1, keepdims=True) - ((x * t).sum(-1) / (t * t).sum())[..., None] * t
    return x.mean(-1) / np.maximum(np.sqrt((r ** 2).sum(-1) / (len(t) - 2)), 1e-9)


def save(x, name, img, tr=None):
    o = nib.Nifti1Image(x.astype(np.float32), img.affine)
    o.header.set_xyzt_units("mm", "sec")
    if tr:
        o.header["pixdim"][4] = tr
    nib.save(o, f"{rec}/by_contrast/{name}.nii.gz")


rows, S, mask = [], {}, None
for name, d in (("porter", rec), ("nonav", ctl)):
    for var in ("best", "first"):
        for pf in ("zf", "pocs"):
            img, x = load(d, f"{var}_{pf}")
            if mask is None:
                m0 = np.abs(x[..., ix[0]]).mean(-1)
                mask = m0 > 0.25 * np.percentile(m0, 98)
                noise = m0 < 0.03 * np.percentile(m0, 98)
            for b in bs:
                y = x[..., ix[b]]
                cm = y.mean(-1)
                rows.append(dict(method=name, shots=var, pf=pf, b=b, tsnr_median=np.median(tsnr(y)[mask]),
                                 background_ratio=np.abs(y).mean(-1)[noise].mean() / np.abs(y).mean(-1)[mask].mean(),
                                 temporal_phase_sd_rad=np.median(np.angle(y * np.conj(cm)[..., None])[mask].std(-1)),
                                 phase_flatness=np.abs(cm[mask].sum()) / np.abs(cm[mask]).sum()))
            if (var, pf) == ("best", "zf"):
                S[name] = x
m = pd.DataFrame(rows)
m.to_csv(f"{rec}/metrics.csv", index=False)
print(m.round(3).to_string())

x = S["porter"]
for b in bs:
    y = x[..., ix[b]]
    tr = float(np.median(np.diff(vt.start_s[ix[b]])))
    save(np.abs(y), f"b{b}_mag", img, tr)
    save(np.angle(y), f"b{b}_phase", img, tr)
    save(np.abs(y).mean(-1), f"b{b}_magmean", img)
    save(np.abs(y.mean(-1)), f"b{b}_cplxmean", img)
    save(np.angle(y.mean(-1)), f"b{b}_cplxmean_phase", img)
    save(tsnr(y), f"b{b}_tsnr", img)

nz = x.shape[2]
z = int(sys.argv[4]) if len(sys.argv) > 4 else nz // 2
D = lambda a: a.T[::-1]                               # (RO, PE) -> anterior up
P = dict(cmap="twilight", vmin=-np.pi, vmax=np.pi, interpolation="nearest")
M = lambda a, zz: np.ma.masked_where(~mask[:, :, zz], a)


def panel(ax, a, title, **k):
    h = ax.imshow(D(a), **k)
    ax.set(xticks=[], yticks=[], facecolor="#7f7f7f")
    ax.set_title(title, fontsize=10)
    return h


# figure 1: single volumes, means, tSNR
fig, axs = plt.subplots(2, 6, figsize=(19, 7), gridspec_kw=dict(wspace=0.05, hspace=0.12))
for i, b in enumerate(bs):
    y = x[:, :, z][..., ix[b]]
    vm = np.percentile(np.abs(y).mean(-1)[mask[:, :, z]], 97)
    g = dict(cmap="gray", vmin=0, vmax=vm)
    panel(axs[i, 0], np.abs(y[..., 0]), f"b{b}, single volume: magnitude", **g)
    panel(axs[i, 1], M(np.angle(y[..., 0]), z), "phase (Porter)", **P)
    panel(axs[i, 2], np.abs(y).mean(-1), f"mean of {y.shape[-1]} volumes", **g)
    h1 = panel(axs[i, 3], M(np.angle(y.mean(-1)), z), "phase of complex mean", **P)
    panel(axs[i, 4], np.minimum(np.abs(y).mean(-1), 0.08 * vm), "mean, background x12", cmap="gray")
    h2 = panel(axs[i, 5], tsnr(y), "tSNR (drift removed)", cmap="viridis", vmin=0, vmax=50)
    fig.colorbar(h2, ax=axs[i, 5], shrink=0.8)
fig.suptitle(f"MID37, slice {z} (0 = inferior), best shots, missing segments zero filled; phase from −π to π", fontsize=12)
fig.savefig(f"{rec}/qc_volumes.png", dpi=95, bbox_inches="tight")

# figure 2: Porter vs no navigator + diffusion-induced phase
fig, axs = plt.subplots(2, 5, figsize=(17, 7), gridspec_kw=dict(wspace=0.05, hspace=0.12))
for i, (n, lab) in enumerate((("nonav", "no navigator"), ("porter", "Porter"))):
    y = S[n][:, :, z]
    a, b_ = y[..., ix[bs[0]]].mean(-1), y[..., ix[bs[1]]].mean(-1)
    vm = np.percentile(np.abs(b_)[mask[:, :, z]], 97)
    panel(axs[i, 0], np.abs(y[..., ix[bs[1]][0]]), f"{lab}: b{bs[1]}, one volume", cmap="gray", vmin=0, vmax=vm)
    panel(axs[i, 1], np.minimum(np.abs(y[..., ix[bs[0]]]).mean(-1), 0.08 * np.percentile(np.abs(a)[mask[:, :, z]], 97)),
          "b0 mean, background x12", cmap="gray")
    panel(axs[i, 2], M(np.angle(y[..., ix[bs[1]][0]]), z), f"b{bs[1]} phase, one volume", **P)
    h = panel(axs[i, 3], M(np.angle(b_ * np.conj(a)), z), f"phase b{bs[1]} − b0 (means)", cmap="RdBu_r", vmin=-1.5, vmax=1.5)
    sd = np.angle(y[..., ix[bs[1]]] * np.conj(b_)[..., None]).std(-1)
    h2 = panel(axs[i, 4], M(sd, z), f"b{bs[1]} phase SD over time (rad)", cmap="viridis", vmin=0, vmax=0.5)
    fig.colorbar(h, ax=axs[i, 3], shrink=0.8)
    fig.colorbar(h2, ax=axs[i, 4], shrink=0.8)
fig.savefig(f"{rec}/qc_porter_vs_nonav.png", dpi=95, bbox_inches="tight")

# figure 3: all slices, b0 / b500 mean
fig, axs = plt.subplots(4, 8, figsize=(17, 9), gridspec_kw=dict(wspace=0.03, hspace=0.1))
for a in axs.flat:
    a.axis("off")
for k in range(min(nz, 16)):
    for i, b in enumerate(bs):
        y = np.abs(x[:, :, k][..., ix[b]]).mean(-1)
        panel(axs[2 * i + k // 8, k % 8], y, f"b{b}, slice {k}", cmap="gray", vmin=0,
              vmax=np.percentile(np.abs(x[..., ix[b]]).mean(-1)[mask], 95))
fig.savefig(f"{rec}/qc_all_slices.png", dpi=85, bbox_inches="tight")
