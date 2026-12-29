#!/usr/bin/env python3
"""QC of the complex RESOLVE recon (analysis_04).

Figures (<recon_dir>):
  qc_mag_phase.png        magnitude + phase of the 4 volumes ('best' variant), slices across the slab
  qc_redundant_shots.png  navigator quality Q of original vs reacquired shots, which copy is used,
                          and the image effect of the choice (first vs best vs wavg, trace b1000)
Prints a summary of the shot selection.
Usage: python3 -I analysis_05_qc_resolve.py <recon_dir> <label>
"""
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

rdir, label = sys.argv[1:3]
z = np.load(f"{rdir}/recon.npz")
st = pd.read_csv(f"{rdir}/shot_table.csv")
VOL = ["b0", "b1000 dir1", "b1000 dir2", "b1000 dir3"]
SEG = {0: "#2a78d6", 1: "#eb6834", 2: "#1baf7a", 3: "#eda100"}


ASPECT = (230 / 108) / (230 / 144)                  # PE pixel 2.13 mm, RO pixel 1.6 mm


def disp(a):
    """(PE, RO) slice -> display: PE index 0 is posterior -> flip so anterior is up; RO index runs
    right -> left, so patient right is on the left of the image (radiological convention)."""
    return a[::-1]


best = z["best"]                                    # (vol, PE, RO, z) complex, spatial order
nz = best.shape[-1]
mag = np.abs(best)
mask = mag[0] > 0.12 * np.percentile(mag[0], 99)
zs = np.unique(np.linspace(2, nz - 3, 5).round().astype(int))

# ---------------------------------------------------------------- figure 1: mag + phase
fig, axs = plt.subplots(len(zs), 8, figsize=(17, 2.9 * len(zs)), gridspec_kw=dict(wspace=0.03, hspace=0.06))
for i, zz in enumerate(zs[::-1]):                    # top slice first
    for v in range(4):
        m = mag[v, ..., zz]
        axs[i, 2 * v].imshow(disp(m), cmap="gray", vmin=0, vmax=np.percentile(mag[v], 99.5), aspect=ASPECT)
        ph = np.where(mask[..., zz], np.angle(best[v, ..., zz]), np.nan)
        h = axs[i, 2 * v + 1].imshow(disp(ph), cmap="twilight", vmin=-np.pi, vmax=np.pi, aspect=ASPECT)
        if i == 0:
            axs[i, 2 * v].set_title(f"vol {v} ({VOL[v]})\nmagnitude", fontsize=9)
            axs[i, 2 * v + 1].set_title("phase", fontsize=9)
    axs[i, 0].set_ylabel(f"slice {zz}", fontsize=9)
for a in axs.flat:
    a.set_xticks([]); a.set_yticks([]); a.set_facecolor("#7f7f7f")
cb = fig.colorbar(h, ax=axs, shrink=0.35, ticks=[-np.pi, 0, np.pi], pad=0.01)
cb.ax.set_yticklabels(["−π", "0", "π"])
fig.suptitle(f"{label}: 'best' variant, magnitude and phase (rad) of all volumes; slice 0 = inferior",
             x=0.45, y=0.995, fontsize=11)
fig.savefig(f"{rdir}/qc_mag_phase.png", dpi=110, bbox_inches="tight")
plt.close(fig)

# ---------------------------------------------------------------- shot selection summary
g = st.groupby(["Rep", "Phs", "Sli"])
st["is_best"] = st.Q == g.Q.transform("max")
st["is_first"] = st["copy"] == 0
dup = st[st.ncopies > 1]
seg_dup = dup.groupby(["Rep", "Phs", "Sli"])
best_is_reacq = seg_dup.apply(lambda x: bool(x.loc[x.Q.idxmax(), "copy"] > 0), include_groups=False)
print(f"{label}: {len(st)} shots, {seg_dup.ngroups} (volume, segment, slice) with reacquisitions")
print(f"  best copy is a reacquisition in {best_is_reacq.sum()} / {len(best_is_reacq)} "
      f"({best_is_reacq.mean() * 100:.0f} %)")
o = dup[dup["copy"] == 0].Q_rel
r = dup[dup["copy"] > 0].Q_rel
print(f"  Q_rel of the replaced originals: median {o.median():.3f} (min {o.min():.3f}); "
      f"of reacquisitions: median {r.median():.3f} (min {r.min():.3f})")
nodup = st[st.ncopies == 1]
qn = nodup.Q / nodup.groupby(["Rep", "Phs", "Sli"]).Q.transform("max")
# Q relative to the slice/segment/volume median across volumes is more informative for singles:
st["Q_slice"] = st.Q / st.groupby(["Sli", "Phs", "b"]).Q.transform("median")
print("  Q / median(same slice, segment, b): originals without reacq "
      f"{st[(st.ncopies == 1)].Q_slice.median():.3f}, originals that were reacquired "
      f"{st[(st.ncopies > 1) & st.is_first].Q_slice.median():.3f}, reacquisitions "
      f"{st[st['copy'] > 0].Q_slice.median():.3f}")

# ---------------------------------------------------------------- figure 2: redundant shots
fig = plt.figure(figsize=(16, 9.5))
gs = fig.add_gridspec(2, 10, height_ratios=[1, 1.0], hspace=0.3, wspace=0.25)
ax = fig.add_subplot(gs[0, :5])
sb = st[st.b > 0]
cats = [("original, not reacquired", sb[sb.ncopies == 1].Q_slice, "#9a9a9a"),
        ("original, later reacquired", sb[(sb.ncopies > 1) & sb.is_first].Q_slice, "#2a78d6"),
        ("reacquisition", sb[sb["copy"] > 0].Q_slice, "#eb6834")]
bins = np.linspace(0.3, 1.5, 49)
for name, q, c in cats:
    ax.hist(q, bins=bins, histtype="step", lw=2, color=c, label=f"{name} (n={len(q)})", density=True)
ax.set_xlabel("navigator concentration Q / median Q of the same slice, segment and b-value")
ax.set_ylabel("density")
ax.legend(frameon=False, fontsize=8, loc="upper left")
ax.set_title("A  Navigator quality (b1000 shots): did the scanner reacquire bad shots?", loc="left", fontsize=10)
for s_ in ("top", "right"):
    ax.spines[s_].set_visible(False)

ax = fig.add_subplot(gs[0, 5:])
tab = dup.assign(best_reacq=dup.groupby(["Rep", "Phs", "Sli"]).Q.transform("idxmax"))
cnt = []
for (rep, phs), x in dup.groupby(["Rep", "Phs"]):
    gg = x.groupby("Sli")
    nb = sum(int(y.loc[y.Q.idxmax(), "copy"] > 0) for _, y in gg)
    cnt.append((rep, phs, nb, gg.ngroups - nb))
cnt = pd.DataFrame(cnt, columns=["Rep", "Phs", "reacq_best", "orig_best"])
xs = np.arange(len(cnt))
ax.bar(xs, cnt.orig_best, color="#2a78d6", width=0.7, label="original is best")
ax.bar(xs, cnt.reacq_best, bottom=cnt.orig_best, color="#eb6834", width=0.7,
       label="a reacquisition is best", edgecolor="white", lw=1)
ax.set_xticks(xs)
ax.set_xticklabels([f"v{r}\nP{p}" for r, p in zip(cnt.Rep, cnt.Phs)], fontsize=7)
ax.set_ylabel("slices with reacquired shots")
ax.set_xlabel("volume (v) and segment (P = Phs; P2 = central)")
ax.legend(frameon=False, fontsize=8)
ax.set_title("B  Which copy has the best navigator (per volume × segment)", loc="left", fontsize=10)
for s_ in ("top", "right"):
    ax.spines[s_].set_visible(False)

# C: image effect - trace b1000 (geometric mean of the 3 directions), first / best / wavg / diff
tr = {v: np.exp(np.log(np.abs(z[v][1:]) + 1e-12).mean(0)) for v in ("first", "last", "best", "wavg", "nonav")
      if v in z}
diff = np.abs(tr["best"] - tr["first"])
inner = range(int(0.15 * nz), int(0.85 * nz))                       # avoid the slab edges
zz = max(inner, key=lambda k: diff[..., k][mask[..., k]].mean() if mask[..., k].any() else 0)
vmax = np.percentile(tr["best"][..., zz], 99.5)
for j, (v, t) in enumerate([("first", "first copy only"), ("last", "last copy (scanner)"),
                            ("best", "best navigator"), ("wavg", "weighted average")]):
    ax = fig.add_subplot(gs[1, 2 * j:2 * j + 2])
    ax.imshow(disp(tr[v][..., zz]), cmap="gray", vmin=0, vmax=vmax, aspect=ASPECT)
    ax.set_title(f"{'CDEF'[j]}  {t}", loc="left", fontsize=9)
    ax.set_xticks([]); ax.set_yticks([])
ax = fig.add_subplot(gs[1, 8:10])
ax.imshow(disp(tr["best"][..., zz] - tr["first"][..., zz]), cmap="RdBu_r", vmin=-vmax / 3, vmax=vmax / 3,
          aspect=ASPECT)
ax.set_title("G  best − first (±1/3 scale)", loc="left", fontsize=9)
ax.set_xticks([]); ax.set_yticks([])
fig.suptitle(f"{label}: redundant (reacquired) shots, bottom row: trace b1000 (geometric mean of the "
             f"3 directions), slice {zz}, where the shot choice matters most", x=0.5, y=0.995, fontsize=11)
fig.savefig(f"{rdir}/qc_redundant_shots.png", dpi=110, bbox_inches="tight")
rel = {v: np.linalg.norm((tr[v] - tr["first"])[mask]) / np.linalg.norm(tr["first"][mask])
       for v in ("last", "best", "wavg", "nonav") if v in tr}
print("  trace b1000 change vs 'first' inside the head: " +
      ", ".join(f"{k} {v * 100:.1f} %" for k, v in rel.items()))
print("saved", f"{rdir}/qc_mag_phase.png", f"{rdir}/qc_redundant_shots.png")
