#!/bin/bash

# Simulate the scanner side of the spmbiasfield OpenRecon container on a DICOM series:
# DICOM -> MRD images -> OpenRecon server in the container -> returned MRD images -> DICOM
# Usage: openrecon_simulate.sh <dicom_series_folder> <output_folder> [image]
# Writes into output_folder: input.h5, output.h5, server.log, client.log and
# openrecon_dicom/<series>/ (one folder per returned series).
# UI parameters: edit PARAMS below (same JSON the scanner sends).

set -e

IN=$(realpath "$1")
OUT=$2
IMAGE=${3:-spmbiasfield:26.10.01}
PARAMS=${PARAMS:-'{"parameters": {"config": "spmbiasfield", "sendoriginal": true, "sendsegmentation": true, "biasfwhm": 20, "biasreg": 0.001}}'}

mkdir -p "$OUT"
OUT=$(realpath "$OUT")
# containers cannot always write to external drives, so work locally and copy at the end
WORK=$(mktemp -d /tmp/openrecon_sim.XXXXXX)
trap 'rm -rf "$WORK"' EXIT
echo "$PARAMS" > "$WORK/spmbiasfield.json"

docker run --rm --platform linux/amd64 -v "$IN":/input:ro -v "$WORK":/output "$IMAGE" bash -c '
set -e
cd /opt/code/python-ismrmrd-server
echo "DICOM -> MRD"
rm -f /output/input.h5 /output/output.h5
python enhanceddicom2mrd.py /input -o /output/input.h5 > /output/dicom2mrd.log
python main.py -v -H=0.0.0.0 -p=9002 -l=/output/server.log &
sleep 5
cd /output
echo "client -> OpenRecon server (config spmbiasfield)"
start=$(date +%s)
python /opt/code/python-ismrmrd-server/client.py -p 9002 -c spmbiasfield -o /output/output.h5 /output/input.h5 > /output/client.log 2>&1
echo "OpenRecon processing took $(( $(date +%s) - start )) s"
echo "MRD -> DICOM"
rm -rf /output/openrecon_dicom /tmp/flat
python /opt/code/python-ismrmrd-server/mrd2dicom.py /output/output.h5 -o /tmp/flat > /output/mrd2dicom.log
python - <<PY
# one folder and one SeriesInstanceUID per returned series (mrd2dicom.py reuses one UID)
import os, pydicom
from pydicom.uid import generate_uid
uids = {}
for name in sorted(os.listdir("/tmp/flat")):
    ds = pydicom.dcmread(os.path.join("/tmp/flat", name))
    key = (int(ds.SeriesNumber), str(ds.SeriesDescription))
    uids.setdefault(key, generate_uid())
    ds.SeriesInstanceUID = uids[key]
    folder = os.path.join("/output/openrecon_dicom", "%03d_%s" % key)
    os.makedirs(folder, exist_ok=True)
    ds.save_as(os.path.join(folder, name), enforce_file_format=True)
for (number, description) in sorted(uids):
    folder = "%03d_%s" % (number, description)
    print("  %-55s %d images" % (folder, len(os.listdir(os.path.join("/output/openrecon_dicom", folder)))))
PY
'
rm -rf "$OUT/openrecon_dicom"
cp -R "$WORK"/. "$OUT"/
echo "done: $OUT/openrecon_dicom"
