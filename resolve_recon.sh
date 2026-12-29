#!/bin/bash
# resolve_recon.sh: offline magnitude + phase reconstruction of a Siemens RESOLVE meas.dat file.
# Code and documentation: resolve_recon/README.md
set -euo pipefail

usage() {
cat <<'EOF'
Usage: resolve_recon.sh <meas.dat> [options]

  -o, --out <dir>    output folder (default: <meas.dat without .dat>_recon, next to the data)
  -w, --workers <n>  slices processed in parallel (default: 5)
  --test             quick test: one slice, 4 volumes; written to <output folder>_test
  --force            replace existing results in the output folder
  -h, --help         show this help

All other options go to analysis_11_recon_timeseries.py, for example:
  --method nonav     no navigator correction (use another output folder)
  --ncc 32           compress to 32 virtual coils (faster)
EOF
}

DAT="" OUT="" WORKERS=5 TEST=0 FORCE=0
EXTRA=()
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    -o|--out) OUT="${2:?missing folder after $1}"; shift 2 ;;
    -w|--workers) WORKERS="${2:?missing number after $1}"; shift 2 ;;
    --test) TEST=1; shift ;;
    --force) FORCE=1; shift ;;
    --*) EXTRA+=("$1"); shift
         if [ $# -gt 0 ] && [[ "$1" != -* ]] && [[ "$1" != *.dat ]]; then EXTRA+=("$1"); shift; fi ;;
    *) [ -z "$DAT" ] || { echo "ERROR: unexpected argument: $1" >&2; exit 1; }
       DAT="$1"; shift ;;
  esac
done
[ -n "$DAT" ] || { usage; exit 1; }
[ -f "$DAT" ] || { echo "ERROR: file not found: $DAT" >&2; exit 1; }

CODE="$(cd "$(dirname "$0")" && pwd)/resolve_recon/scripts"
OUT="${OUT:-${DAT%.dat}_recon}"
if [ "$TEST" = 1 ]; then
  OUT="${OUT}_test"; WORKERS=1
  EXTRA+=(--slices 0 --reps 4)
fi
python3 -c "import numpy, scipy, pandas, nibabel, matplotlib" || {
  echo "ERROR: install the Python packages first: python3 -m pip install numpy scipy pandas nibabel matplotlib" >&2; exit 1; }
if [ -e "$OUT/recon/grid.json" ]; then
  [ "$FORCE" = 1 ] || { echo "ERROR: $OUT already contains results. Use --force to replace them or -o for another folder." >&2; exit 1; }
  rm "$OUT/recon/grid.json"                          # measure the k-space grid again
fi
mkdir -p "$OUT/recon"

# one thread per worker: much faster than many threads competing for the same cores
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
{
  echo "[1/3] reading scan headers"
  python3 -I "$CODE/analysis_02_parse_twix_mdh.py" "$DAT" "$OUT/twix_mdh"
  echo "[2/3] reconstruction"
  python3 -I "$CODE/analysis_11_recon_timeseries.py" "$DAT" "$OUT/twix_mdh" "$OUT/recon" \
    --workers "$WORKERS" ${EXTRA[@]+"${EXTRA[@]}"}
  echo "[3/3] timing"
  python3 -I "$CODE/analysis_12_timing.py" "$OUT/twix_mdh" "$OUT/timing"
  echo "finished: $OUT"
} 2>&1 | tee "$OUT/resolve_recon.log"
