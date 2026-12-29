#!/usr/bin/env python3
"""Offline reconstruction of the RESOLVE (readout-segmented EPI) twix data, b = 0.

Steps per slice
  1. Ramp-sampling regrid: 240 samples on a sine readout lobe (ramp 160/160 us, no
     flat top, ADC 264 us starting at 28 us) -> 240 uniform kx samples spanning
     the 60-px segment (4x readout oversampling). REFLECT lines are time-reversed.
  2. EPI odd/even phase correction from the phase-correction scan (TR1, imaging
     echo, no blips): constant + linear phase in hybrid (x, ky) space, applied to
     the reflected lines of every segment and of the GRAPPA reference.
  3. Segment combination: segment Phs = 0/1/2 centred at kx = -48/0/+48 px,
     linear cross-fade in the 12-px overlaps -> 624-sample kx grid (156 px, 4x OS).
     The kx shift between neighbouring segments is checked by cross-correlation.
  4. Readout decimation to 2x OS (object fits in 2 FOV), coil compression 63 -> 16
     virtual coils (SVD of the reference data), GRAPPA R = 3 (4 source lines x
     5 kx, Tikhonov-regularised), calibrated on the 52 central reference lines of
     the central kx segment.
  5. 2D FFT, root-sum-of-squares, crop to 156 x 156, slices sorted by position.

Two variants: 'orig' uses the first acquisition of every shot (TR3-5);
'reacq' replaces a shot by its last reacquired copy (TR6/7) where one exists.

Usage: python3 -I analysis_06_recon_resolve.py <meas.dat> <mdh_table.csv> <outdir> <ref_nifti>
"""
import struct
import sys

import nibabel as nib
import numpy as np
import pandas as pd
from scipy.interpolate import CubicSpline

dat, table, outdir, ref_nii = sys.argv[1:5]
NB, NSEG, W, STEP = 156, 3, 60, 48          # base res, segments, segment width/step (px)
OS = 4                                      # readout oversampling of the regridded segment
NS = 240                                    # samples per ADC
NCC = 16                                    # virtual coils
R = 3

# ---------------------------------------------------------------- MDH + offsets
d = pd.read_csv(table)
with open(dat, "rb") as f:
    _, count = struct.unpack("<II", f.read(8))
    ents = [struct.unpack("<IIQQ", f.read(24)) + (f.read(128),) for _ in range(count)]
    off = ents[-1][2]
    f.seek(off)
    pos = off + struct.unpack("<I", f.read(4))[0]
    offsets = []
    for _ in range(len(d)):
        f.seek(pos)
        offsets.append(pos)
        pos += struct.unpack("<I", f.read(4))[0] & 0x1FFFFFF
d["offset"] = offsets
d = d[d.samples == NS].copy()
fl = d["flags"].fillna("")
d["reflect"] = fl.str.contains("REFLECT")
d["kind"] = np.select([fl.str.contains("PATREFSCAN"), fl.str.contains("PHASCOR"),
                       fl.str.contains("RTFEEDBACK")], ["REF", "PC", "NAV"], "IMG")
t0 = d.timestamp_ms.min()
d["TR"] = ((d.timestamp_ms - t0) // 2540).astype(int) + 1

# ---------------------------------------------------------------- regridding
T_LOBE, T_DELAY, DWELL = 320.0, 28.0, 1.1
t = T_DELAY + (np.arange(NS) + 0.5) * DWELL
k_meas = 1 - np.cos(np.pi * t / T_LOBE)                       # trajectory, arbitrary units
k0, k1 = 1 - np.cos(np.pi * T_DELAY / T_LOBE), 1 - np.cos(np.pi * (T_DELAY + NS * DWELL) / T_LOBE)
k_uni = k0 + (np.arange(NS) + 0.5) * (k1 - k0) / NS          # uniform grid over the ADC span
# density compensation for interpolation of a non-uniformly sampled band-limited signal
# is not needed for interpolation (only for gridding), cubic spline on the samples suffices.


def regrid(x):
    """x: (..., 240) complex on ramp-sampled trajectory -> uniform kx."""
    cs_r = CubicSpline(k_meas, x.real, axis=-1, extrapolate=True)
    cs_i = CubicSpline(k_meas, x.imag, axis=-1, extrapolate=True)
    return (cs_r(k_uni) + 1j * cs_i(k_uni)).astype(np.complex64)


def read_adcs(f, rows):
    """Return (n, ch, 240) complex64; REFLECT lines reversed; regridded."""
    nc = int(rows.channels.iloc[0])
    out = np.empty((len(rows), nc, NS), np.complex64)
    for n, (_, r) in enumerate(rows.iterrows()):
        f.seek(int(r.offset) + 192)
        for c in range(nc):
            f.seek(32, 1)
            out[n, c] = np.frombuffer(f.read(NS * 8), np.complex64)
        if r.reflect:
            out[n] = out[n, :, ::-1]
    return regrid(out)


def fftc(x, axis):
    return np.fft.fftshift(np.fft.fft(np.fft.ifftshift(x, axes=axis), axis=axis), axes=axis)


def ifftc(x, axis):
    return np.fft.fftshift(np.fft.ifft(np.fft.ifftshift(x, axes=axis), axis=axis), axes=axis)


# ---------------------------------------------------------------- phase correction
def estimate_pc(pc, reflect):
    """pc: (52 echoes, ch, 240) uniform-k, unblipped. Returns phase(x) to apply to reflected lines."""
    h = ifftc(pc, -1)                                          # hybrid (echo, ch, x)
    c = np.zeros(NS, np.complex128)
    for e in range(1, len(h) - 1):
        if reflect[e] and not reflect[e - 1] and not reflect[e + 1]:
            c += (np.conj(h[e]) * 0.5 * (h[e - 1] + h[e + 1])).sum(0)
    x = np.arange(NS) - NS / 2
    slope = np.angle((c[1:] * np.conj(c[:-1])).sum())         # rad per x-sample
    const = np.angle((c * np.exp(-1j * slope * x)).sum())
    return const + slope * x, const, slope


def apply_pc(k, reflect, phase):
    h = ifftc(k, -1)
    h[reflect] *= np.exp(1j * phase)[None, None, :] if h.ndim == 3 else np.exp(1j * phase)
    return fftc(h, -1)


# ---------------------------------------------------------------- GRAPPA
def grappa_calib(ref, lam=1e-3):
    """ref: (cc, ny, nx) fully sampled. Kernel: sources lines y-3,y,y+3,y+6 (x +-2) -> y+1, y+2."""
    cc, ny, nx = ref.shape
    S, T = [], []
    for y in range(3, ny - 6):
        for x in range(2, nx - 2):
            S.append(ref[:, [y - 3, y, y + 3, y + 6], x - 2:x + 3].ravel())
            T.append(ref[:, [y + 1, y + 2], x].ravel())
    S, T = np.array(S), np.array(T)
    A = S.conj().T @ S
    A += lam * np.trace(A).real / A.shape[0] * np.eye(A.shape[0])
    return np.linalg.solve(A, S.conj().T @ T)                 # (sources, 2*cc)


def grappa_apply(k, acq_lines, Wk):
    cc, ny, nx = k.shape
    kp = np.pad(k, ((0, 0), (6, 9), (2, 2)))
    out = k.copy()
    for y in acq_lines:
        yy = y + 6
        src = np.stack([kp[:, [yy - 3, yy, yy + 3, yy + 6], x:x + 5].ravel() for x in range(nx)])
        tgt = (src @ Wk).reshape(nx, cc, 2)       # same (coil, line) order as calibration
        for m in (1, 2):
            if y + m < ny:
                out[:, y + m, :] = tgt[:, :, m - 1].T
    return out


# ---------------------------------------------------------------- main loop
slices = sorted(d.Sli.unique())
vols = {"orig": [], "reacq": []}
zpos, log = [], []
taper = np.ones(NS)
ov = (W - STEP) * OS                                          # overlap in samples (48)
ramp = (np.arange(ov) + 0.5) / ov
with open(dat, "rb") as f:
    for s in slices:
        ds = d[d.Sli == s]
        zpos.append(ds.slice_z.iloc[0])
        # 1-2: phase correction estimate
        pcr = ds[(ds.kind == "PC") & (ds.Eco == 0)].sort_values("Seg")
        phase, c0, c1 = estimate_pc(read_adcs(f, pcr), pcr.reflect.values)

        # reference lines (central segment), phase corrected
        rr = ds[ds.kind == "REF"].sort_values("Lin")
        ref = apply_pc(read_adcs(f, rr), rr.reflect.values, phase)          # (52, ch, 240)

        # coil compression from reference data
        a = ref.transpose(1, 0, 2).reshape(ref.shape[1], -1)
        U = np.linalg.svd(a, full_matrices=False)[0][:, :NCC].conj().T     # (NCC, ch)

        img = ds[(ds.kind == "IMG") & (ds.Eco == 0)]
        for variant in vols:
            K = np.zeros((NCC, NB, NB * OS), np.complex64)                  # (cc, ky, kx 624)
            Wsum = np.zeros(NB * OS)
            segs = {}
            for p in range(NSEG):
                sp = img[img.Phs == p].sort_values("timestamp_ms")
                sp = sp.drop_duplicates("Lin", keep="first" if variant == "orig" else "last")
                sp = sp.sort_values("Lin")
                k = apply_pc(read_adcs(f, sp), sp.reflect.values, phase)    # (52, ch, 240)
                segs[p] = np.einsum("vc,lcx->vlx", U, k)
                lines = sp.Lin.values
            # segment kx-shift check: cross-correlate overlaps with the central segment
            shifts = {}
            for p, sl_c, sl_o in [(0, slice(0, ov), slice(NS - ov, NS)), (2, slice(NS - ov, NS), slice(0, ov))]:
                best = max(range(-6, 7), key=lambda dx: np.abs(np.vdot(
                    np.roll(segs[p], dx, -1)[..., sl_o], segs[1][..., sl_c])))
                shifts[p] = best
            for p in range(NSEG):
                w = taper.copy()
                if p > 0:
                    w[:ov] = ramp
                if p < NSEG - 1:
                    w[-ov:] = ramp[::-1]
                start = (NB * OS) // 2 + ((p - 1) * STEP - W // 2) * OS
                K[:, lines, start:start + NS] += segs[p] * w
                Wsum[start:start + NS] += w
            # 4: decimate readout to 2x OS, GRAPPA
            K2 = K[:, :, ::2]
            refc = np.einsum("vc,lcx->vlx", U, ref)[:, :, ::2]              # (cc, 52, 120)
            Wk = grappa_calib(refc)
            Kf = grappa_apply(K2, lines, Wk)
            # 5: image
            im = ifftc(ifftc(Kf, 1), 2)
            rss = np.sqrt((np.abs(im) ** 2).sum(0))
            nx = rss.shape[1]
            vols[variant].append(rss[:, nx // 2 - NB // 2: nx // 2 + NB // 2])
        log.append(dict(Sli=s, z=zpos[-1], pc_const_rad=c0, pc_slope_rad_per_px=c1 * 2,
                        shift_seg0=shifts[0], shift_seg2=shifts[2]))
        print(f"slice {s:2d}: PC const {c0:+.2f} rad, slope {c1:+.4f} rad/sample; "
              f"overlap xcorr shift seg0 {shifts[0]:+d}, seg2 {shifts[2]:+d} samples", flush=True)

pd.DataFrame(log).to_csv(f"{outdir}/recon_log.csv", index=False)
order = np.argsort(zpos)
aff = nib.load(ref_nii).affine
for variant, v in vols.items():
    vol = np.stack(v, -1)[..., order]                                       # (ky, x, z)
    nib.save(nib.Nifti1Image(vol.astype(np.float32), aff), f"{outdir}/resolve_recon_{variant}.nii.gz")
    print("saved", f"{outdir}/resolve_recon_{variant}.nii.gz", vol.shape)
