#!/usr/bin/env python3
"""Phase-preserving coil combination of the offline RESOLVE recon (Walsh adaptive combine).

For every pixel the coil covariance R = sum over a 7x7 neighbourhood of s s^H is formed
from the complex virtual-coil images; its dominant eigenvector v estimates the relative
coil sensitivities. The combined image is v^H s / |v|^2.
The eigenvector phase is fixed so that v[0] (the dominant SVD virtual coil, a smooth
body-coil-like combination) is real, i.e. the output phase is
    object phase + receive phase of virtual coil 0 (smooth, low spatial frequency).

Outputs per variant (in <recon_dir>, scanner orientation like analysis_06):
  resolve_recon_<variant>_cplx_mag.nii.gz    adaptive-combine magnitude
  resolve_recon_<variant>_cplx_phase.nii.gz  phase in radians (-pi..pi)
plus resolve_phase_qc.png (magnitude, phase, phase difference original vs reacquired).

Usage: python3 -I analysis_08_phase_combine.py <recon_dir> <ref_nifti>
"""
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import nibabel as nib
import numpy as np
from scipy.ndimage import uniform_filter

recon_dir, ref_nii = sys.argv[1:3]
aff = nib.load(ref_nii).affine
KS = 7                                                     # covariance neighbourhood


def adaptive_combine(s):
    """s: (cc, ny, nx) complex -> (ny, nx) complex."""
    cc = s.shape[0]
    R = np.empty((s.shape[1], s.shape[2], cc, cc), np.complex64)
    for i in range(cc):
        for j in range(i, cc):
            p = s[i] * np.conj(s[j])
            v = uniform_filter(p.real, KS) + 1j * uniform_filter(p.imag, KS)
            R[..., i, j] = v
            R[..., j, i] = np.conj(v)
    _, vec = np.linalg.eigh(R)                              # ascending eigenvalues
    v = vec[..., -1]                                        # (ny, nx, cc) dominant
    v = v * np.exp(-1j * np.angle(v[..., :1]))              # phase reference: virtual coil 0
    return (np.conj(v) * np.moveaxis(s, 0, -1)).sum(-1) / (np.abs(v) ** 2).sum(-1)


out = {}
for variant in ("orig", "reacq"):
    coils = np.load(f"{recon_dir}/resolve_coils_{variant}.npy")     # (cc, ky, x, z)
    vol = np.stack([adaptive_combine(coils[..., z]) for z in range(coils.shape[-1])], -1)
    vol = vol.transpose(1, 0, 2)                                     # -> scanner orientation
    out[variant] = vol
    for name, data in (("mag", np.abs(vol)), ("phase", np.angle(vol))):
        f = f"{recon_dir}/resolve_recon_{variant}_cplx_{name}.nii.gz"
        nib.save(nib.Nifti1Image(data.astype(np.float32), aff), f)
        print("saved", f, data.shape)

# ---------------------------------------------------------------- QC figure
mag = np.abs(out["orig"])
mask = mag > 0.15 * np.percentile(mag, 99)
dphi = np.angle(out["reacq"] * np.conj(out["orig"]))
print(f"phase difference reacq - orig inside brain mask: median |dphi| = "
      f"{np.median(np.abs(dphi[mask])):.3f} rad")
zs = [5, 13, 20]
fig, axs = plt.subplots(len(zs), 3, figsize=(10.5, 3.4 * len(zs)))
for i, z in enumerate(zs):
    m = mag[..., z]
    axs[i, 0].imshow(np.rot90(m), cmap="gray", vmin=0, vmax=np.percentile(mag, 99.5))
    ph = np.where(mask[..., z], np.angle(out["orig"][..., z]), np.nan)
    h1 = axs[i, 1].imshow(np.rot90(ph), cmap="twilight", vmin=-np.pi, vmax=np.pi)
    dp = np.where(mask[..., z], dphi[..., z], np.nan)
    h2 = axs[i, 2].imshow(np.rot90(dp), cmap="RdBu_r", vmin=-0.5, vmax=0.5)
    axs[i, 0].set_ylabel(f"slice {z}")
    for ax in axs[i]:
        ax.set_xticks([]); ax.set_yticks([]); ax.set_facecolor("#808080")
for ax, t in zip(axs[0], ["magnitude (adaptive combine)", "phase, original shots (rad)",
                          "phase difference reacquired − original (rad)"]):
    ax.set_title(t, fontsize=9)
fig.colorbar(h1, ax=axs[:, 1], shrink=0.5, ticks=[-np.pi, 0, np.pi]).ax.set_yticklabels(["−π", "0", "π"])
fig.colorbar(h2, ax=axs[:, 2], shrink=0.5)
fig.suptitle("RESOLVE b=0, meas_MID00040: complex (phase-preserving) reconstruction", x=0.01, ha="left")
fig.savefig(f"{recon_dir}/resolve_phase_qc.png", dpi=110, bbox_inches="tight")
print("saved", f"{recon_dir}/resolve_phase_qc.png")
