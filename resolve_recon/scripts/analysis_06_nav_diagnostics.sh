#!/bin/bash
# analysis_06_nav_diagnostics.sh: navigator vs imaging-segment diagnostics for MID233 (one slice).
# NOTE: no SLURM/Lmod on this Mac, run locally:  bash scripts/analysis_06_nav_diagnostics.sh [slice] [vol]
set -euo pipefail
cd "$(dirname "$0")/.."
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
DAT=$(ls raw/meas_MID00233_*.dat)
python3 -I scripts/analysis_06_nav_diagnostics.py "$DAT" derivatives/MID233/twix_mdh/mdh_table.csv \
  derivatives/MID233/recon derivatives/MID233/nav_diagnostics "${1:-16}" "${2:-2}"
