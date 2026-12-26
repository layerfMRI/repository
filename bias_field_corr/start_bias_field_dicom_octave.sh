#!/bin/bash

# Same as start_bias_field_octave.sh, but DICOM in -> DICOM out.
# Usage: start_bias_field_dicom_octave.sh <dicom_file_or_series_folder> [output_folder]
#   -> writes a new DICOM series (SeriesDescription "... SPM_bico", series number +1000)
#      into output_folder (default: <series_folder>_bico next to the input; must be new or empty).
# Works for enhanced multi-frame DICOM (one file) and classic one-file-per-slice series (single 3D volume).
# SPM's own DICOM import does not run under Octave, so bias_field_dicom.py (pydicom/nibabel) converts
# DICOM -> uncorr.nii and muncorr.nii -> DICOM; SPM runs exactly the same batch as for NIfTI input.
# Overrides: SPM_DIR=/path/to/spm  PY=/path/to/python3  KEEP_WORK=1 (keep the temporary SPM folder)

set -e

SPM_DIR=${SPM_DIR:-$HOME/spm25}
PY=${PY:-$HOME/miniconda3/envs/octave/bin/python3}
HERE=$(cd "$(dirname "$0")" && pwd)

IN=$(realpath "$1")
if [ -d "$IN" ]; then SERIES=$IN; else SERIES=$(dirname "$IN"); fi
OUT=${2:-${SERIES%/}_bico}
if [ -e "$OUT" ] && [ -n "$(ls -A "$OUT")" ]; then
  echo "output folder $OUT is not empty" >&2
  exit 1
fi
mkdir -p "$OUT"
OUT=$(realpath "$OUT")

WORK=$(mktemp -d /tmp/bico_dicom.XXXXXX)
if [ -z "$KEEP_WORK" ]; then trap 'rm -rf "$WORK"' EXIT; fi
cd "$WORK"

echo "fange an"

echo "DICOM -> uncorr.nii"
"$PY" "$HERE/bias_field_dicom.py" to-nii "$IN" uncorr.nii

echo "get SPM bias field batch"
cp "$HERE/Bias_field_script_job.m" ./Bias_field_script_job.m
octave-cli --no-window-system --eval "more off; addpath('$SPM_DIR'); Bias_field_script_job"

echo "muncorr.nii -> DICOM"
"$PY" "$HERE/bias_field_dicom.py" to-dicom "$IN" muncorr.nii "$OUT"

if [ -n "$KEEP_WORK" ]; then echo "SPM working folder kept: $WORK"; fi

echo "und tschuess"
