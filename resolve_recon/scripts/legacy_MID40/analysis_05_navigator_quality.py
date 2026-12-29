#!/usr/bin/env python3
"""Navigator quality per shot and its relation to the reacquired shots.

For every imaging shot, its 2D navigator (22 ky lines x 240 samples x channels)
is read and two quality metrics are computed from the coil-combined (RSS)
navigator k-space magnitude:
  peak     - maximum RSS magnitude (drops when phase errors spread the echo)
  central  - fraction of navigator energy within +-2 lines / +-12 samples of the
             k-space centre (drops when the echo is shifted / dephased)
Both are normalised per slice to that slice's median, so slices are comparable.

Output: nav_quality.csv (one row per shot) in <outdir>, printed summary.
Usage: python3 -I analysis_05_navigator_quality.py <meas.dat> <mdh_table.csv> <outdir>
"""
import struct
import sys

import numpy as np
import pandas as pd

dat, table, outdir = sys.argv[1:4]
d = pd.read_csv(table)

# Byte offsets of every ADC (same walk as analysis_03)
with open(dat, "rb") as f:
    _, count = struct.unpack("<II", f.read(8))
    ents = [struct.unpack("<IIQQ", f.read(24)) + (f.read(128),) for _ in range(count)]
    off = ents[-1][2]
    f.seek(off)
    pos = off + struct.unpack("<I", f.read(4))[0]
    offsets = []
    for _ in range(len(d)):
        f.seek(pos)
        offsets.append(pos)
        pos += struct.unpack("<I", f.read(4))[0] & 0x1FFFFFF
d["offset"] = offsets

fl = d["flags"].fillna("")
nav = d[(d.samples == 240) & (d.Eco == 1) & fl.str.contains("RTFEEDBACK")].copy()
nav["shot"] = (nav.timestamp_ms.diff().fillna(1e9) > 5).cumsum()
t0 = d[d.samples == 240].timestamp_ms.min()


def read_adc(f, row):
    ns, nc = int(row.samples), int(row.channels)
    f.seek(int(row.offset) + 192)
    out = np.empty((nc, ns), np.complex64)
    for c in range(nc):
        f.seek(32, 1)
        out[c] = np.frombuffer(f.read(ns * 8), np.complex64)
    return out


rows = []
with open(dat, "rb") as f:
    for shot, g in nav.groupby("shot"):
        g = g.sort_values("Seg")
        k = np.stack([read_adc(f, r)[:, ::-1] if "REFLECT" in r["flags"] else read_adc(f, r)
                      for _, r in g.iterrows()], 1)          # (ch, 22 lines, 240)
        m = np.sqrt((np.abs(k) ** 2).sum(0))                  # RSS magnitude (22, 240)
        e = m ** 2
        cl = int(np.where(g.Lin.values == 78)[0][0])          # ky-centre line index
        central = e[cl - 2:cl + 3, 120 - 12:120 + 12].sum() / e.sum()
        rows.append(dict(shot=shot, t_ms=g.timestamp_ms.iloc[0] - t0,
                         TR=int((g.timestamp_ms.iloc[0] - t0) // 2540) + 1,
                         Sli=int(g.Sli.iloc[0]), Phs=int(g.Phs.iloc[0]),
                         peak=float(m.max()), central=float(central),
                         peak_line=int(np.unravel_index(m.argmax(), m.shape)[0]) - cl,
                         peak_col=int(np.unravel_index(m.argmax(), m.shape)[1]) - 120))
q = pd.DataFrame(rows)
for col in ("peak", "central"):
    q[col + "_rel"] = q[col] / q.groupby("Sli")[col].transform("median")
q["reacq"] = q.TR >= 6
q.to_csv(f"{outdir}/nav_quality.csv", index=False)
print(q.groupby("TR")[["peak_rel", "central_rel"]].describe().round(3).to_string())
