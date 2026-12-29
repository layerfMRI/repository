#!/bin/bash
# analysis_03_loop_structure.sh: decode volumes, segments, slice order and reacquisitions per twix file.
# NOTE: no SLURM/Lmod on this Mac, run locally:  bash scripts/analysis_03_loop_structure.sh
set -euo pipefail
cd "$(dirname "$0")/.."
for T in derivatives/MID*/twix_mdh/mdh_table.csv; do
  MIDDIR=$(dirname "$(dirname "$T")")
  OUT=$MIDDIR/loop_structure
  mkdir -p "$OUT"
  python3 -I scripts/analysis_03_loop_structure.py "$T" "$OUT" "$(basename "$MIDDIR")"
done
