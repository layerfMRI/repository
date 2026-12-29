#!/bin/bash
# analysis_07_compare_navcorr.sh: navigator-correction methods x shot choices x partial Fourier, MID233.
# NOTE: no SLURM/Lmod on this Mac, run locally:  bash scripts/analysis_07_compare_navcorr.sh [workers]
set -euo pipefail
cd "$(dirname "$0")/.."
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
DAT=$(ls raw/meas_MID00233_*.dat)
python3 -I scripts/analysis_07_compare_navcorr.py "$DAT" derivatives/MID233/twix_mdh/mdh_table.csv \
  derivatives/MID233/recon "${OUT:-derivatives/MID233/navcorr_compare}" "${1:-6}"
