#!/usr/bin/env python3
"""Complex RESOLVE reconstruction of a diffusion TIME SERIES with the Porter & Heidemann 2009 navigator
correction (flat phase). Protocol independent: matrix, segments, ADC timing, coils and geometry are
read from the twix header; the k-space grid is MEASURED in every file (calibrate()).

Differences to analysis_04 (MID233): any number of segments / volumes, non-integer segment step, physical
coils by default (--ncc 0; each coil corrected with its own navigator), coil weights and phase reference
from the average of all b0 volumes.

Steps
  0. calibrate(): gradient delay = value at which the odd/even phase slope of the unblipped phase
     correction echoes vanishes; k-space width of the ADC from the shift between neighbouring segments
     that maximises their agreement at the lowest b-value (nominal step: (NB - W) / (nseg - 1) px, W = samples / 4).
  1. prewhitening, regridding of the sinusoidal ramp sampling onto the global kx grid (0.5 px), odd/even phase.
  2. GRAPPA along PE for every segment and navigator (kernel from the separate EPI reference scan).
  3. Porter: segment zero filled 2x along kx, multiplied in image space by the unit-magnitude navigator
     image of the same coil and shot (Hanning along kx). The navigator phase is conjugated by its
     refocusing pulse, so object + motion phase cancel and 2 x coil phase remains.
  4. reacquired shots: 'best' uses the copy with the highest navigator concentration Q,
     'first' ignores reacquisitions (keeps the timing of the series clean).
  5. segments joined with cross-fades in the overlap; missing readout segments: zero filled (zf) or POCS.
  6. coil combination with Walsh weights from the complex b0 mean; the smooth phase of the b0 mean is
     removed from all volumes, and one constant phase per slice and volume (saved in phase_offsets.csv).
Outputs in <outdir>: <variant>_<pf>_{mag,phase}.nii.gz (4D, acquisition order), grid.json, overlap.csv,
shot_table.csv, phase_offsets.csv
Usage: python3 -I analysis_11_recon_timeseries.py <meas.dat> <mdh dir> <outdir> [--workers 5] [--ncc 0]
       [--method porter|nonav] [--slices 7,8] [--reps 4]
"""
import argparse
import json
import os
import re
import struct
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analysis_04_recon_resolve as R  # noqa: E402  (load, FFTs, GRAPPA, Walsh, phase-correction fit)

import nibabel as nib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.interpolate import CubicSpline  # noqa: E402
from scipy.optimize import brentq  # noqa: E402

EDGE = 3                                              # unreliable samples at each segment edge
W = NSD = PAD = None                                  # segment grid, see set_width()
P, G = {}, {}                                         # protocol, worker state


def set_width(ns):
    """segment grid from the samples per readout (4x oversampled): width W (px), 2x OS samples, padding."""
    global W, NSD, PAD
    assert ns % 8 == 0, f"{ns} samples per readout not supported"
    W, NSD, PAD = ns // 4, ns // 2, ns // 4
    R.NS, R.XH = ns, np.arange(ns) - ns / 2


# ---------------------------------------------------------------- protocol
def protocol(mdh_dir):
    txt = open(f"{mdh_dir}/protocol_header.txt", encoding="latin1").read()

    def yap(key, default=0.0):
        m = re.search(r"^" + re.escape(key) + r"\s*=\s*(\S+)", txt, re.M)
        return float(m.group(1)) if m else default

    def ice(key):
        m = re.search(r'"' + key + r'">\s*\{\s*(\S+)', txt)
        return float(m.group(1))

    p = dict(NB=int(yap("sKSpace.lBaseResolution")), nseg=int(yap("sFastImaging.lReadoutSegments")),
             fov_ro=yap("sSliceArray.asSlice[0].dReadoutFOV"), fov_pe=yap("sSliceArray.asSlice[0].dPhaseFOV"),
             lobe=ice("alRegridRampupTime") + ice("alRegridFlattopTime") + ice("alRegridRampdownTime"),
             delay=ice("alRegridDelaySamplesTime"), adc=ice("aflRegridADCDuration"),
             rot=yap("sSliceArray.asSlice[0].dInPlaneRot"),
             nrm=[yap(f"sSliceArray.asSlice[0].sNormal.d{x}") for x in ("Sag", "Cor", "Tra")])
    assert ice("alRegridFlattopTime") == 0, "only purely sinusoidal lobes implemented"
    p["NPE"] = int(round(p["NB"] * p["fov_pe"] / p["fov_ro"] * yap("sKSpace.dPhaseResolution", 1.0) / 2) * 2)
    accel = int(yap("sPat.lAccelFactPE", 1))
    if accel != 3:
        sys.exit(f"ERROR: GRAPPA factor {accel} is not implemented (only 3)")
    p["central"] = p["nseg"] // 2
    return p


# ---------------------------------------------------------------- regridding
def u_meas(ns, delay_us):
    """k position (0..2 = full lobe) of the ADC samples for normal and time-reversed REFLECT lines."""
    tt = P["delay"] + (np.arange(ns) + 0.5) * P["adc"] / ns - delay_us
    c = np.cos(np.pi * tt / P["lobe"])
    return 1 - c, (1 + c)[::-1]


def regrid(ns, delay_us, u):
    """two matrices (u, ns): normal / REFLECT lines onto positions u; zero outside the sampled range."""
    out = []
    for k in u_meas(ns, delay_us):
        m = CubicSpline(k, np.eye(ns), axis=0)(u)
        dk = np.diff(k).max()
        m[(u < k[0] - dk / 2) | (u > k[-1] + dk / 2)] = 0
        out.append(m.astype(np.float32))
    return out


def grid_u(p, px_per_u):
    """(first global sample, positions u) of the 144 samples (0.25 px) of segment p on the global grid."""
    c = (p - P["central"]) * P["step"] * 4            # centre in 0.25-px samples relative to kx = 0
    s = 2 * int(round((c - 2 * W) / 2))               # even, so that the 2x OS grid is integer
    return P["NB"] + s // 2, 1 + (s + np.arange(4 * W) - c) / 4 / px_per_u


def read(f, rows, white, mats):
    x = R.read_raw(f, rows, P["ns"])
    r = rows.reflect.values
    x[r] = x[r, :, ::-1]
    x = np.einsum("ij,njs->nis", white, x)
    y = np.empty(x.shape[:2] + (mats[0].shape[0],), np.complex64)
    y[~r], y[r] = x[~r] @ mats[0].T, x[r] @ mats[1].T
    return y


def pc_fit(f, d, white, mats, eco):
    """odd/even phase of the phase-correction echoes pooled over coherent slices; None if they are only noise."""
    keep = []
    for s in sorted(d[d.kind == "PC"].Sli.unique()):
        x = d[(d.Sli == s) & (d.kind == "PC") & (d.Eco == eco)].sort_values("Seg")
        c = R.pc_corr(read(f, x, white, mats), x.reflect.values)
        if abs((c * np.exp(-1j * R.fit_pc(c)[0])).sum()) / abs(c).sum() >= 0.7:
            keep.append(c)
    return R.fit_pc(sum(keep)) + (len(keep),) if len(keep) >= min(3, d.Sli[d.kind == "PC"].nunique()) else None


def pc_phases(f, d, white, mats):
    """odd/even phase for imaging and navigator echoes. In some scans the navigator echoes of the
    phase-correction scan contain only noise: the imaging estimate (same readout gradient) is used then."""
    img, nav = [pc_fit(f, d, white, mats, e) for e in (0, 1)]
    if img is None:
        sys.exit("ERROR: no usable phase-correction echoes")
    return [img[0], (nav or img)[0]]


def reference_b(shots):
    """lowest b-value of the series: reference for the k-space grid, coil weights and smooth phase."""
    return shots.b.min()


# ---------------------------------------------------------------- helpers
def to_img(k):
    return R.ifftc(R.ifftc(k, 1), 2)


def to_k(im):
    return R.fftc(R.fftc(im, 1), 2)


def pad(k):
    return np.pad(k, ((0, 0), (0, 0), (PAD, PAD)))


def unit(z):
    return z / np.maximum(np.abs(z), 1e-20)


def ref_data(f, ds, white, mats, ph, ncc):
    rr = ds[ds.kind == "REF"].sort_values("Lin")
    k = R.pc_and_decimate(read(f, rr, white, mats), rr.reflect.values, ph).transpose(1, 0, 2)
    U = None
    if ncc:
        U = np.linalg.svd(k.reshape(len(k), -1), full_matrices=False)[0][:, :ncc].conj().T
        k = np.tensordot(U, k, 1)
    return k, U


def echo_train(f, x, white, mats, ph, U, ref, cache):
    """GRAPPA'd k-space (coil, NPE, NSD) of one imaging or navigator echo train + measured-line energy."""
    k = R.pc_and_decimate(read(f, x, white, mats), x.reflect.values, ph).transpose(1, 0, 2)
    if U is not None:
        k = np.tensordot(U, k, 1)
    K = np.zeros((k.shape[0], P["NPE"], NSD), np.complex64)
    K[:, x.Lin.values] = k
    return R.grappa_apply(K, x.Lin.values, ref, cache), (np.abs(K) ** 2).sum(0)


def porter(K, Kn):
    """segment k-space corrected with the normalised navigator of the same coil (full phase)."""
    nav = unit(to_img(pad(Kn * np.hanning(NSD))))
    return to_k(to_img(pad(K)) * nav)[..., PAD:-PAD]


def shot_rows(ds, shot):
    g = ds[ds.shot == shot]
    return g[g.kind == "IMG"].sort_values("Seg"), g[g.kind == "NAV"].sort_values("Seg")


# ---------------------------------------------------------------- k-space grid
def calibrate(dat, d, shots, white, n_slices=3, n_vol=3):
    with open(dat, "rb") as f:
        def slope(dl, eco):
            u = 1 + (np.arange(P["ns"]) + 0.5 - P["ns"] / 2) * U0 / P["ns"]
            fit = pc_fit(f, d, white, regrid(P["ns"], dl, u), eco)
            if fit is None:
                raise ValueError("incoherent phase-correction echoes")
            return fit[2]

        U0 = float(np.ptp(u_meas(P["ns"], 0.0)[0])) * P["ns"] / (P["ns"] - 1) # ~ADC range in u
        delay = brentq(slope, -15, 15, args=(0,), xtol=0.02)
        try:
            delay_nav = brentq(slope, -15, 15, args=(1,), xtol=0.02)     # only a consistency check
        except ValueError:
            delay_nav = None
            print("navigator echoes of the phase-correction scan are too noisy: using the imaging echoes")
        # segment spacing on a provisional grid
        u = 1 + (np.arange(4 * W) + 0.5 - 2 * W) * U0 / (4 * W)
        mats = regrid(P["ns"], delay, u)
        ph = pc_phases(f, d, white, mats)
        sl = sorted(d[d.kind == "IMG"].Sli.unique())
        sl = [sl[int(i)] for i in np.linspace(0.2, 0.8, n_slices) * (len(sl) - 1)]
        phs = [int(p) for p in sorted(shots.Phs.unique())]
        b0 = sorted(shots[shots.b == reference_b(shots)].Rep.unique())[:n_vol]
        nominal = P["step"] * 2                       # search -14 % .. +6 % around the nominal spacing
        S = np.arange(round(0.86 * nominal), min(1.06 * nominal, NSD - 4 * EDGE - 2), 0.1)
        num = {p: np.zeros(len(S)) for p in phs[:-1]}
        ea, eb = {p: np.zeros(len(S)) for p in num}, {p: np.zeros(len(S)) for p in num}
        energy = {p: 0.0 for p in phs}
        n = np.arange(NSD)
        for s in sl:
            ds = d[d.Sli == s]
            ref, U = ref_data(f, ds, white, mats, ph[0], 16)
            cache = {}
            for r in b0:
                seg = {}
                for p in phs:
                    sh = shots[(shots.Sli == s) & (shots.Rep == r) & (shots.Phs == p)].sort_values("t_s").shot.iloc[0]
                    gi, gn = shot_rows(ds, sh)
                    K = echo_train(f, gi, white, mats, ph[0], U, ref, cache)[0]
                    seg[p] = porter(K, echo_train(f, gn, white, mats, ph[1], U, ref, cache)[0])
                    energy[p] += float((np.abs(K) ** 2).sum())
                for p in num:
                    spl = CubicSpline(n, seg[p + 1], axis=2)
                    for i, si in enumerate(S):
                        m = n[(n - si >= 2 * EDGE) & (n <= NSD - 1 - 2 * EDGE)]
                        a, b = seg[p][..., m], spl(m - si)
                        num[p][i] += np.vdot(a, b).real
                        ea[p][i] += (np.abs(a) ** 2).sum()
                        eb[p][i] += (np.abs(b) ** 2).sum()
    curve = {p: num[p] / np.sqrt(ea[p] * eb[p]) for p in num}
    best = {int(p): float(S[c.argmax()]) for p, c in curve.items()}
    total = sum(num.values()) / np.sqrt(sum(ea.values()) * sum(eb.values()))
    shift = float(S[total.argmax()])
    adc_px = P["step"] / shift * NSD                  # k-space covered by the ADC (px)
    g = dict(delay_us=delay, delay_nav_us=delay_nav, shift_samples=shift, shift_per_interface=best,
             adc_px=adc_px, px_per_u=adc_px / U0, lobe_px=2 * adc_px / U0,
             segment_energy={int(p): e / max(energy.values()) for p, e in energy.items()},
             agreement_at_best=float(total.max()))
    print("k-space grid:", json.dumps(g, indent=1), flush=True)
    if max(energy, key=energy.get) != P["central"]:
        sys.exit("ERROR: the central segment is not the strongest one, segment order not understood")
    if total.argmax() in (0, len(S) - 1) or total.max() < 0.5:
        sys.exit("ERROR: neighbouring segments do not match, k-space grid could not be measured")
    return g


# ---------------------------------------------------------------- one slice
def init(dat, mdh_dir, grid, method, ncc, nrep):
    d, shots = R.load(dat, f"{mdh_dir}/mdh_table.csv")
    setup(d, mdh_dir)
    white = whitening(dat, d)
    mats = {p: regrid(P["ns"], grid["delay_us"], grid_u(p, grid["px_per_u"])[1]) for p in sorted(shots.Phs.unique())}
    with open(dat, "rb") as f:
        ph = pc_phases(f, d, white, mats[P["central"]])
    if nrep:
        shots = shots[shots.Rep < nrep]
    G.update(dat=dat, d=d, shots=shots, white=white, mats=mats, ph=ph, method=method, ncc=ncc,
             start={p: grid_u(p, grid["px_per_u"])[0] for p in mats})


def setup(d, mdh_dir):
    P.update(protocol(mdh_dir))
    a = d[d.kind == "IMG"].iloc[0]
    P.update(ns=int(a.samples), nch=int(a.channels))
    R.NCH = P["nch"]
    set_width(P["ns"])
    P["step"] = (P["NB"] - W) / (P["nseg"] - 1)       # px between segment centres


def whitening(dat, d):
    nz = d[(d.kind == "NOISE") & ~d.fl.str.contains("RTFEEDBACK")]       # RTFEEDBACK ones contain signal
    with open(dat, "rb") as f:
        n = np.concatenate(list(R.read_raw(f, nz, int(nz.samples.iloc[0]))), axis=1)
    return np.linalg.inv(np.linalg.cholesky(n @ n.conj().T / n.shape[1])).astype(np.complex64)


def join(segs):
    """cross-fade the segments on the global grid; returns k-space and the end of the sampled range."""
    phs, st = sorted(segs), G["start"]
    K = np.zeros(segs[phs[0]].shape[:2] + (2 * P["NB"],), np.complex64)
    w = {p: np.ones(NSD) for p in phs}
    for p in phs[:-1]:
        ov = st[p] + NSD - st[p + 1]
        r = np.clip((np.arange(ov) + 0.5 - EDGE) / (ov - 2 * EDGE), 0, 1)
        w[p][-ov:], w[p + 1][:ov] = 1 - r, r
    for p in phs:
        lo = max(0, -st[p])
        hi = min(NSD, 2 * P["NB"] - st[p])
        K[..., st[p] + lo:st[p] + hi] += (segs[p] * w[p])[..., lo:hi]
    last = min(st[phs[-1]] + NSD, 2 * P["NB"])
    if last < 2 * P["NB"]:
        K[..., last - EDGE:] = 0
        last -= EDGE
    return K, last


def images(K, last):
    c = slice(P["NB"] // 2, P["NB"] // 2 + P["NB"])
    return dict(zf=to_img(K)[..., c], pocs=(R.pocs_kx(K, last) if last < K.shape[-1] else to_img(K))[..., c])


def work(sli):
    d, shots = G["d"], G["shots"]
    ds, sh = d[d.Sli == sli], shots[shots.Sli == sli]
    reps, phs = sorted(sh.Rep.unique()), sorted(sh.Phs.unique())
    cen, st = P["central"], G["start"]
    coil, rows, orow = {"best": {}, "first": {}}, [], []
    with open(G["dat"], "rb") as f:
        ref, U = ref_data(f, ds, G["white"], G["mats"][cen], G["ph"][0], G["ncc"])
        cache = {}
        lin = np.sort(ds[ds.kind == "NAV"].Lin.unique())
        qw = np.exp(-0.5 * (((np.arange(P["NPE"]) - P["NPE"] // 2) / 6.0)[:, None] ** 2
                            + ((np.arange(NSD) - W) / 6.0)[None] ** 2))
        for r in reps:
            segs = {"best": {}, "first": {}}
            for p in phs:
                g = sh[(sh.Rep == r) & (sh.Phs == p)].sort_values("t_s")
                cand = []
                for x in g.itertuples():
                    gi, gn = shot_rows(ds, x.shot)
                    Kn, e = echo_train(f, gn, G["white"], G["mats"][cen], G["ph"][1], U, ref, cache)
                    K, _ = echo_train(f, gi, G["white"], G["mats"][p], G["ph"][0], U, ref, cache)
                    q = float((e * qw).sum() / e.sum())
                    if G["method"] == "porter":
                        Kn[:, :lin.min()] = 0
                        Kn[:, lin.max() + 3:] = 0
                        K = porter(K, Kn)
                    cand.append((q, K))
                    rows.append(dict(shot=x.shot, Rep=r, b=x.b, Phs=p, Sli=sli, t_s=x.t_s, copy=x.copy,
                                     ncopies=len(g), Q=q, nav_energy=float(e.sum())))
                segs["first"][p] = cand[0][1]
                segs["best"][p] = max(cand, key=lambda c: c[0])[1]
            for a, b in zip(phs[:-1], phs[1:]):       # agreement of the overlaps ('best')
                ov = st[a] + NSD - st[b]
                x, y = segs["best"][a][..., NSD - ov + EDGE:NSD - EDGE], segs["best"][b][..., EDGE:ov - EDGE]
                orow.append(dict(Sli=sli, Rep=r, interface=f"{a}-{b}", num=float(np.vdot(x, y).real),
                                 ea=float((np.abs(x) ** 2).sum()), eb=float((np.abs(y) ** 2).sum())))
            coil["best"][r] = images(*join(segs["best"]))
            same = all(segs["best"][p] is segs["first"][p] for p in phs)
            coil["first"][r] = coil["best"][r] if same else images(*join(segs["first"]))
    # coil combination from the complex b0 mean
    b0 = sorted(sh[sh.b == reference_b(sh)].Rep.unique())
    ref0 = coil["best"][b0[0]]["zf"]
    mean = np.zeros_like(ref0)
    for r in b0:
        c = coil["best"][r]["zf"]
        mean += c * np.exp(-1j * np.angle(np.vdot(ref0, c)))
    v = R.walsh_weights(mean)
    v = np.moveaxis(v / np.linalg.norm(v, axis=-1, keepdims=True), -1, 0)
    k = to_k(mean)
    wy, wx = np.zeros(P["NPE"]), np.zeros(P["NB"])
    wy[lin.min():lin.max() + 3] = np.hamming(lin.max() + 3 - lin.min())
    wx[P["NB"] // 2 - W // 2:P["NB"] // 2 + W // 2] = np.hamming(W)
    ph0 = np.conj(unit((np.conj(v) * to_img(k * wy[None, :, None] * wx)).sum(0)))
    b0mag = np.abs((np.conj(v) * mean).sum(0))
    res, off = {}, []
    for var in coil:
        for pf in ("zf", "pocs"):
            vol = np.stack([(np.conj(v) * coil[var][r][pf]).sum(0) * ph0 for r in reps])
            c = np.angle((vol * b0mag).sum((1, 2)))
            res[f"{var}_{pf}"] = (vol * np.exp(-1j * c)[:, None, None]).astype(np.complex64)
            off += [dict(Sli=sli, Rep=r, variant=var, pf=pf, offset_rad=x) for r, x in zip(reps, c)]
    print(f"slice {sli} done", flush=True)
    return sli, res, rows, orow, off


# ---------------------------------------------------------------- geometry (as in analysis_04)
def affine(dat, d, slices):
    pos = []
    with open(dat, "rb") as f:
        for s in slices:
            f.seek(int(d[(d.Sli == s) & (d.kind == "IMG")].offset.iloc[0]) + 100)
            pos.append(struct.unpack("<3f", f.read(12)))
    pos, nrm = np.array(pos), np.array(P["nrm"])
    m = int(np.argmax(np.abs(nrm)))
    gp = np.array({0: [-nrm[1], nrm[0], 0], 1: [nrm[1], -nrm[0], 0], 2: [0, nrm[2], -nrm[1]]}[m])
    gp = gp / np.linalg.norm(gp)
    gr = np.cross(gp, nrm)
    ph = np.cos(P["rot"]) * gp - np.sin(P["rot"]) * gr
    rd = np.sin(P["rot"]) * gp + np.cos(P["rot"]) * gr
    order = np.argsort(pos @ nrm)
    dz = np.diff((pos @ nrm)[order]).mean() if len(slices) > 1 else 1.0
    dx, dy = P["fov_ro"] / P["NB"], P["fov_pe"] / P["NPE"]
    a = np.eye(4)
    a[:3, 0], a[:3, 1], a[:3, 2] = rd * dx, -ph * dy, nrm * dz
    a[:3, 3] = pos[order][0] - P["NB"] / 2 * dx * rd + P["NPE"] / 2 * dy * ph
    return np.diag([-1, -1, 1, 1]) @ a, order


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dat")
    ap.add_argument("mdh_dir")
    ap.add_argument("outdir")
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--ncc", type=int, default=0, help="virtual coils (0: all physical coils)")
    ap.add_argument("--method", choices=["porter", "nonav"], default="porter")
    ap.add_argument("--slices", default="", help="debugging: comma-separated Sli counters")
    ap.add_argument("--reps", type=int, default=0, help="debugging: only the first n volumes")
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    d, shots = R.load(a.dat, f"{a.mdh_dir}/mdh_table.csv")
    setup(d, a.mdh_dir)
    print("protocol:", P)
    gf = f"{a.outdir}/grid.json"
    if os.path.exists(gf):
        grid = json.load(open(gf))
    else:
        grid = calibrate(a.dat, d, shots, whitening(a.dat, d))
        json.dump(grid, open(gf, "w"), indent=1)
    slices = sorted(int(s) for s in d[d.kind == "IMG"].Sli.unique())
    if a.slices:
        slices = [int(s) for s in a.slices.split(",")]
    with ProcessPoolExecutor(a.workers, initializer=init,
                             initargs=(a.dat, a.mdh_dir, grid, a.method, a.ncc, a.reps)) as ex:
        out = list(ex.map(work, slices))
    aff, order = affine(a.dat, d, slices)
    vt = shots.sort_values("t_s").groupby("Rep").t_s.first()
    tr = float(np.median(np.diff(vt))) if len(vt) > 1 else 0.0
    for key in out[0][1]:
        c = np.stack([out[i][1][key] for i in order], -1).transpose(2, 1, 3, 0)     # (RO, PE, z, vol)
        for nm, x in (("mag", np.abs(c)), ("phase", np.angle(c))):
            img = nib.Nifti1Image(x.astype(np.float32), aff)
            img.header.set_xyzt_units("mm", "sec")
            img.header["pixdim"][4] = tr
            nib.save(img, f"{a.outdir}/{key}_{nm}.nii.gz")
    for i, nm in ((2, "shot_table"), (3, "overlap"), (4, "phase_offsets")):
        pd.DataFrame([r for o in out for r in o[i]]).to_csv(f"{a.outdir}/{nm}.csv", index=False)
    o = pd.DataFrame([r for x in out for r in x[3]]).merge(shots.groupby("Rep").b.first().reset_index(), on="Rep")
    agree = lambda g: g.num.sum() / np.sqrt(g.ea.sum() * g.eb.sum())
    print("overlap agreement:\n", o.groupby(["b", "interface"])[["num", "ea", "eb"]].apply(agree).unstack().round(3))
    print("saved", a.outdir)


if __name__ == "__main__":
    main()
