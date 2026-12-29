#!/usr/bin/env python3
"""Coil-specific vs coil-shared navigator correction with the 32 PHYSICAL coils (no coil compression:
virtual coils mix all elements and are not local), 'best' shots, measured k-space grid.

Methods (all: 2x kx zero filling before the multiplication)
  nonav     no correction
  shared    one map for all coils: phase of sum_c nav_c conj(ref_c)            (analysis_04)
  shared_sharp  as 'shared' with the navigator window of 'porter' (Hanning kx, none along ky): separates
            the effect of the window from the effect of coil-specific maps
  percoil   every coil its own map, relative to the central shot: phase of nav_c conj(ref_c)
  shared_full  one map for all coils with the FULL navigator phase: phase of sum_c nav_c conj(v_c),
            v = coil maps (Walsh, b0; simulation: true maps), window as 'porter'
  porter    every coil its own full navigator phase (Porter & Heidemann 2009; Hanning along kx)
Part 1  all slices: agreement of the segment overlaps (as in analysis_07) -> overlap_coilwise.csv
Part 2  why the Porter phase is flat, tested on the central segment (navigator resolution). If image
        phase = object + motion + coil and navigator phase = -(object + motion) + coil, the sum is
        2 x coil: (a) identical in all volumes, (b) coil-to-coil differences are twice those of the
        image -> flat_phase.csv (figure: analysis_10)
Part 3  simulation: measured b1000 image x coil maps, a local phase blob (2 rad peak, random sign per
        shot) of different size, measured noise level -> sim_local_phase.csv
Simulation limits: one phase per shot (constant during the echo train), exactly conjugated in the
navigator, no GRAPPA noise amplification, no distortion.
Usage: python3 -I analysis_09_coilwise_nav.py <meas.dat> <mdh_table.csv> <recon_dir> <outdir> [workers]
"""
import os
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analysis_04_recon_resolve as R  # noqa: E402
import analysis_07_compare_navcorr as C  # noqa: E402

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

METHODS = ("nonav", "shared", "shared_sharp", "percoil", "shared_full", "porter")
FIGSLICE = 16
G = C.G


def init(figsli, *a):
    C.init(*a)
    G["figsli"] = figsli
    R.set_geometry(C.DELAY, C.SCALE)


def windows(Kn):
    wy, wr = G["wy"][None, :, None], G["wy_rect"][None, :, None]
    return (C.to_img(C.pad(Kn * wy * np.hamming(R.NSD))),
            C.to_img(C.pad(Kn * wr * np.hanning(R.NSD))))


def read_best(sli):
    """{(rep, phs): best shot} with 32 physical coils."""
    d, W = G["d"], G["W"]
    ph_img, ph_nav = G["ph"]["new"]
    ds = d[d.Sli == sli]
    sh = G["shots"][G["shots"].Sli == sli].copy()
    sh["Q"] = sh.shot.map(G["q"])
    out = {}
    with open(G["dat"], "rb") as f:
        rr = ds[ds.kind == "REF"].sort_values("Lin")
        ref = R.pc_and_decimate(R.read_adcs(f, rr, W), rr.reflect.values, ph_img).transpose(1, 0, 2)
        cache = {}
        for r in sh.loc[sh.groupby(["Rep", "Phs"]).Q.idxmax()].itertuples():
            g = ds[ds.shot == r.shot]
            k = {}
            for kind, ph in (("IMG", ph_img), ("NAV", ph_nav)):
                x = g[g.kind == kind].sort_values("Seg")
                K = np.zeros((R.NCH, R.NPE, R.NSD), np.complex64)
                K[:, x.Lin.values] = R.pc_and_decimate(R.read_adcs(f, x, W), x.reflect.values,
                                                       ph).transpose(1, 0, 2)
                k[kind] = R.grappa_apply(K, x.Lin.values, ref, cache)
            nav, navs = windows(k["NAV"])
            out[(r.Rep, r.Phs)] = dict(K=k["IMG"], Kn=k["NAV"], nav=nav, navs=navs)
    return out


def correct(x, ref, m, v=None):
    if m == "nonav":
        return x["K"]
    if m == "shared":
        p = C.unit((x["nav"] * np.conj(ref["nav"])).sum(0))[None]
    elif m == "shared_sharp":
        p = C.unit((x["navs"] * np.conj(ref["navs"])).sum(0))[None]
    elif m == "percoil":
        p = C.unit(x["nav"] * np.conj(ref["nav"]))
    elif m == "shared_full":
        p = C.unit((x["navs"] * np.conj(v)).sum(0))[None]
    else:
        p = C.unit(x["navs"])
    return C.to_k(C.to_img(C.pad(x["K"])) * p)[..., C.PAD:-C.PAD]


def full_k(segs):
    K = np.zeros((R.NCH, R.NPE, 2 * R.NB), np.complex64)
    ramp = np.clip((np.arange(C.OV) + 0.5 - C.EDGE) / (C.OV - 2 * C.EDGE), 0, 1)
    lo, hi = min(segs), max(segs)
    for p, k in segs.items():
        w = np.ones(R.NSD)
        if p > lo:
            w[:C.OV] = ramp
        if p < hi:
            w[-C.OV:] = ramp[::-1]
        K[..., C.START[p]:C.START[p] + R.NSD] += k * w
    K[..., C.START[hi] + R.NSD - C.EDGE:] = 0
    return K


def lowres(k):
    """segment / navigator k-space (centre 36 px) -> image at navigator resolution, 144 px grid."""
    return C.to_img(C.pad(k * G["wy"][None, :, None] * np.hamming(R.NSD)))


def coh(a, b, w):
    """weighted mean cosine of the phase difference between a and b (1 = identical phase)."""
    return float((w * np.cos(np.angle(a * np.conj(b)))).sum() / w.sum())


def work(sli):
    S = read_best(sli)
    reps, phs = sorted({k[0] for k in S}), sorted({k[1] for k in S})
    rows, flat = [], []
    v = np.moveaxis(R.walsh_weights(lowres(S[(0, R.CENTRAL)]["K"])), -1, 0)
    for m in METHODS:
        for r in reps:
            segs = {p: correct(S[(r, p)], S[(r, R.CENTRAL)], m, v) for p in phs}
            for p in phs[:-1]:
                a = segs[p][..., -C.OV + C.EDGE:-C.EDGE]
                b = segs[p + 1][..., C.EDGE:C.OV - C.EDGE]
                rows.append(dict(Sli=sli, method=m, Rep=r, interface=f"{p}-{p + 1}",
                                 num=float(np.vdot(a, b).real), ea=float((np.abs(a) ** 2).sum()),
                                 eb=float((np.abs(b) ** 2).sum())))
    # part 2
    im = {r: lowres(S[(r, R.CENTRAL)]["K"]) for r in reps}
    nv = {r: lowres(S[(r, R.CENTRAL)]["Kn"]) for r in reps}
    pr = {r: C.unit(im[r]) * C.unit(nv[r]) for r in reps}
    c0 = int(np.argmax([(np.abs(i) ** 2).sum() for i in im[0]]))
    for r in reps:
        w = np.abs(im[r] * im[0])
        ww = np.abs(im[r]) * np.abs(im[r][c0])[None]
        ww[c0] = 0
        rel_im, rel_pr = C.unit(im[r] * np.conj(im[r][c0])), pr[r] * np.conj(pr[r][c0])
        offs = np.exp(1j * np.angle((w * pr[r] * np.conj(pr[0])).sum()))          # constant per volume
        offi = np.exp(1j * np.angle((w * im[r] * np.conj(im[0])).sum()))
        flat.append(dict(Sli=sli, Rep=r, weight=float(w.sum()),
                         image_vs_b0=coh(im[r], im[0] * offi, w), sum_vs_b0=coh(pr[r], pr[0] * offs, w),
                         coildiff_1x=coh(rel_pr, rel_im, ww), coildiff_2x=coh(rel_pr, rel_im ** 2, ww)))
    keep = None
    if sli == G["figsli"]:
        keep = dict(im=im, nv=nv, coil=c0, sim=simulate(S, phs))
    print(f"slice {sli} done", flush=True)
    return rows, flat, keep


def simulate(S, phs, rep=2, amp=2.0, nrep=6):
    rng = np.random.default_rng(1)
    T = C.to_img(full_k({p: correct(S[(rep, p)], S[(rep, R.CENTRAL)], "shared") for p in phs}))
    v = R.walsh_weights(T)
    v = np.moveaxis(v / np.linalg.norm(v, axis=-1, keepdims=True), -1, 0)          # coil maps
    rho = (np.conj(v) * T).sum(0)
    yy = (np.arange(R.NPE) - R.NPE / 2) * 230 / R.NPE
    xx = (np.arange(2 * R.NB) - R.NB) * 230 / R.NB
    Y, X = np.meshgrid(yy, xx, indexing="ij")
    a = np.abs(rho)
    head = a > 0.15 * np.percentile(a, 99)
    cols = np.flatnonzero(head.any(0))
    cy, cx = yy[head.any(1)].mean(), xx[cols[int(0.8 * len(cols))]]               # lateral, inside the head
    lin = np.flatnonzero(G["wy_rect"])
    c0 = C.START[R.CENTRAL]
    noise = lambda sh: ((rng.standard_normal(sh) + 1j * rng.standard_normal(sh)) / np.sqrt(2)).astype(np.complex64)
    rss = lambda K: np.sqrt((np.abs(C.to_img(K)) ** 2).sum(0))
    seg = lambda K, p: K[..., C.START[p]:C.START[p] + R.NSD]
    kt = C.to_k(v * rho)
    truth = rss(full_k({p: seg(kt, p) for p in phs}))
    res = []
    for fwhm in (80, 40, 20, 10, 5):
        blob = np.exp(-4 * np.log(2) * ((Y - cy) ** 2 + (X - cx) ** 2) / fwhm ** 2)
        roi = head & (blob > 0.25)
        for n in range(nrep):
            sg = rng.permutation([1, -1, 1, -1])[:len(phs)] * rng.uniform(0.7, 1, len(phs))
            for ns in (0, 1):
                x = {}
                for p, q in zip(phs, sg):
                    ph = np.exp(1j * amp * q * blob)
                    K = seg(C.to_k(v * rho * ph), p) + ns * noise((R.NCH, R.NPE, R.NSD))
                    k = C.to_k(v * np.conj(rho * ph))[..., c0:c0 + R.NSD]
                    Kn = np.zeros_like(k)
                    Kn[:, lin] = (k + ns * noise(k.shape))[:, lin]
                    nav, navs = windows(Kn)
                    x[p] = dict(K=K, nav=nav, navs=navs)
                for m in METHODS:
                    e = rss(full_k({p: correct(x[p], x[R.CENTRAL], m, v[..., ::2]) for p in phs})) - truth
                    res.append(dict(fwhm_mm=fwhm, noise=ns, rep=n, method=m,
                                    nrmse=float(np.sqrt((e[roi] ** 2).mean() / (truth[roi] ** 2).mean()))))
    return res


if __name__ == "__main__":
    dat, table, rdir, outdir = sys.argv[1:5]
    nw = int(sys.argv[5]) if len(sys.argv) > 5 else 6
    os.makedirs(outdir, exist_ok=True)
    order = pd.read_csv(f"{rdir}/shot_table.csv").groupby("slice_spatial").Sli.first()
    slices = [int(x) for x in order.values]
    if os.environ.get("SLICES"):                      # debugging subset (spatial indices)
        slices = [int(order[int(x)]) for x in os.environ["SLICES"].split(",")]
    with ProcessPoolExecutor(nw, initializer=init, initargs=(int(order[FIGSLICE]), dat, table, rdir)) as ex:
        out = list(ex.map(work, slices))
    ov = pd.DataFrame([r for o in out for r in o[0]])
    ov.to_csv(f"{outdir}/overlap_coilwise.csv", index=False)
    ov["vol"] = np.where(ov.Rep == 0, "b0", "b1000")
    agree = lambda g: g.num.sum() / np.sqrt(g.ea.sum() * g.eb.sum())
    print("overlap agreement, 32 physical coils:")
    print(ov.groupby(["method", "vol"])[["num", "ea", "eb"]].apply(agree).unstack().loc[list(METHODS)].round(3))
    per = ov[ov.Rep > 0].groupby(["Sli", "method"])[["num", "ea", "eb"]].apply(agree).unstack()
    print("b1000, slices where percoil > shared:", int((per.percoil > per.shared).sum()), "of", len(per))
    fl = pd.DataFrame([r for o in out for r in o[1]])
    fl.to_csv(f"{outdir}/flat_phase.csv", index=False)
    print("phase coherence (1 = identical), signal weighted, by volume:")
    print(fl.groupby("Rep").apply(lambda g: pd.Series({c: np.average(g[c], weights=g.weight) for c in fl.columns[3:]}),
                                  include_groups=False).round(3))
    keep = [o[2] for o in out if o[2] is not None]
    if keep:
        k = keep[0]
        sim = pd.DataFrame(k["sim"])
        sim.to_csv(f"{outdir}/sim_local_phase.csv", index=False)
        print("simulation, error in the affected region (nRMSE):")
        print(sim.groupby(["noise", "fwhm_mm", "method"]).nrmse.mean().unstack()[list(METHODS)].round(3))
        np.savez(f"{outdir}/figdata.npz", im=np.stack(list(k["im"].values())), nv=np.stack(list(k["nv"].values())),
                 coil=k["coil"])
    print("saved", outdir)
