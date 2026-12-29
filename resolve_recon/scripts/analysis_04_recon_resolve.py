#!/usr/bin/env python3
"""Offline complex RESOLVE reconstruction (MID233 / MID246):
magnitude and phase of all diffusion volumes, using the redundant (reacquired) shots.

Acquisition (decoded in analysis_03): 4 volumes (b0, b1000 x 3 trace directions), 5 readout
segments of 36 px (27 px step) of which 4 are acquired (Phs 0..3, Phs 2 = central kx; readout
partial Fourier 7/8 skips the +2 segment), 36 echoes / shot (GRAPPA R=3, 108 lines), 2D navigator
(Eco 1: 22 echoes, central kx segment, Lin 21..84), ~20 % of the shots reacquired at the end.

Per slice
  1. Read, noise-prewhiten (576-sample noise-adjust scan), time-reverse REFLECT lines, regrid the
     sinusoidal ramp sampling (lobe 320 us, ADC 230.4 us from 45 us, 144 samples) on the MEASURED
     k-space grid (gradient delay -4.75 us, ADC covers 36/1.0235 px; estimated for MID233 from the
     phase-correction echoes and the b0 segment overlaps; --grid nominal = header values, segments
     then do not fit together), decimate to 2x readout oversampling, coil-compress 32 -> NCC (SVD of the GRAPPA reference lines).
  2. EPI odd/even phase correction (const + linear) from the phase-correction scan, pooled over
     the slices where a linear phase model fits (coherence >= 0.7); separate estimates for the
     imaging and navigator echo trains. The navigator PC echoes often carry no signal - if fewer
     than 3 slices are coherent, the imaging-echo estimate is used for the navigator.
  3. GRAPPA R = 3 (kernel from the 36 reference lines) for every segment and every navigator.
  4. Navigator phase correction (Porter & Heidemann 2009): every segment shot is transformed to
     (low-resolution) image space and multiplied by exp(-i dphi), where dphi is the shot-to-shot
     phase. The navigator is acquired after an additional refocusing pulse, which conjugates the
     phase: dphi = -angle(sum_coils nav_shot * conj(nav_ref)) (Hamming-windowed navigator images;
     verified in analysis_06: imaging vs navigator phase agree 0.92-0.98 with the conjugate,
     0.04-0.83 without); nav_ref = navigator of the chosen central-segment shot of the volume. Each volume therefore keeps the
     phase of its own central-segment shot; shot-to-shot (motion) phase is removed and the
     constant navigator/imaging TE difference and coil phases cancel. The segment is zero filled
     2x along kx before the multiplication (as in the paper; --no-pad to disable), so that signal
     shifted by the phase does not wrap around the segment edges.
  5. Redundant shots. Navigator quality Q = fraction of the measured navigator k-space energy
     within a Gaussian (sigma 6 lines x 3 px) around the k-space centre. Bulk-motion phase
     gradients shift / spread the navigator echo -> Q drops. Q is scale-free: the total navigator
     energy drifts by ~10 % over the scan (b0 reacquisitions 50 s later are 10 % weaker), which
     would bias a comparison of copies acquired at different times. Variants:
       first  first acquisition of every shot (ignores reacquisitions)
       last   last acquisition (= scanner behaviour: reacquired data replace the originals)
       best   acquisition with the highest Q
       wavg   Q^2-weighted complex average (after step 4) of all acquisitions with
              Q >= 0.9 max(Q) of that (volume, segment, slice)
  6. Segments placed on a 288-sample kx grid (144 px, 2x OS) with linear cross-fades in the
     9-px overlaps (3 unreliable samples at each segment edge excluded); missing +2 segment zero filled (default) or filled by POCS along kx (--pf pocs).
     Extra variant 'nonav': best shots without navigator correction (diagnostic).
  7. Image, crop readout OS -> 108 (PE) x 144 (RO). Coil combination: Walsh adaptive weights per
     slice from the b0 volume, applied to all volumes (phase relative to virtual coil 0, same for
     all volumes) + root-sum-of-squares.

Outputs in <outdir>: resolve_<variant>_{mag,phase,rss}.nii.gz (144 x 108 x nslice x 4),
volumes/ (best variant, one file per volume), shot_table.csv, recon_log.csv, recon.npz (complex).
Usage: python3 -I analysis_04_recon_resolve.py <meas.dat> <mdh_table.csv> <outdir>
                [--pf pocs|zf] [--nav-sign 1|-1] [--grid measured|nominal] [--no-pad] [--tag _x]
"""
import os
import struct
import sys

import nibabel as nib
import numpy as np
import pandas as pd
from scipy.interpolate import CubicSpline
from scipy.ndimage import uniform_filter

NB, NPE, NSEGTOT, W, STEP = 144, 108, 5, 36, 27     # base res, PE lines, segments, width, step (px)
NS = 144                                            # samples per ADC (4x OS of a 36-px segment)
NSD = NS // 2                                       # after decimation to 2x OS
NCH, NCC = 32, 16
CENTRAL = 2                                         # Phs index of the central kx segment
VARIANTS = ("first", "last", "best", "wavg", "nonav")
DELAY, SCALE = -4.75, 1.0235                        # measured readout geometry (us, -)
EDGE = 3                                            # unreliable samples at each segment edge
PAD = NSD // 2                                      # kx zero filling before the navigator correction

# ---------------------------------------------------------------- MDH + offsets
def load(dat, table):
    """scan-header table with byte offsets, ADC kinds and shot numbers; one row per imaging shot."""
    d = pd.read_csv(table)
    d["fl"] = d["flags"].fillna("")
    with open(dat, "rb") as f:
        _, count = struct.unpack("<II", f.read(8))
        ents = [struct.unpack("<IIQQ", f.read(152)[:24]) for _ in range(count)]
        off = ents[-1][2]
        f.seek(off)
        pos = off + struct.unpack("<I", f.read(4))[0]
        offsets = []
        for _ in range(len(d)):
            f.seek(pos)
            offsets.append(pos)
            pos += struct.unpack("<I", f.read(4))[0] & 0x1FFFFFF
    d["offset"] = offsets
    d["reflect"] = d.fl.str.contains("REFLECT")
    d["kind"] = np.select(
        [d.fl.str.contains("NOISEADJ"), d.fl.str.contains("PATREFSCAN"), d.fl.str.contains("PHASCOR"),
         d.fl.str.contains("RTFEEDBACK") & (d.Eco == 1)], ["NOISE", "REF", "PC", "NAV"], "IMG")
    d.loc[d.samples == 0, "kind"] = "NONE"
    t0 = d[d.samples > 0].timestamp_ms.min()
    d["t_s"] = (d.timestamp_ms - t0) / 1000

    # shots: imaging echo train (Seg 0..35) followed by its navigator
    sh = d[d.kind.isin(["IMG", "NAV"])].sort_values("idx").copy()
    sh["shot"] = ((sh.kind == "IMG") & (sh.Seg == 0)).cumsum()
    d["shot"] = sh.shot
    shots = sh[sh.kind == "IMG"].groupby("shot").agg(Rep=("Rep", "first"), Phs=("Phs", "first"),
                                                     Sli=("Sli", "first"), t_s=("t_s", "min")).reset_index()
    shots["copy"] = shots.sort_values("t_s").groupby(["Rep", "Phs", "Sli"]).cumcount()
    shots["ncopies"] = shots.groupby(["Rep", "Phs", "Sli"]).shot.transform("size")
    b = d[d.kind == "IMG"].ice_para.str.split(" ", expand=True)[[6, 7]].astype(int)
    d.loc[b.index, "b"] = b[6] - 16384
    d.loc[b.index, "dir"] = b[7]
    shots = shots.merge(d[d.kind == "IMG"].groupby("Rep").agg(b=("b", "first"), dir=("dir", "first")),
                        on="Rep")
    return d, shots


# ---------------------------------------------------------------- regridding
T_LOBE, T_DELAY, DWELL = 320.0, 45.0, 1.6
t = T_DELAY + (np.arange(NS) + 0.5) * DWELL
k_meas = 1 - np.cos(np.pi * t / T_LOBE)
k0 = 1 - np.cos(np.pi * T_DELAY / T_LOBE)
k1 = 1 - np.cos(np.pi * (T_DELAY + NS * DWELL) / T_LOBE)
k_uni = k0 + (np.arange(NS) + 0.5) * (k1 - k0) / NS
M = CubicSpline(k_meas, np.eye(NS), axis=0)(k_uni).astype(np.float32)   # (uni, meas)
GEOM = [M, M]                                       # regridding for normal / REFLECT lines


def set_geometry(delay_us=None, scale=1.0):
    """None: nominal grid (no gradient delay, ADC spans exactly 36 px). Otherwise the k trajectory
    is shifted by delay_us in time (mirrored for REFLECT lines) and the 144 uniform samples span
    scale x the ADC range. Grid points outside the sampled range are set to zero."""
    if delay_us is None:
        GEOM[:] = [M, M]
        return
    kp = 1 - np.cos(np.pi * (t - delay_us) / T_LOBE)
    kr = (1 + np.cos(np.pi * (t - delay_us) / T_LOBE))[::-1]
    half = (k1 - k0) / 2 * scale
    ku = 1 - half + (np.arange(NS) + 0.5) * 2 * half / NS
    for i, k in enumerate((kp, kr)):
        m = CubicSpline(k, np.eye(NS), axis=0)(ku)
        dk = np.diff(k).max()
        m[(ku < k[0] - dk / 2) | (ku > k[-1] + dk / 2)] = 0
        GEOM[i] = m.astype(np.float32)


set_geometry(DELAY, SCALE)


def fftc(x, axis):
    return np.fft.fftshift(np.fft.fft(np.fft.ifftshift(x, axes=axis), axis=axis, norm="ortho"), axes=axis)


def ifftc(x, axis):
    return np.fft.fftshift(np.fft.ifft(np.fft.ifftshift(x, axes=axis), axis=axis, norm="ortho"), axes=axis)


def read_raw(f, rows, ns=NS):
    out = np.empty((len(rows), NCH, ns), np.complex64)
    for n, o in enumerate(rows.offset.values):
        f.seek(int(o) + 192)
        buf = np.frombuffer(f.read(NCH * (32 + ns * 8)), np.uint8).reshape(NCH, 32 + ns * 8)
        out[n] = buf[:, 32:].copy().view(np.complex64)
    return out


def read_adcs(f, rows, W_white):
    """(n, ch, NS) prewhitened, REFLECT reversed, regridded to uniform kx (4x OS)."""
    x = read_raw(f, rows)
    r = rows.reflect.values
    x[r] = x[r, :, ::-1]
    x = np.einsum("ij,njs->nis", W_white, x)
    y = np.empty_like(x)
    y[~r], y[r] = x[~r] @ GEOM[0].T, x[r] @ GEOM[1].T
    return y


# ---------------------------------------------------------------- EPI phase correction
XH = np.arange(NS) - NS / 2


def pc_corr(pc, reflect):
    """pc (echoes, ch, NS) uniform k, unblipped -> correlation c(x) between reflected echoes and
    the mean of their non-reflected neighbours (hybrid space, summed over coils)."""
    h = ifftc(pc, -1)
    c = np.zeros(NS, np.complex128)
    for e in range(1, len(h) - 1):
        if reflect[e] and not reflect[e - 1] and not reflect[e + 1]:
            c += (np.conj(h[e]) * 0.5 * (h[e - 1] + h[e + 1])).sum(0)
    return c


def fit_pc(c):
    """const + linear phase(x) to apply to the reflected lines."""
    slope = np.angle((c[1:] * np.conj(c[:-1])).sum())
    const = np.angle((c * np.exp(-1j * slope * XH)).sum())
    return const + slope * XH, const, slope


def pc_and_decimate(k, reflect, phase):
    """apply odd/even correction in hybrid space, then decimate kx 4x -> 2x OS."""
    h = ifftc(k, -1)
    h[reflect] *= np.exp(1j * phase)[None, None, :]
    return fftc(h, -1)[..., ::2]


# ---------------------------------------------------------------- GRAPPA (generic edge patterns)
OFFS = (-3, 0, 3, 6)


def grappa_calib(ref, offs, lam=1e-3):
    cc, ny, nx = ref.shape
    ys = np.arange(3, ny - 6)
    S = np.stack([ref[:, ys + o][:, :, 2 + dx:nx - 2 + dx] for o in offs for dx in range(-2, 3)], 1)
    S = S.reshape(cc * len(offs) * 5, -1).T
    T = np.stack([ref[:, ys + m][:, :, 2:nx - 2] for m in (1, 2)], 1).reshape(cc * 2, -1).T
    A = S.conj().T @ S
    A += lam * np.trace(A).real / A.shape[0] * np.eye(A.shape[0])
    return np.linalg.solve(A, S.conj().T @ T).astype(np.complex64)


def grappa_apply(K, acq, ref, cache):
    """K (cc, ny, nx) with acquired lines acq; fills y+1, y+2 of every acquired y."""
    cc, ny, nx = K.shape
    Kp = np.pad(K, ((0, 0), (0, 0), (2, 2)))
    out = K.copy()
    aset = set(acq.tolist())
    groups = {}
    for y in acq:
        groups.setdefault(tuple(o for o in OFFS if (y + o) in aset), []).append(y)
    for offs, ys in groups.items():
        if offs not in cache:
            cache[offs] = grappa_calib(ref, offs)
        ys = np.array(ys)
        S = np.stack([Kp[:, ys + o][:, :, 2 + dx:nx + 2 + dx] for o in offs for dx in range(-2, 3)], 1)
        S = S.reshape(cc * len(offs) * 5, -1).T
        T = (S @ cache[offs]).T.reshape(cc, 2, len(ys), nx)
        for m in (1, 2):
            ok = ys + m < ny
            out[:, ys[ok] + m] = T[:, m - 1, ok]
    return out


# ---------------------------------------------------------------- navigator correction helpers
WIN_Y = np.zeros(NPE)
WIN_X = np.hamming(NSD)


def pad_kx(k, n=PAD):
    return np.pad(k, ((0, 0), (0, 0), (n, n)))


def nav_image(knav, pad=0):
    """GRAPPA'd navigator k-space (cc, NPE, NSD) -> windowed low-res image (cc, NPE, NSD + 2 pad)."""
    return ifftc(ifftc(pad_kx(knav * WIN_Y[None, :, None] * WIN_X[None, None, :], pad), 1), 2)


def walsh_weights(imgs, ks=7):
    cc = imgs.shape[0]
    Rm = np.empty(imgs.shape[1:] + (cc, cc), np.complex64)
    for i in range(cc):
        for j in range(i, cc):
            p = imgs[i] * np.conj(imgs[j])
            v = uniform_filter(p.real, ks) + 1j * uniform_filter(p.imag, ks)
            Rm[..., i, j] = v
            Rm[..., j, i] = np.conj(v)
    v = np.linalg.eigh(Rm)[1][..., -1]
    return v * np.exp(-1j * np.angle(v[..., :1]))


def pocs_kx(K, last, n_iter=8):
    """K (cc, NPE, 2*NB) with kx samples > last missing; POCS along kx."""
    nx = K.shape[-1]
    first_sym = nx - last
    w = np.zeros(nx)
    w[first_sym:last] = np.hamming(last - first_sym)
    ph = np.exp(1j * np.angle(ifftc(ifftc(K * w, 2), 1)))
    meas = np.zeros(nx, bool)
    meas[:last] = True
    Ki = K.copy()
    for _ in range(n_iter):
        im = np.abs(ifftc(ifftc(Ki, 2), 1)) * ph
        Ki = fftc(fftc(im, 1), 2)
        Ki[..., meas] = K[..., meas]
    return ifftc(ifftc(Ki, 2), 1)


# ---------------------------------------------------------------- main
def main(dat, table, outdir, pf="zf", nav_sign=-1, tag="", grid="measured", pad=PAD):
    set_geometry(*((DELAY, SCALE) if grid == "measured" else (None,)))
    edge = EDGE if grid == "measured" else 0
    d, shots = load(dat, table)
    os.makedirs(f"{outdir}/volumes{tag}", exist_ok=True)
    print(f"partial Fourier: {pf}; navigator phase sign: {nav_sign:+d}; k-space grid: {grid}; "
          f"kx padding before correction: {pad}; tag '{tag}'")
    with open(dat, "rb") as f:
        # the 1024-sample RTFEEDBACK|NOISEADJSCAN readouts are receiver-normalisation (RxNorm)
        # calibrations containing a reference signal - only the 576-sample scan is pure noise
        nz = d[(d.kind == "NOISE") & (d.samples == 576)]
        n = read_raw(f, nz, 576)[0]
    C = n @ n.conj().T / n.shape[1]
    W_white = np.linalg.inv(np.linalg.cholesky(C)).astype(np.complex64)
    print(f"noise covariance from {n.shape[1]} samples; condition {np.linalg.cond(C):.1f}")

    slices = sorted(d[d.kind == "IMG"].Sli.unique())
    if os.environ.get("SLICES"):                                         # debugging subset
        slices = [int(x) for x in os.environ["SLICES"].split(",")]
    reps = sorted(shots.Rep.unique())
    start = {p: NB + (p - CENTRAL) * STEP * 2 - W for p in range(NSEGTOT)}   # 2x OS sample index
    ov = (W - STEP) * 2                                                      # overlap (18 samples)
    ramp = np.clip((np.arange(ov) + 0.5 - edge) / (ov - 2 * edge), 0, 1)
    acq_phs = sorted(shots.Phs.unique())
    last_sample = start[max(acq_phs)] + NSD
    out = {v: np.zeros((len(reps), NPE, NB, len(slices)), np.complex64) for v in VARIANTS}
    rss = {v: np.zeros((len(reps), NPE, NB, len(slices)), np.float32) for v in VARIANTS}
    shot_rows, log = [], []

    # EPI odd/even phase correction: pooled over all slices (hardware delays, slice independent;
    # the per-slice estimates are noisy in the low-signal top/bottom slices - logged for reference)
    C_img, C_nav = {}, {}
    with open(dat, "rb") as f:
        for s in slices:
            ds = d[d.Sli == s]
            pce = ds[(ds.kind == "PC") & (ds.Eco == 0)].sort_values("Seg")
            pcn = ds[(ds.kind == "PC") & (ds.Eco == 1)].sort_values("Seg")
            C_img[s] = pc_corr(read_adcs(f, pce, W_white), pce.reflect.values)
            C_nav[s] = pc_corr(read_adcs(f, pcn, W_white), pcn.reflect.values)


    def coherence(c):
        """how well a const + linear phase explains c(x): |sum c e^-i phi| / sum |c| (0..1)."""
        return abs((c * np.exp(-1j * fit_pc(c)[0])).sum()) / abs(c).sum()


    R_img = {s: coherence(c) for s, c in C_img.items()}
    R_nav = {s: coherence(c) for s, c in C_nav.items()}
    good_img = [s for s in slices if R_img[s] >= 0.7]
    good_nav = [s for s in slices if R_nav[s] >= 0.7]
    ph_img, c0, c1 = fit_pc(sum(C_img[s] for s in good_img))
    if len(good_nav) >= 3:
        ph_nav, n0, n1 = fit_pc(sum(C_nav[s] for s in good_nav))
        nav_src = f"navigator PC echoes of {len(good_nav)} coherent slices"
    else:
        # the navigator echoes of the phase-correction scan carry (almost) no signal -> the imaging
        # echo estimate is used (same readout gradient / ramp sampling)
        ph_nav, n0, n1 = ph_img, c0, c1
        nav_src = "imaging-echo estimate (navigator PC echoes incoherent)"
    print(f"EPI phase correction: imaging {c0:+.3f} rad {c1:+.4f} rad/sample ({len(good_img)}/{len(slices)} "
          f"coherent slices); navigator {n0:+.3f} rad {n1:+.4f} rad/sample from {nav_src}")

    # navigator quality weight: Gaussian around the k-space centre (sigma 6 lines, 3 px = 6 samples)
    QW = np.exp(-0.5 * (((np.arange(NPE) - NPE // 2) / 6.0)[:, None] ** 2 +
                        ((np.arange(NSD) - NSD // 2) / 6.0)[None, :] ** 2))
    navlin = d[d.kind == "NAV"].Lin
    WIN_Y[navlin.min():navlin.max() + 3] = np.hamming(navlin.max() + 3 - navlin.min())

    with open(dat, "rb") as f:
        for zi, s in enumerate(slices):
            ds = d[d.Sli == s]
            s0, s1 = fit_pc(C_img[s])[1:]
            t0_, t1_ = fit_pc(C_nav[s])[1:]
            # reference lines (central segment) -> coil compression + GRAPPA calibration data
            rr = ds[ds.kind == "REF"].sort_values("Lin")
            refraw = read_adcs(f, rr, W_white)
            a = refraw.transpose(1, 0, 2).reshape(NCH, -1)
            U = np.linalg.svd(a, full_matrices=False)[0][:, :NCC].conj().T
            ref = np.einsum("vc,lcx->vlx", U, pc_and_decimate(refraw, rr.reflect.values, ph_img))
            cache = {}

            # 1-3: every shot -> GRAPPA'd segment k-space, navigator image, quality Q
            S = {}
            for r in shots[shots.Sli == s].itertuples():
                g = ds[ds.shot == r.shot]
                gi = g[g.kind == "IMG"].sort_values("Seg")
                gn = g[g.kind == "NAV"].sort_values("Seg")
                ki = pc_and_decimate(read_adcs(f, gi, W_white), gi.reflect.values, ph_img)
                kn = pc_and_decimate(read_adcs(f, gn, W_white), gn.reflect.values, ph_nav)
                K = np.zeros((NCC, NPE, NSD), np.complex64)
                K[:, gi.Lin.values] = np.einsum("vc,lcx->vlx", U, ki)
                K = grappa_apply(K, gi.Lin.values, ref, cache)
                Kn = np.zeros((NCC, NPE, NSD), np.complex64)
                Kn[:, gn.Lin.values] = np.einsum("vc,lcx->vlx", U, kn)
                e = (np.abs(Kn) ** 2).sum(0)                              # measured lines only
                E = float(e.sum())                                        # navigator energy
                Q = float((e * QW).sum() / E)                             # concentration (scale-free)
                Kn = grappa_apply(Kn, gn.Lin.values, ref, cache)
                S[r.shot] = dict(r=r, K=K, Q=Q, E=E, nav=nav_image(Kn, pad))

            coils_all = {v: {} for v in VARIANTS}
            # 4-5: per volume: reference navigator = best central-segment shot; correct + combine
            for vi, rep in enumerate(reps):
                sel = {v: {} for v in VARIANTS}
                groups = {p: sorted([x for x in S.values() if x["r"].Rep == rep and x["r"].Phs == p],
                                    key=lambda x: x["r"].t_s) for p in acq_phs}
                Qmax = {p: max(x["Q"] for x in g) for p, g in groups.items()}
                refnav = {}
                for v in VARIANTS:
                    cg = groups[CENTRAL]
                    refnav[v] = (cg[0] if v == "first" else cg[-1] if v == "last"
                                 else max(cg, key=lambda x: x["Q"]))["nav"]
                for p, g in groups.items():
                    for x in g:
                        shot_rows.append(dict(shot=x["r"].shot, Rep=rep, b=x["r"].b, dir=x["r"].dir, Phs=p,
                                              Sli=s, slice_index=zi, t_s=x["r"].t_s, copy=x["r"].copy,
                                              ncopies=len(g), Q=x["Q"], Q_rel=x["Q"] / Qmax[p], E=x["E"]))
                for v in VARIANTS:
                    Kfull = np.zeros((NCC, NPE, 2 * NB), np.complex64)
                    for p, g in groups.items():
                        if v == "first":
                            use, wts = [g[0]], [1.0]
                        elif v == "last":
                            use, wts = [g[-1]], [1.0]
                        elif v in ("best", "nonav"):
                            use, wts = [max(g, key=lambda x: x["Q"])], [1.0]
                        else:
                            use = [x for x in g if x["Q"] >= 0.9 * Qmax[p]]
                            wts = [x["Q"] ** 2 for x in use]
                        acc = np.zeros((NCC, NPE, NSD), np.complex64)
                        for x, w in zip(use, wts):
                            dphi = nav_sign * np.angle((x["nav"] * np.conj(refnav[v])).sum(0))
                            if v == "nonav":
                                dphi = 0.0 * dphi
                            im = ifftc(ifftc(pad_kx(x["K"], pad), 1), 2) * np.exp(-1j * dphi)[None]
                            acc += w * fftc(fftc(im, 1), 2)[..., pad:pad + NSD]
                        acc /= sum(wts)
                        wx = np.ones(NSD)
                        if p > min(acq_phs):
                            wx[:ov] = ramp
                        if p < max(acq_phs):
                            wx[-ov:] = ramp[::-1]
                        Kfull[..., start[p]:start[p] + NSD] += acc * wx
                    Kfull[..., last_sample - edge:] = 0
                    if pf == "pocs":
                        img = pocs_kx(Kfull, last_sample - edge)
                    else:                                                   # zero filling
                        img = ifftc(ifftc(Kfull, 2), 1)
                    img = img[..., NB // 2: NB // 2 + NB]                           # crop RO OS
                    coils_all[v][rep] = img
            # 7: coil combination, weights from the b0 volume of each variant
            b0rep = shots[shots.b == 0].Rep.min()
            for v in VARIANTS:
                coils = coils_all[v]
                wv = walsh_weights(coils[b0rep])
                for vi, rep in enumerate(reps):
                    c = coils[rep]
                    out[v][vi, ..., zi] = (np.conj(wv) * np.moveaxis(c, 0, -1)).sum(-1) / (np.abs(wv) ** 2).sum(-1)
                    rss[v][vi, ..., zi] = np.sqrt((np.abs(c) ** 2).sum(0))
            log.append(dict(Sli=s, slice_index=zi, slicePC_img_const=s0, slicePC_img_slope=s1,
                            slicePC_img_coherence=R_img[s], slicePC_nav_const=t0_, slicePC_nav_slope=t1_,
                            slicePC_nav_coherence=R_nav[s], used_img_const=c0, used_img_slope=c1,
                            used_nav_const=n0, used_nav_slope=n1, n_shots=len(S)))
            print(f"slice {s:2d} ({zi + 1}/{len(slices)}): own-slice PC img {s0:+.2f}/{s1:+.3f}  "
                  f"nav {t0_:+.2f}/{t1_:+.3f}  shots {len(S)}", flush=True)

    # ---------------------------------------------------------------- geometry, save
    with open(dat, "rb") as f:
        geo = {}
        for s in slices:
            r = d[(d.Sli == s) & (d.kind == "IMG")].iloc[0]
            f.seek(int(r.offset) + 100)
            geo[s] = np.array(struct.unpack("<7f", f.read(28)))
    pos = np.array([geo[s][:3] for s in slices])                    # slice centres (LPS, mm)
    # slice orientation from the protocol (MeasYaps): normal + in-plane rotation -> phase/read
    # directions with Siemens' convention (fGSLCalcPRS; main orientation transversal here)
    yaps = open(os.path.join(os.path.dirname(table), "protocol_header.txt"), encoding="latin1").read()


    def yap(key, default=0.0):
        import re
        m = re.search(r"^" + re.escape(key) + r"\s*=\s*(\S+)", yaps, re.M)
        return float(m.group(1)) if m else default


    nrm = np.array([yap("sSliceArray.asSlice[0].sNormal.dSag"), yap("sSliceArray.asSlice[0].sNormal.dCor"),
                    yap("sSliceArray.asSlice[0].sNormal.dTra")])
    rot = yap("sSliceArray.asSlice[0].dInPlaneRot")
    main = int(np.argmax(np.abs(nrm)))                              # 0 sag, 1 cor, 2 tra
    gp = {0: [-nrm[1], nrm[0], 0], 1: [nrm[1], -nrm[0], 0], 2: [0, nrm[2], -nrm[1]]}[main]
    gp = np.array(gp) / np.linalg.norm(gp)
    gr = np.cross(gp, nrm)
    phase_dir = np.cos(rot) * gp - np.sin(rot) * gr
    read_dir = np.sin(rot) * gp + np.cos(rot) * gr
    slice_dir = nrm / np.linalg.norm(nrm)
    stack = pos[-1] - pos[0] if len(slices) > 1 else slice_dir
    print("slice normal (protocol)", slice_dir.round(3), " | MDH slice-stack direction",
          (stack / np.linalg.norm(stack)).round(3))
    proj = pos @ slice_dir
    order = np.argsort(proj)
    dz = np.diff(proj[order]).mean() if len(slices) > 1 else 1.0
    dx, dy = 230.0 / NB, 230.0 / NPE
    print("slice normal", slice_dir.round(3), "read", read_dir.round(3), "phase", phase_dir.round(3),
          f"spacing {dz:.2f} mm")
    centre0 = pos[order][0]
    aff = np.eye(4)
    # the reconstructed PE index runs opposite to the Siemens phase direction (A>>P: index 0 =
    # posterior; verified with the eyes in the lowest MID233 slices); the RO index runs along read_dir
    # (matches the scanner NIfTI of the earlier MID40 recon without flips)
    aff[:3, 0], aff[:3, 1], aff[:3, 2] = read_dir * dx, -phase_dir * dy, slice_dir * dz
    aff[:3, 3] = centre0 - NB / 2 * dx * read_dir + NPE / 2 * dy * phase_dir
    aff = np.diag([-1, -1, 1, 1]) @ aff                                   # LPS -> RAS

    for v in VARIANTS:
        cv = out[v][..., order].transpose(2, 1, 3, 0)                     # (RO, PE, z, vol)
        for name, data in [("mag", np.abs(cv)), ("phase", np.angle(cv)),
                           ("rss", rss[v][..., order].transpose(2, 1, 3, 0))]:
            img = nib.Nifti1Image(data.astype(np.float32), aff)
            img.header.set_xyzt_units("mm", "sec")
            nib.save(img, f"{outdir}/resolve{tag}_{v}_{name}.nii.gz")
    np.savez_compressed(f"{outdir}/recon{tag}.npz", **{v: out[v][..., order] for v in VARIANTS},
                        affine=aff, slice_pos_mm=proj[order])
    vt = shots.groupby("Rep").agg(b=("b", "first"), dir=("dir", "first")).reset_index()
    cbest = out["best"][..., order].transpose(2, 1, 3, 0)
    for vi, r in enumerate(vt.itertuples()):
        stem = f"{outdir}/volumes{tag}/v{vi}_b{int(r.b)}" + (f"_dir{int(r.dir) + 1}" if r.b > 0 else "")
        nib.save(nib.Nifti1Image(np.abs(cbest[..., vi]).astype(np.float32), aff), stem + "_mag.nii.gz")
        nib.save(nib.Nifti1Image(np.angle(cbest[..., vi]).astype(np.float32), aff), stem + "_phase.nii.gz")
    st = pd.DataFrame(shot_rows)
    st["slice_spatial"] = st.slice_index.map({zi: k for k, zi in enumerate(order)})
    st.to_csv(f"{outdir}/shot_table{tag}.csv", index=False)
    pd.DataFrame(log).to_csv(f"{outdir}/recon_log{tag}.csv", index=False)
    print("saved", outdir)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("dat")
    ap.add_argument("table")
    ap.add_argument("outdir")
    ap.add_argument("--pf", choices=["pocs", "zf"], default="zf",
                    help="readout partial Fourier: POCS or zero filling")
    ap.add_argument("--nav-sign", type=int, choices=[1, -1], default=-1,
                    help="-1 (default): conjugate the navigator phase difference (the navigator "
                         "follows an extra refocusing pulse); +1 only for testing")
    ap.add_argument("--grid", choices=["measured", "nominal"], default="measured",
                    help="readout k-space grid: measured delay/scale (default) or header values")
    ap.add_argument("--no-pad", action="store_true", help="no kx zero filling before the correction")
    ap.add_argument("--tag", default="", help="suffix of the output file names")
    a = ap.parse_args()
    main(a.dat, a.table, a.outdir, a.pf, a.nav_sign, a.tag, a.grid, 0 if a.no_pad else PAD)
