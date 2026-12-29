#!/bin/bash
# analysis_13_qc_timeseries.sh: split by b-value, means, tSNR and QC figures of analysis_11.
# NOTE: no SLURM/Lmod on this Mac, run locally:  bash scripts/analysis_13_qc_timeseries.sh [MID number] [slice]
set -euo pipefail
cd "$(dirname "$0")/.."
M=derivatives/MID${1:-37}
python3 -I scripts/analysis_13_qc_timeseries.py "$M/recon" "$M/recon_nonav" "$M/timing/volume_timing.csv" ${2:-} \
  2>&1 | tee "logs/analysis_13_MID${1:-37}.log"
