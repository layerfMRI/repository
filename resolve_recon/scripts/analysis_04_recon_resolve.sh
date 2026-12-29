#!/bin/bash
# analysis_04_recon_resolve.sh: complex RESOLVE recon (magnitude + phase, 4 volumes, redundant-shot
# variants first/last/best/wavg) for every twix file in raw/.
# SLURM header kept for portability; on this Mac (no SLURM/Lmod) run locally:
#   bash scripts/analysis_04_recon_resolve.sh            (MID233; MID_ONLY=246 for the other file)
#SBATCH --job-name=recon_resolve
#SBATCH --output=logs/%x_%j.out
#SBATCH --time=01:00:00
#SBATCH --mem=16G
#SBATCH --cpus-per-task=2
set -euo pipefail
cd "$(dirname "$0")/.."
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
for DAT in raw/meas_MID00${MID_ONLY:-233}_*.dat; do
  MID=$(basename "$DAT" | sed -E 's/meas_MID0*([0-9]+)_.*/\1/')
  OUT=derivatives/MID${MID}/recon
  mkdir -p "$OUT" logs
  python3 -I scripts/analysis_04_recon_resolve.py "$DAT" derivatives/MID${MID}/twix_mdh/mdh_table.csv "$OUT" \
    2>&1 | tee logs/analysis_04_MID${MID}.log
done
