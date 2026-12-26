#!/usr/bin/env python3
"""DICOM <-> NIfTI round trip for SPM bias field correction (used by start_bias_field_dicom_octave.sh).

  bias_field_dicom.py to-nii    INPUT uncorr.nii
  bias_field_dicom.py to-dicom  INPUT muncorr.nii OUTDIR

INPUT is an enhanced multi-frame DICOM file, or a directory with either one multi-frame file
or a classic one-file-per-slice series (a single 3D volume). The NIfTI voxel grid is built
directly from the DICOM frames, so to-dicom puts the corrected voxels back into exactly the
same pixels. The output is a new DICOM series (new Series/SOP Instance UIDs, same Study and
Frame of Reference) with all other header fields copied from the input.
"""
import os
import sys

import nibabel as nib
import numpy as np
import pydicom
from pydicom.uid import generate_uid


def load_series(path):
    if os.path.isdir(path):
        files = sorted(os.path.join(path, f) for f in os.listdir(path) if not f.startswith('.'))
    else:
        files = [path]
    dss = []
    for f in files:
        if not os.path.isfile(f):
            continue
        try:
            ds = pydicom.dcmread(f)
        except pydicom.errors.InvalidDicomError:
            continue
        if 'PixelData' in ds:
            dss.append((f, ds))
    if not dss:
        sys.exit(f'no DICOM images found in {path}')
    return dss


def fg_value(groups, seq, attr):
    # Enhanced DICOM: look in the per-frame group first, then in the shared group
    for g in groups:
        if g is not None and seq in g and attr in getattr(g, seq)[0]:
            return np.array(getattr(getattr(g, seq)[0], attr), dtype=float)
    sys.exit(f'{seq}/{attr} not found in DICOM header')


def frames_of(ds):
    """Geometry (position, orientation, pixel spacing) of each frame of one dataset."""
    if 'PerFrameFunctionalGroupsSequence' in ds:
        shared = ds.SharedFunctionalGroupsSequence[0] if 'SharedFunctionalGroupsSequence' in ds else None
        return [(fg_value((fg, shared), 'PlanePositionSequence', 'ImagePositionPatient'),
                 fg_value((fg, shared), 'PlaneOrientationSequence', 'ImageOrientationPatient'),
                 fg_value((fg, shared), 'PixelMeasuresSequence', 'PixelSpacing'))
                for fg in ds.PerFrameFunctionalGroupsSequence]
    return [(np.array(ds.ImagePositionPatient, dtype=float),
             np.array(ds.ImageOrientationPatient, dtype=float),
             np.array(ds.PixelSpacing, dtype=float))]


def geometry(dss):
    """Slice order (list of (dataset index, frame index)) and NIfTI (RAS) affine."""
    frames = [(i, j, *g) for i, (_, ds) in enumerate(dss) for j, g in enumerate(frames_of(ds))]
    _, _, _, iop, ps = frames[0]
    for f in frames:
        if not (np.allclose(f[3], iop, atol=1e-4) and np.allclose(f[4], ps, atol=1e-4)):
            sys.exit('frames have different orientations or pixel spacings; only a single 3D volume is supported')
    xdir, ydir = iop[:3], iop[3:]
    normal = np.cross(xdir, ydir)
    frames.sort(key=lambda f: f[2] @ normal)
    pos = np.array([f[2] @ normal for f in frames])
    if len(frames) > 1:
        steps = np.diff(pos)
        if np.any(steps < 1e-3):
            sys.exit('several frames at the same slice position (multiple volumes/echoes?); only a single 3D volume is supported')
        if np.ptp(steps) > 0.01 * steps.mean():
            print('warning: slice spacing is not uniform', file=sys.stderr)
        zstep = (frames[-1][2] - frames[0][2]) / (len(frames) - 1)
    else:
        ds = dss[0][1]
        zstep = normal * float(ds.get('SliceThickness', 1))
    lps = np.eye(4)
    lps[:3, 0] = xdir * ps[1]  # i = column index
    lps[:3, 1] = ydir * ps[0]  # j = row index
    lps[:3, 2] = zstep
    lps[:3, 3] = frames[0][2]
    return [(f[0], f[1]) for f in frames], np.diag([-1, -1, 1, 1]) @ lps


def pixel_frames(ds):
    arr = ds.pixel_array
    return arr.reshape((-1,) + arr.shape[-2:])  # (frames, rows, cols)


def to_nii(inp, out_nii):
    dss = load_series(inp)
    order, affine = geometry(dss)
    pix = [pixel_frames(ds) for _, ds in dss]
    vol = np.stack([pix[i][j].T for i, j in order], axis=2)  # (cols, rows, slices)
    dtype = np.int16 if vol.min() >= -32768 and vol.max() <= 32767 else np.float32
    img = nib.Nifti1Image(vol.astype(dtype), affine)
    img.set_sform(affine, code=1)
    img.set_qform(affine, code=1)
    nib.save(img, out_nii)
    print(f'{len(dss)} DICOM file(s), {len(order)} slices -> {out_nii} {vol.shape}')


def to_dicom(inp, in_nii, outdir):
    dss = load_series(inp)
    order, affine = geometry(dss)
    img = nib.load(in_nii)
    data = np.asarray(img.dataobj, dtype=np.float64)
    if data.shape[:3] != (int(dss[0][1].Columns), int(dss[0][1].Rows), len(order)):
        sys.exit(f'{in_nii} has shape {data.shape}, which does not match the DICOM series')
    if not np.allclose(img.affine, affine, atol=1e-3):
        print(f'warning: {in_nii} affine differs from the DICOM geometry', file=sys.stderr)

    signed = int(dss[0][1].PixelRepresentation) == 1
    dtype = np.int16 if signed else np.uint16
    lim = np.iinfo(dtype)
    data = np.clip(np.rint(np.nan_to_num(data)), lim.min, lim.max).astype(dtype)

    pix = [np.zeros_like(pixel_frames(ds), dtype=dtype) for _, ds in dss]
    for k, (i, j) in enumerate(order):
        pix[i][j] = data[:, :, k].T

    if os.path.exists(outdir) and os.listdir(outdir):
        sys.exit(f'output folder {outdir} is not empty')
    os.makedirs(outdir, exist_ok=True)
    series_uid = generate_uid()
    for (fname, ds), arr in zip(dss, pix):
        bits = max(int(ds.BitsStored), int(arr.max()).bit_length() + signed)
        if 'NumberOfFrames' not in ds:
            arr = arr[0]
        ds.set_pixel_data(arr, ds.PhotometricInterpretation, bits)
        for tag in ('SmallestImagePixelValue', 'LargestImagePixelValue'):
            if tag in ds:
                del ds[tag]

        ds.SeriesInstanceUID = series_uid
        ds.SOPInstanceUID = generate_uid()
        ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        ds.SeriesDescription = (str(ds.get('SeriesDescription', '')).strip() + ' SPM_bico')[-64:]
        if ds.get('SeriesNumber') is not None:
            ds.SeriesNumber = int(ds.SeriesNumber) + 1000
        ds.DerivationDescription = 'Bias field corrected with SPM25 unified segmentation (GNU Octave)'
        if 'ImageType' in ds:
            ds.ImageType = ['DERIVED'] + list(ds.ImageType)[1:]
        for fg in ds.get('PerFrameFunctionalGroupsSequence', []):
            for ft in fg.get('MRImageFrameTypeSequence', []):
                if 'FrameType' in ft:
                    ft.FrameType = ['DERIVED'] + list(ft.FrameType)[1:]

        out = os.path.join(outdir, os.path.basename(fname))
        ds.save_as(out, enforce_file_format=True)
    print(f'{len(dss)} DICOM file(s) written to {outdir} (series number +1000, SeriesDescription "... SPM_bico")')


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == 'to-nii':
        to_nii(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 5 and sys.argv[1] == 'to-dicom':
        to_dicom(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        sys.exit(__doc__)
