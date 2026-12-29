#!/usr/bin/env python3
"""Navigator diagnostics for one slice of a RESOLVE twix file (uses the functions of analysis_04).

For every shot of the slice: GRAPPA'd imaging segment and GRAPPA'd 2D navigator. The central
imaging segment (Phs 2) covers the same kx band as the navigator, so after the same k-space window
(navigator ky range x Hamming) both give the same low-resolution image - except for the echo time
(44 vs 68 ms) and the extra refocusing pulse before the navigator.

Figures (<outdir>):
  nav_vs_imaging.png   per volume: |imaging central segment|, |navigator|, phase of both relative
                       to the b0 shot, and the conjugated navigator phase
  nav_all_shots.png    navigator magnitude + phase (relative to the volume's reference central
                       shot) of every shot (all segments, all copies) of one b1000 volume
  nav_recon_test.png   the slice (b0 + one b1000 volume) reconstructed without navigator correction,
                       with nav phase +1 and -1 (conjugated), POCS vs zero filling
Printed: phase agreement |<exp(i(dphi_img -/+ dphi_nav))>| and the PE shift between |img| and |nav|.

Usage: python3 -I analysis_06_nav_diagnostics.py <meas.dat> <mdh_table.csv> <recon_dir> <outdir>
                                                  [slice_spatial] [b1000_volume]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analysis_04_recon_resolve as R  # noqa: E402

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

dat, table, rdir, outdir = sys.argv[1:5]
zsp = int(sys.argv[5]) if len(sys.argv) > 5 else 16
vb = int(sys.argv[6]) if len(sys.argv) > 6 else 2
os.makedirs(outdir, exist_ok=True)
d, shots = R.load(dat, table)
log = pd.read_csv(f"{rdir}/recon_log.csv")
st = pd.read_csv(f"{rdir}/shot_table.csv")
sli = int(st[st.slice_spatial == zsp].Sli.iloc[0])
lg = log[log.Sli == sli].iloc[0]
ph_img = lg.used_img_const + lg.used_img_slope * R.XH
ph_nav = lg.used_nav_const + lg.used_nav_slope * R.XH
navlin = d[d.kind == "NAV"].Lin
R.WIN_Y[:] = 0
R.WIN_Y[navlin.min():navlin.max() + 3] = np.hamming(navlin.max() + 3 - navlin.min())

with open(dat, "rb") as f:
    n = R.read_raw(f, d[(d.kind == "NOISE") & (d.samples == 576)], 576)[0]
    W_white = np.linalg.inv(np.linalg.cholesky(n @ n.conj().T / n.shape[1])).astype(np.complex64)
    ds = d[d.Sli == sli]
    rr = ds[ds.kind == "REF"].sort_values("Lin")
    refraw = R.read_adcs(f, rr, W_white)
    U = np.linalg.svd(refraw.transpose(1, 0, 2).reshape(R.NCH, -1), full_matrices=False)[0][:, :R.NCC].conj().T
    ref = np.einsum("vc,lcx->vlx", U, R.pc_and_decimate(refraw, rr.reflect.values, ph_img))
    cache, S = {}, []
    for r in shots[shots.Sli == sli].itertuples():
        g = ds[ds.shot == r.shot]
        gi, gn = g[g.kind == "IMG"].sort_values("Seg"), g[g.kind == "NAV"].sort_values("Seg")
        K = np.zeros((R.NCC, R.NPE, R.NSD), np.complex64)
        K[:, gi.Lin.values] = np.einsum("vc,lcx->vlx", U, R.pc_and_decimate(R.read_adcs(f, gi, W_white), gi.reflect.values, ph_img))
        K = R.grappa_apply(K, gi.Lin.values, ref, cache)
        Kn = np.zeros((R.NCC, R.NPE, R.NSD), np.complex64)
        Kn[:, gn.Lin.values] = np.einsum("vc,lcx->vlx", U, R.pc_and_decimate(R.read_adcs(f, gn, W_white), gn.reflect.values, ph_nav))
        Kn = R.grappa_apply(Kn, gn.Lin.values, ref, cache)
        q = st[st.shot == r.shot].iloc[0]
        S.append(dict(shot=r.shot, Rep=r.Rep, Phs=r.Phs, copy=r.copy, Q=q.Q, K=K,
                      img_lr=R.nav_image(K), nav=R.nav_image(Kn)))
reps = sorted({x["Rep"] for x in S})
cen = {rp: max([x for x in S if x["Rep"] == rp and x["Phs"] == R.CENTRAL], key=lambda x: x["Q"]) for rp in reps}


def rel(a, b):
    """coil-combined phase of a relative to b: angle(sum_c a_c conj(b_c)); magnitude RSS of a."""
    return np.angle((a * np.conj(b)).sum(0)), np.sqrt((np.abs(a) ** 2).sum(0))


def disp(a):
    return a[::-1, R.NSD // 4: 3 * R.NSD // 4]              # anterior up, crop RO oversampling


ASP = (230 / 108) / (230 / 36)                              # low-res pixels: 2.13 x 6.4 mm
b0 = cen[0]
mask = np.sqrt((np.abs(b0["img_lr"]) ** 2).sum(0))
mask = mask > 0.15 * mask.max()

# ---------------------------------------------------------------- agreement numbers
print(f"slice spatial {zsp} (Sli {sli})")
rows = []
for x in S:
    if x["Phs"] != R.CENTRAL or x is b0:
        continue
    pi, mi = rel(x["img_lr"], b0["img_lr"])
    pn, mn = rel(x["nav"], b0["nav"])
    w = mi * mask
    same = abs((w * np.exp(1j * (pi - pn))).sum()) / w.sum()
    conj = abs((w * np.exp(1j * (pi + pn))).sum()) / w.sum()
    rows.append(dict(Rep=x["Rep"], copy=x["copy"], agree_same_sign=same, agree_conjugate=conj))
agr = pd.DataFrame(rows)
print("phase agreement of imaging vs navigator (central-segment shots, relative to the b0 shot; "
      "1 = identical):\n", agr.round(3).to_string(index=False))
mi = np.sqrt((np.abs(b0["img_lr"]) ** 2).sum(0))
mn = np.sqrt((np.abs(b0["nav"]) ** 2).sum(0))
cc = [np.corrcoef(np.roll(mn, s, 0).ravel(), mi.ravel())[0, 1] for s in range(-8, 9)]
print(f"|img| vs |nav| (b0): best PE shift {np.argmax(cc) - 8:+d} lines, corr {max(cc):.3f} "
      f"(no shift {cc[8]:.3f})")

# ---------------------------------------------------------------- figure 1: nav vs imaging
VOL = ["b0", "b1000 d1", "b1000 d2", "b1000 d3"]
fig, axs = plt.subplots(5, 4, figsize=(11, 15), gridspec_kw=dict(hspace=0.15, wspace=0.05))
for j, rp in enumerate(reps):
    x = cen[rp]
    pi, mi_ = rel(x["img_lr"], b0["img_lr"])
    pn, mn_ = rel(x["nav"], b0["nav"])
    m = mask
    for i, (im, cm, vr, t) in enumerate([
            (mi_, "gray", None, "|imaging, central segment|"), (mn_, "gray", None, "|navigator|"),
            (np.where(m, pi, np.nan), "twilight", (-np.pi, np.pi), "imaging phase (rel. b0)"),
            (np.where(m, pn, np.nan), "twilight", (-np.pi, np.pi), "navigator phase (rel. b0)"),
            (np.where(m, -pn, np.nan), "twilight", (-np.pi, np.pi), "−navigator phase (conjugated)")]):
        kw = dict(vmin=vr[0], vmax=vr[1]) if vr else dict(vmin=0, vmax=np.percentile(im, 99.5))
        axs[i, j].imshow(disp(im), cmap=cm, aspect=ASP, **kw)
        axs[i, j].set_xticks([]); axs[i, j].set_yticks([]); axs[i, j].set_facecolor("#7f7f7f")
        if j == 0:
            axs[i, j].set_ylabel(t, fontsize=9)
    axs[0, j].set_title(f"vol {rp} ({VOL[rp]})", fontsize=10)
fig.suptitle(f"MID233 slice {zsp}: central imaging segment vs navigator (same k-space window), "
             "best central shot per volume", fontsize=11, y=0.995)
fig.savefig(f"{outdir}/nav_vs_imaging.png", dpi=100, bbox_inches="tight")
plt.close(fig)

# ---------------------------------------------------------------- figure 2: all shots of a volume
vs = sorted([x for x in S if x["Rep"] == vb], key=lambda x: (x["Phs"], x["copy"]))
fig, axs = plt.subplots(3, len(vs), figsize=(1.9 * len(vs), 7.5), gridspec_kw=dict(hspace=0.12, wspace=0.04))
refn = cen[vb]["nav"]
for j, x in enumerate(vs):
    pn, mn_ = rel(x["nav"], b0["nav"])
    pr, _ = rel(x["nav"], refn)
    axs[0, j].imshow(disp(mn_), cmap="gray", vmin=0, vmax=np.percentile(mn_, 99.5), aspect=ASP)
    axs[1, j].imshow(disp(np.where(mask, pn, np.nan)), cmap="twilight", vmin=-np.pi, vmax=np.pi, aspect=ASP)
    axs[2, j].imshow(disp(np.where(mask, pr, np.nan)), cmap="twilight", vmin=-np.pi, vmax=np.pi, aspect=ASP)
    axs[0, j].set_title(f"Phs {x['Phs']} copy {x['copy']}\nQ {x['Q']:.2f}" +
                        (" (ref)" if x is cen[vb] else ""), fontsize=8)
    for a in axs[:, j]:
        a.set_xticks([]); a.set_yticks([]); a.set_facecolor("#7f7f7f")
for a, t in zip(axs[:, 0], ["|navigator|", "nav phase rel. b0", "nav phase rel.\nreference shot"]):
    a.set_ylabel(t, fontsize=9)
fig.suptitle(f"MID233 slice {zsp}, volume {vb} ({VOL[vb]}): navigator of every shot", fontsize=11)
fig.savefig(f"{outdir}/nav_all_shots.png", dpi=100, bbox_inches="tight")
plt.close(fig)


# ---------------------------------------------------------------- figure 3: reconstruction tests
def assemble(rp, sign, pf):
    Kfull = np.zeros((R.NCC, R.NPE, 2 * R.NB), np.complex64)
    phs = sorted({x["Phs"] for x in S})
    start = {p: R.NB + (p - R.CENTRAL) * R.STEP * 2 - R.W for p in range(R.NSEGTOT)}
    ov = (R.W - R.STEP) * 2
    ramp = (np.arange(ov) + 0.5) / ov
    for p in phs:
        x = max([y for y in S if y["Rep"] == rp and y["Phs"] == p], key=lambda y: y["Q"])
        dphi = sign * np.angle((x["nav"] * np.conj(cen[rp]["nav"])).sum(0))
        k = R.fftc(R.fftc(R.ifftc(R.ifftc(x["K"], 1), 2) * np.exp(-1j * dphi)[None], 1), 2)
        wx = np.ones(R.NSD)
        if p > min(phs):
            wx[:ov] = ramp
        if p < max(phs):
            wx[-ov:] = ramp[::-1]
        Kfull[..., start[p]:start[p] + R.NSD] += k * wx
    last = start[max(phs)] + R.NSD
    im = R.pocs_kx(Kfull, last) if pf == "pocs" else R.ifftc(R.ifftc(Kfull, 2), 1)
    return im[..., R.NB // 2: R.NB // 2 + R.NB]


tests = [(0, "zf", "no nav correction"), (1, "zf", "nav phase (as used)"),
         (-1, "zf", "conjugated nav phase"), (-1, "pocs", "conjugated nav + POCS")]
imgs = {(rp, t): assemble(rp, sg, pf) for rp in (0, vb) for sg, pf, t in tests}
wv = R.walsh_weights(imgs[(0, tests[0][2])])
fig, axs = plt.subplots(4, len(tests), figsize=(3.6 * len(tests), 15), gridspec_kw=dict(hspace=0.1, wspace=0.03))
for j, (sg, pf, t) in enumerate(tests):
    for i, rp in enumerate((0, vb)):
        c = (np.conj(wv) * np.moveaxis(imgs[(rp, t)], 0, -1)).sum(-1) / (np.abs(wv) ** 2).sum(-1)
        mag = np.abs(c)
        axs[2 * i, j].imshow(mag[::-1], cmap="gray", vmin=0, vmax=np.percentile(mag, 99.5), aspect=(230 / 108) / (230 / 144))
        mk = mag > 0.12 * np.percentile(mag, 99)
        axs[2 * i + 1, j].imshow(np.where(mk, np.angle(c), np.nan)[::-1], cmap="twilight", vmin=-np.pi, vmax=np.pi,
                                 aspect=(230 / 108) / (230 / 144))
        axs[2 * i, 0].set_ylabel(f"vol {rp} ({VOL[rp]})\nmagnitude", fontsize=9)
        axs[2 * i + 1, 0].set_ylabel("phase", fontsize=9)
    axs[0, j].set_title(t + (", zero filled" if pf == "zf" else ""), fontsize=9)
for a in axs.flat:
    a.set_xticks([]); a.set_yticks([]); a.set_facecolor("#7f7f7f")
fig.suptitle(f"MID233 slice {zsp}: segment combination with / without navigator correction", fontsize=11, y=0.995)
fig.savefig(f"{outdir}/nav_recon_test.png", dpi=100, bbox_inches="tight")
print("saved", outdir)
