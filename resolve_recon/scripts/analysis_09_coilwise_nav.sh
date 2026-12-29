#!/bin/bash
# analysis_09_coilwise_nav.sh: coil-specific vs coil-shared navigator correction (32 physical coils), MID233.
# NOTE: no SLURM/Lmod on this Mac, run locally:  bash scripts/analysis_09_coilwise_nav.sh [workers]
set -euo pipefail
cd "$(dirname "$0")/.."
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
DAT=$(ls raw/meas_MID00233_*.dat)
python3 -I scripts/analysis_09_coilwise_nav.py "$DAT" derivatives/MID233/twix_mdh/mdh_table.csv \
  derivatives/MID233/recon "${OUT:-derivatives/MID233/coilwise_nav}" "${1:-6}" 2>&1 | tee logs/analysis_09.log
