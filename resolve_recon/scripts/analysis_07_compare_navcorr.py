#!/usr/bin/env python3
"""Compare navigator phase-correction methods for all shot choices and both partial-Fourier modes.

k-space grid: all methods except 'previous' use the measured readout geometry (gradient delay
-4.75 us; ADC covers 36/1.0235 px), found from the phase-correction echoes (zero odd/even slope for
imaging AND navigator echoes) and from the b0 segment overlaps (agreement 0.45 -> ~0.9).

Methods (GRAPPA and input shots are identical):
  previous   the first analysis_04 result (now: --grid nominal --no-pad): nominal grid + 'ours'
  nonav      no navigator correction (best shots only)
  ours       coil-shared phase difference to the central shot of the volume, Hamming
             kx+ky, NO zero filling before the correction, overlaps cross-faded
  ours_zf    as 'ours', but kx zero filled 2x before the correction (result cropped to the segment)
  porter     Porter & Heidemann 2009: every coil multiplied by its own normalised navigator (full
             navigator phase), Hanning along kx only, kx zero filled 2x, extra edge columns discarded
  porter_ky  as 'porter' plus a Hamming window along ky: their navigator covers the full ky range,
             ours only the central 66 of 108 lines, so it is truncated along ky
Shot choices: first, last, best, wavg. Partial Fourier along kx: zf, pocs.

Metric (overlap.csv): agreement of the 9-px overlap between neighbouring segments, measured by two
different shots: Re<a,b> / (|a||b|) over coils, ky and kx (3 edge samples excluded), BEFORE
blending / trimming (1 = identical).
Outputs: <outdir>/nii/<method>_<choice>_<pf>_{mag,phase,rss}.nii.gz, overlap.csv, compare.npz
Coil combination as in analysis_04 (Walsh, weights from b0) plus root-sum-of-squares. For the porter
methods the remaining phase is coil phase only; the phase images have the smooth b0 phase removed.

Usage: python3 -I analysis_07_compare_navcorr.py <meas.dat> <mdh_table.csv> <recon_dir> <outdir> [workers]
"""
import multiprocessing as mp
import os
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analysis_04_recon_resolve as R  # noqa: E402

import nibabel as nib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

DELAY, SCALE = -4.75, 1.0235
EDGE = 3                                             # unreliable samples at each segment edge
METHODS = ("previous", "ours", "ours_zf", "porter", "porter_ky")
CHOICES = ("first", "last", "best", "wavg")
PFS = ("zf", "pocs")
COMBOS = [(m, c) for m in METHODS for c in CHOICES] + [("nonav", "best")]
PAD = R.NSD // 2                                     # 72 -> 144 kx samples
OV = (R.W - R.STEP) * 2                              # 18 samples = 9 px
START = {p: R.NB + (p - R.CENTRAL) * R.STEP * 2 - R.W for p in range(R.NSEGTOT)}
G = {}


def pad(k):
    return np.pad(k, ((0, 0), (0, 0), (PAD, PAD)))


def to_img(k):
    return R.ifftc(R.ifftc(k, 1), 2)


def to_k(im):
    return R.fftc(R.fftc(im, 1), 2)


def unit(z):
    return z / np.maximum(np.abs(z), 1e-20)


def init(dat, table, rdir):
    os.environ["OMP_NUM_THREADS"] = "1"
    d, shots = R.load(dat, table)
    q = pd.read_csv(f"{rdir}/shot_table.csv").set_index("shot").Q
    with open(dat, "rb") as f:
        n = R.read_raw(f, d[(d.kind == "NOISE") & (d.samples == 576)], 576)[0]
    lin = d[d.kind == "NAV"].Lin
    wy_rect = np.zeros(R.NPE)
    wy_rect[lin.min():lin.max() + 3] = 1
    wy = wy_rect.copy()
    wy[lin.min():lin.max() + 3] = np.hamming(lin.max() + 3 - lin.min())
    W = np.linalg.inv(np.linalg.cholesky(n @ n.conj().T / n.shape[1])).astype(np.complex64)
    # odd/even correction per k-space grid (same rule as analysis_04: coherent slices only)
    ph = {}
    for grid, geo in (("old", (None,)), ("new", (DELAY, SCALE))):
        R.set_geometry(*geo)
        cs = {0: [], 1: []}
        with open(dat, "rb") as f:
            for s in sorted(d[d.kind == "IMG"].Sli.unique()):
                for e in (0, 1):
                    x = d[(d.Sli == s) & (d.kind == "PC") & (d.Eco == e)].sort_values("Seg")
                    c = R.pc_corr(R.read_adcs(f, x, W), x.reflect.values)
                    if abs((c * np.exp(-1j * R.fit_pc(c)[0])).sum()) / abs(c).sum() >= 0.7:
                        cs[e].append(c)
        fit = [R.fit_pc(sum(cs[e])) for e in (0, 1)]
        ph[grid] = (fit[0][0], fit[1][0])
        if mp.current_process().name.endswith("-1"):
            print("odd/even phase, %s grid (const, slope): imaging %+.3f %+.4f | navigator %+.3f %+.4f"
                  % (grid, *fit[0][1:], *fit[1][1:]), f"({len(cs[1])} slices)", flush=True)
    G.update(dat=dat, d=d, shots=shots, q=q, wy=wy, wy_rect=wy_rect, W=W, ph=ph)


def read_slice(sli, grid="new"):
    d, W = G["d"], G["W"]
    R.set_geometry(*((DELAY, SCALE) if grid == "new" else (None,)))
    ph_img, ph_nav = G["ph"][grid]
    ds = d[d.Sli == sli]
    shots = []
    with open(G["dat"], "rb") as f:
        rr = ds[ds.kind == "REF"].sort_values("Lin")
        raw = R.read_adcs(f, rr, W)
        U = np.linalg.svd(raw.transpose(1, 0, 2).reshape(R.NCH, -1), full_matrices=False)[0][:, :R.NCC].conj().T
        ref = np.einsum("vc,lcx->vlx", U, R.pc_and_decimate(raw, rr.reflect.values, ph_img))
        cache = {}
        for r in G["shots"][G["shots"].Sli == sli].itertuples():
            g = ds[ds.shot == r.shot]
            out = {}
            for kind, ph in (("IMG", ph_img), ("NAV", ph_nav)):
                x = g[g.kind == kind].sort_values("Seg")
                K = np.zeros((R.NCC, R.NPE, R.NSD), np.complex64)
                K[:, x.Lin.values] = np.einsum("vc,lcx->vlx", U, R.pc_and_decimate(
                    R.read_adcs(f, x, W), x.reflect.values, ph))
                out[kind] = R.grappa_apply(K, x.Lin.values, ref, cache)
            Kn = out["NAV"]
            wy, wr = G["wy"][None, :, None], G["wy_rect"][None, :, None]
            shots.append(dict(Rep=r.Rep, Phs=r.Phs, t=r.t_s, Q=G["q"][r.shot], K=out["IMG"],
                              im=to_img(out["IMG"]), imp=to_img(pad(out["IMG"])),
                              nav=to_img(Kn * wy * np.hamming(R.NSD)),
                              navp=to_img(pad(Kn * wy * np.hamming(R.NSD))),
                              navq=unit(to_img(pad(Kn * wr * np.hanning(R.NSD)))),
                              navy=unit(to_img(pad(Kn * wy * np.hanning(R.NSD))))))
    return shots


def correct(x, ref, method):
    """phase-corrected segment k-space (cc, ky, 72)."""
    if method == "nonav":
        return x["K"]
    if method in ("ours", "previous"):                              # navigator phase is conjugated: exp(+i dphi_nav)
        return to_k(x["im"] * unit((x["nav"] * np.conj(ref["nav"])).sum(0))[None])
    if method == "ours_zf":
        k = to_k(x["imp"] * unit((x["navp"] * np.conj(ref["navp"])).sum(0))[None])
    else:
        k = to_k(x["imp"] * x["navq" if method == "porter" else "navy"])
    return k[..., PAD:-PAD]


def assemble(segs, method):
    K = np.zeros((R.NCC, R.NPE, 2 * R.NB), np.complex64)
    ramp = (np.arange(OV) + 0.5) / OV                 # previous: cross-fade over the full overlap
    if method != "previous":                          # cross-fade without the unreliable edge samples
        ramp = np.clip((np.arange(OV) + 0.5 - EDGE) / (OV - 2 * EDGE), 0, 1)
    trim = method.startswith("porter")
    if trim:                                          # hard switch in the middle of the overlap
        ramp = (np.arange(OV) >= OV // 2).astype(float)
    lo, hi = min(segs), max(segs)
    for p, k in segs.items():
        w = np.ones(R.NSD)
        if p > lo:
            w[:OV] = ramp
        if p < hi:
            w[-OV:] = 1 - ramp if trim else ramp[::-1]
        K[..., START[p]:START[p] + R.NSD] += k * w
    last = START[hi] + R.NSD
    if method != "previous":
        K[..., last - EDGE:] = 0
        last -= EDGE
    return K, last


def work(sli):
    grps = {}
    for grid in ("new", "old"):
        S = read_slice(sli, grid)
        reps, phs = sorted({x["Rep"] for x in S}), sorted({x["Phs"] for x in S})
        grps[grid] = {(r, p): sorted([x for x in S if x["Rep"] == r and x["Phs"] == p], key=lambda x: x["t"])
                      for r in reps for p in phs}
    res, rows = {}, []
    for m, c in COMBOS:
        grp = grps["old" if m == "previous" else "new"]
        coils = {pf: [] for pf in PFS}
        for r in reps:
            def pick(g):
                if c == "first":
                    return [g[0]]
                if c == "last":
                    return [g[-1]]
                b = max(g, key=lambda x: x["Q"])
                return [b] if c == "best" else [x for x in g if x["Q"] >= 0.9 * b["Q"]]
            cg = grp[(r, R.CENTRAL)]
            ref = cg[0] if c == "first" else cg[-1] if c == "last" else max(cg, key=lambda x: x["Q"])
            segs = {}
            for p in phs:
                use = pick(grp[(r, p)])
                w = np.array([x["Q"] ** 2 for x in use])
                segs[p] = sum(wi * correct(x, ref, m) for wi, x in zip(w / w.sum(), use))
            for p in phs[:-1]:
                a, b = segs[p][..., -OV + EDGE:-EDGE], segs[p + 1][..., EDGE:OV - EDGE]
                rows.append(dict(Sli=sli, method=m, choice=c, Rep=r, interface=f"{p}-{p + 1}",
                                 num=float(np.vdot(a, b).real), ea=float((np.abs(a) ** 2).sum()),
                                 eb=float((np.abs(b) ** 2).sum())))
            K, last = assemble(segs, m)
            for pf in PFS:
                im = R.pocs_kx(K, last) if pf == "pocs" else to_img(K)
                coils[pf].append(im[..., R.NB // 2: R.NB // 2 + R.NB])
        for pf in PFS:
            ci = np.stack(coils[pf])
            v = R.walsh_weights(ci[0])
            comb = (np.conj(v)[None] * np.moveaxis(ci, 1, -1)).sum(-1) / (np.abs(v) ** 2).sum(-1)
            if m.startswith("porter"):                # smooth b0 (= coil) phase removed
                k = R.fftc(R.fftc(comb[0], 0), 1)
                win = np.zeros(R.NB)
                win[R.NB // 2 - 18:R.NB // 2 + 18] = np.hamming(36)
                comb = comb * np.conj(unit(R.ifftc(R.ifftc(k * G["wy"][:, None] * win, 0), 1)))[None]
            res[(m, c, pf)] = (comb.astype(np.complex64), np.sqrt((np.abs(ci) ** 2).sum(1)).astype(np.float32))
    print(f"slice {sli} done", flush=True)
    return sli, res, rows


if __name__ == "__main__":
    dat, table, rdir, outdir = sys.argv[1:5]
    nw = int(sys.argv[5]) if len(sys.argv) > 5 else 6
    os.makedirs(f"{outdir}/nii", exist_ok=True)
    st = pd.read_csv(f"{rdir}/shot_table.csv")
    order = st.groupby("slice_spatial").Sli.first()   # spatial order
    slices = list(order.values)
    if os.environ.get("SLICES"):                      # debugging subset (spatial indices)
        slices = [int(order[int(x)]) for x in os.environ["SLICES"].split(",")]
    with ProcessPoolExecutor(nw, initializer=init, initargs=(dat, table, rdir)) as ex:
        out = list(ex.map(work, slices))
    pd.DataFrame([r for o in out for r in o[2]]).to_csv(f"{outdir}/overlap.csv", index=False)
    aff = nib.load(f"{rdir}/resolve_best_mag.nii.gz").affine
    keep = {}
    for key in out[0][1]:
        comb = np.stack([o[1][key][0] for o in out], -1)          # (vol, ky, x, z)
        rss = np.stack([o[1][key][1] for o in out], -1)
        name = "_".join(key)
        keep[name + "_cplx"], keep[name + "_rss"] = comb, rss
        for nm, a in (("mag", np.abs(comb)), ("phase", np.angle(comb)), ("rss", rss)):
            nib.save(nib.Nifti1Image(a.transpose(2, 1, 3, 0).astype(np.float32), aff),
                     f"{outdir}/nii/{name}_{nm}.nii.gz")
    np.savez(f"{outdir}/compare.npz", **keep)
    print("saved", outdir)
