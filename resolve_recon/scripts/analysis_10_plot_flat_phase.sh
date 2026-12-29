#!/bin/bash
# analysis_10_plot_flat_phase.sh: figure for analysis_09. NOTE: no SLURM/Lmod on this Mac, run locally:
#   bash scripts/analysis_10_plot_flat_phase.sh
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -I scripts/analysis_10_plot_flat_phase.py derivatives/MID233/coilwise_nav
