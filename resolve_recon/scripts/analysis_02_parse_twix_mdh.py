#!/usr/bin/env python3
"""Extract the measurement data headers (MDH) of a Siemens VD/VE/XA twix file.

Only the 192-byte scan header of every ADC is read; the sample data are skipped
via the DMA length, so this runs quickly even on multi-GB files.

Outputs (in <outdir>):
  mdh_table.csv        one row per ADC readout, in acquisition order
  protocol_header.txt  the text protocol buffers stored at the top of the twix file

Usage: python3 -I analysis_02_parse_twix_mdh.py <meas.dat> <outdir>
"""
import csv
import os
import struct
import sys

import numpy as np

# Evaluation-info-mask bit names (Siemens mdh.h, VD/VE/XA)
EIM_BITS = {
    0: "ACQEND", 1: "RTFEEDBACK", 2: "HPFEEDBACK", 3: "ONLINE", 4: "OFFLINE",
    5: "SYNCDATA", 8: "LASTSCANINCONCAT", 10: "RAWDATACORRECTION",
    11: "LASTSCANINMEAS", 12: "SCANSCALEFACTOR", 13: "2NDHADAMARPULSE",
    14: "REFPHASESTABSCAN", 15: "PHASESTABSCAN", 16: "D3FFT", 17: "SIGNREV",
    18: "PHASEFFT", 19: "SWAPPED", 20: "POSTSHAREDLINE", 21: "PHASCOR",
    22: "PATREFSCAN", 23: "PATREFANDIMASCAN", 24: "REFLECT", 25: "NOISEADJSCAN",
    26: "SHARENOW", 27: "LASTMEASUREDLINE", 28: "FIRSTSCANINSLICE",
    29: "LASTSCANINSLICE", 30: "TREFFECTIVEBEGIN", 31: "TREFFECTIVEEND",
    32: "MDS_REF_POSITION", 33: "SLC_AVERAGED", 34: "TAGFLAG1", 35: "CT_NORMALIZE",
    36: "SCAN_FIRST", 37: "SCAN_LAST", 38: "SLICE_ACCEL_REFSCAN",
    39: "SLICE_ACCEL_PHASCOR", 40: "FIRST_SCAN_IN_BLADE", 41: "LAST_SCAN_IN_BLADE",
    42: "LAST_BLADE_IN_TR", 44: "PACE", 45: "RETRO_LASTPHASE",
    46: "RETRO_ENDOFMEAS", 47: "RETRO_REPEATTHISHEARTBEAT",
    48: "RETRO_REPEATPREVHEARTBEAT", 49: "RETRO_ABORTSCANNOW",
    50: "RETRO_LASTHEARTBEAT", 51: "RETRO_DUMMYSCAN", 52: "RETRO_ARRDETDISABLED",
    53: "B1_CONTROLLOOP", 54: "SKIP_ONLINE_PHASCOR", 55: "SKIP_REGRIDDING",
}

LC_NAMES = ["Lin", "Ave", "Sli", "Par", "Eco", "Phs", "Rep", "Set", "Seg",
            "Ida", "Idb", "Idc", "Idd", "Ide"]

# 192-byte scan header layout
MDH = struct.Struct(
    "<I i I I I"      # FlagsAndDMALength, MeasUID, ScanCounter, TimeStamp, PMUTimeStamp
    "H H i i i I"     # SystemType, PTABPosDelay, PTABPosX/Y/Z, Reserved1
    "2I"              # EvalInfoMask[2]
    "H H"             # SamplesInScan, UsedChannels
    "14H"             # loop counters
    "H H"             # CutOff pre, post
    "H H f I"         # KSpaceCentreColumn, CoilSelect, ReadOutOffcentre, TimeSinceLastRF
    "H H"             # KSpaceCentreLineNo, KSpaceCentrePartitionNo
    "3f 4f"           # slice position, quaternion
    "24H 4H"          # IceProgramPara, ReservedPara
    "H H I"           # ApplicationCounter, ApplicationMask, CRC
)
assert MDH.size == 192


def read_raid_header(f):
    """Return (offset, length, protName) of the last measurement in the file."""
    hdsize, count = struct.unpack("<II", f.read(8))
    entries = []
    for _ in range(count):
        meas_id, file_id, off, length = struct.unpack("<IIQQ", f.read(24))
        pat = f.read(64).split(b"\0")[0].decode("latin1")
        prot = f.read(64).split(b"\0")[0].decode("latin1")
        entries.append((off, length, prot, meas_id))
    return entries


def main(path, outdir):
    os.makedirs(outdir, exist_ok=True)
    fsize = os.path.getsize(path)
    with open(path, "rb") as f:
        entries = read_raid_header(f)
        for off, length, prot, mid in entries:
            print(f"meas {mid}: {prot}  offset={off} length={length}")
        off, length, prot, _ = entries[-1]  # imaging data = last measurement

        # Text protocol buffers
        f.seek(off)
        hdr_len, nbuf = struct.unpack("<II", f.read(8))
        with open(os.path.join(outdir, "protocol_header.txt"), "w", encoding="latin1") as out:
            for _ in range(nbuf):
                name = b""
                while (c := f.read(1)) != b"\0":
                    name += c
                (blen,) = struct.unpack("<I", f.read(4))
                buf = f.read(blen)
                out.write(f"\n########## BUFFER {name.decode()} ({blen} bytes) ##########\n")
                out.write(buf.decode("latin1").replace("\0", ""))

        # Scan headers
        pos = off + hdr_len
        end = off + length
        rows = []
        while pos + 192 <= min(end, fsize):
            f.seek(pos)
            v = MDH.unpack(f.read(192))
            dma = v[0] & 0x1FFFFFF
            eim = v[11] | (v[12] << 32)
            flags = [n for b, n in EIM_BITS.items() if eim >> b & 1]
            lc = v[15:29]
            ice = v[44:68]
            rows.append({
                "idx": len(rows), "scan_counter": v[2], "timestamp_ms": v[3] * 2.5,
                "samples": v[13], "channels": v[14],
                **dict(zip(LC_NAMES, lc)),
                "cut_pre": v[29], "cut_post": v[30],
                "kcenter_col": v[31], "ro_offcentre": v[33],
                "time_since_rf_us": v[34], "kcenter_lin": v[35], "kcenter_par": v[36],
                "slice_x": v[37], "slice_y": v[38], "slice_z": v[39],
                "ice_para": " ".join(map(str, ice[:8])),
                "flags": "|".join(flags),
            })
            if eim & 1 or dma == 0:  # ACQEND
                break
            pos += dma

    keys = list(rows[0].keys())
    with open(os.path.join(outdir, "mdh_table.csv"), "w", newline="") as fo:
        w = csv.DictWriter(fo, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} scan headers written to {outdir}/mdh_table.csv")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
