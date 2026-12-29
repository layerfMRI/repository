#!/bin/bash
# analysis_05_qc_resolve.sh: QC figures (magnitude/phase of all volumes, redundant-shot analysis).
# NOTE: no SLURM/Lmod on this Mac, run locally:  bash scripts/analysis_05_qc_resolve.sh
set -euo pipefail
cd "$(dirname "$0")/.."
for R in derivatives/MID${MID_ONLY:-233}/recon; do
  [ -f "$R/recon.npz" ] || continue
  python3 -I scripts/analysis_05_qc_resolve.py "$R" "$(basename "$(dirname "$R")")"
done
