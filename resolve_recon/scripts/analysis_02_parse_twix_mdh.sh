#!/bin/bash
# analysis_02_parse_twix_mdh.sh: dump every ADC scan header (loop counters, flags, timing) of each
# twix file to derivatives/MID<nnn>/twix_mdh/mdh_table.csv plus the text protocol buffers.
# NOTE: no SLURM/Lmod on this Mac, run locally:  bash scripts/analysis_02_parse_twix_mdh.sh [meas.dat ...]
set -euo pipefail
cd "$(dirname "$0")/.."
[ $# -gt 0 ] || set -- raw/meas_MID*.dat
for DAT in "$@"; do
  MID=$(basename "$DAT" | sed -E 's/meas_MID0*([0-9]+)_.*/\1/')
  OUT=derivatives/MID${MID}/twix_mdh
  mkdir -p "$OUT"
  python3 -I scripts/analysis_02_parse_twix_mdh.py "$DAT" "$OUT"
done
