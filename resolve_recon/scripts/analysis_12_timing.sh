#!/bin/bash
# analysis_12_timing.sh: volume timing of a RESOLVE time series. NOTE: no SLURM/Lmod on this Mac, run locally:
#   bash scripts/analysis_12_timing.sh [MID number]
set -euo pipefail
cd "$(dirname "$0")/.."
M=derivatives/MID${1:-37}
python3 -I scripts/analysis_12_timing.py "$M/twix_mdh" "$M/timing"
