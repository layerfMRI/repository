#!/bin/bash
# analysis_11_recon_timeseries.sh: Porter-corrected complex recon (magnitude + phase) of a RESOLVE time series.
# NOTE: no SLURM/Lmod on this Mac, run locally:
#   bash scripts/analysis_11_recon_timeseries.sh <meas.dat> [options of the python script]
# Run analysis_02_parse_twix_mdh.sh <meas.dat> first. OUT=<dir> changes the output folder.
#SBATCH --job-name=recon_ts
#SBATCH --output=logs/%x_%j.out
#SBATCH --time=02:00:00
#SBATCH --mem=48G
#SBATCH --cpus-per-task=5
set -euo pipefail
DAT="$1"; shift
cd "$(dirname "$0")/.."
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
MID=$(basename "$DAT" | sed -E 's/meas_MID0*([0-9]+)_.*/\1/')
OUT="${OUT:-derivatives/MID${MID}/recon}"
mkdir -p "$OUT" logs
python3 -I scripts/analysis_11_recon_timeseries.py "$DAT" "derivatives/MID${MID}/twix_mdh" "$OUT" "$@" \
  2>&1 | tee "logs/analysis_11_MID${MID}.log"
