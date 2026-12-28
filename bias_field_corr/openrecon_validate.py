#!/usr/bin/env python3
"""Compare the spmbiasfield OpenRecon output with the reference bias field correction.

  openrecon_validate.py INPUT_DICOM OPENRECON_DICOM_DIR REFERENCE_DICOM OUTDIR [REFERENCE_C1_NII]

INPUT_DICOM / REFERENCE_DICOM: folders with the original and the reference corrected
series (enhanced or classic DICOM). OPENRECON_DICOM_DIR: one sub-folder per returned
series (as written by openrecon_simulate.sh). Writes validation.json and validation.png.
"""
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pydicom


def load_volume(folder):
    """(rows, cols, slices) array sorted along the slice normal, plus pixel spacing."""
    frames = []
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if name.startswith(".") or not os.path.isfile(path):
            continue
        ds = pydicom.dcmread(path)
        pixels = ds.pixel_array.astype(np.float64)
        if "PerFrameFunctionalGroupsSequence" in ds:
            shared = ds.SharedFunctionalGroupsSequence[0]
            for fg, plane in zip(ds.PerFrameFunctionalGroupsSequence, pixels):
                ori = (fg if "PlaneOrientationSequence" in fg else shared).PlaneOrientationSequence[0]
                frames.append((fg.PlanePositionSequence[0].ImagePositionPatient, ori.ImageOrientationPatient, plane))
        else:
            frames.append((ds.ImagePositionPatient, ds.ImageOrientationPatient, pixels))
    iop = np.asarray(frames[0][1], dtype=float)
    normal = np.cross(iop[:3], iop[3:])
    frames.sort(key=lambda f: np.dot(np.asarray(f[0], dtype=float), normal))
    return np.stack([f[2] for f in frames], axis=2)


def openrecon_series(folder):
    series = {}
    for name in sorted(os.listdir(folder)):
        if os.path.isdir(os.path.join(folder, name)):
            series[name] = load_volume(os.path.join(folder, name))
    return series


def pick(series, number):
    matches = [name for name in series if name.split("_")[0] == str(number)]
    return series[matches[0]] if matches else None


def main():
    input_dir, or_dir, reference_dir, outdir = sys.argv[1:5]
    reference_c1 = sys.argv[5] if len(sys.argv) > 5 else None
    original = load_volume(input_dir)
    reference = load_volume(reference_dir)
    series = openrecon_series(or_dir)
    # series numbers: 100 original, 200 SPM_BICO, 201-205 c1-c5
    bico = pick(series, 200)
    passthrough = pick(series, 100)
    c1, c2 = pick(series, 201), pick(series, 202)

    head = reference > 0.15 * np.percentile(reference, 99)
    r = np.corrcoef(bico[head], reference[head])[0, 1]
    ratio = bico[head] / np.maximum(reference[head], 1)
    rel = np.abs(bico[head] - reference[head]) / np.maximum(reference[head], 1)
    # implied bias fields (original / corrected) inside the head
    field_or = original[head] / np.maximum(bico[head], 1)
    field_ref = original[head] / np.maximum(reference[head], 1)
    result = {
        "series_returned": sorted(series),
        "original_passthrough_identical": bool(passthrough is not None and np.array_equal(passthrough, original)),
        "head_voxels": int(head.sum()),
        "pearson_r_bico_vs_reference": float(r),
        "median_abs_relative_difference": float(np.median(rel)),
        "p95_abs_relative_difference": float(np.percentile(rel, 95)),
        "ratio_openrecon_over_reference_p5_p50_p95": [float(v) for v in np.percentile(ratio, [5, 50, 95])],
        "pearson_r_bias_field": float(np.corrcoef(field_or, field_ref)[0, 1]),
    }
    if c2 is not None:
        wm = c2 > 900
        # mean white matter intensity per sagittal slice (left-right profile)
        profile = lambda vol: np.array([vol[..., k][wm[..., k]].mean() if wm[..., k].sum() > 200 else np.nan for k in range(vol.shape[2])])
        prof_orig, prof_bico, prof_ref = profile(original), profile(bico), profile(reference)
        cv = lambda v: float(v[wm].std() / v[wm].mean())
        result["white_matter_cv_original_openrecon_reference"] = [cv(original), cv(bico), cv(reference)]
        valid = np.isfinite(prof_orig)
        lr = lambda p: float((np.nanmax(p[valid]) - np.nanmin(p[valid])) / np.nanmean(p[valid]))
        result["white_matter_left_right_range_original_openrecon_reference"] = [lr(prof_orig), lr(prof_bico), lr(prof_ref)]
    if c1 is not None and reference_c1:
        import nibabel as nib
        ref_c1 = np.asarray(nib.load(reference_c1).dataobj, dtype=float).transpose(1, 0, 2)
        a, b = c1 > 500, ref_c1 > 0.5
        result["grey_matter_dice_vs_reference_c1"] = float(2 * (a & b).sum() / (a.sum() + b.sum()))
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "validation.json"), "w") as handle:
        json.dump(result, handle, indent=2)
    print(json.dumps(result, indent=2))

    # figure: one sagittal (native) slice off-centre and an axial reformat, plus the L-R profile
    k = int(original.shape[2] * 0.35)
    row = int(original.shape[0] * 0.4)
    vmax = np.percentile(reference[head], 99.5)
    panels = [("original", original), ("OpenRecon SPM_BICO", bico), ("reference (Octave) bico", reference)]
    fig = plt.figure(figsize=(16, 9.5), facecolor="black")
    grid = fig.add_gridspec(2, 5, height_ratios=[1, 1])
    for col, (title, vol) in enumerate(panels):
        for rowi, sl in enumerate((vol[:, :, k], vol[row, :, :].T)):
            ax = fig.add_subplot(grid[rowi, col])
            ax.imshow(sl, cmap="gray", vmin=0, vmax=vmax if col else np.percentile(original[head], 99.5), aspect="auto")
            ax.set_axis_off()
            if rowi == 0:
                ax.set_title(title, color="white")
    for rowi, (sl_or, sl_ref) in enumerate(((bico[:, :, k], reference[:, :, k]), (bico[row].T, reference[row].T))):
        ax = fig.add_subplot(grid[rowi, 3])
        mask = sl_ref > 0.15 * np.percentile(reference, 99)
        ax.imshow(np.where(mask, sl_or / np.maximum(sl_ref, 1), np.nan), cmap="coolwarm", vmin=0.8, vmax=1.2, aspect="auto")
        ax.set_axis_off()
        if rowi == 0:
            ax.set_title("OpenRecon / reference (0.8-1.2)", color="white")
    if c2 is not None:
        ax = fig.add_subplot(grid[:, 4])
        x = np.arange(original.shape[2])
        ax.plot(x, prof_orig / np.nanmean(prof_orig), label="original", color="#aaaaaa")
        ax.plot(x, prof_bico / np.nanmean(prof_bico), label="OpenRecon SPM_BICO", color="#7dd3fc")
        ax.plot(x, prof_ref / np.nanmean(prof_ref), "--", label="reference (Octave)", color="#fbbf24")
        ax.set_title("white matter mean per sagittal slice\n(left-right profile, normalised)", color="white")
        ax.set_xlabel("sagittal slice", color="white")
        ax.tick_params(colors="white")
        ax.set_facecolor("black")
        ax.legend(facecolor="black", labelcolor="white")
    fig.tight_layout()
    fig.savefig(os.path.join(outdir, "validation.png"), dpi=90, facecolor="black")


if __name__ == "__main__":
    main()
