#!/bin/bash
# analysis_08_plot_navcorr.sh: figures + metrics for analysis_07. NOTE: no SLURM/Lmod on this Mac, run locally:
#   bash scripts/analysis_08_plot_navcorr.sh [slice] [volume]
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -I scripts/analysis_08_plot_navcorr.py derivatives/MID233/navcorr_compare "${1:-16}" "${2:-2}"
