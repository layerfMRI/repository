#!/usr/bin/env python3
"""Locate kx = 0 inside each RESOLVE readout segment from the raw samples.

For every ADC at the ky centre line (Lin 78) the coil-combined magnitude is
taken (root-sum-of-squares over channels). Where the echo peak falls inside the
240-sample ADC tells which part of kx that segment (Phs) covers. This is done
for imaging (Eco 0) and navigator (Eco 1) echoes, and for the phase-correction scan.

Outputs (in <outdir>):
  kx_profiles.npz      mean RSS magnitude per (kind, Phs) over slices
  kx_profiles.png      the profiles plotted against sample index
Usage: python3 -I analysis_03_kx_profiles.py <meas.dat> <mdh_table.csv> <outdir>
"""
import struct
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

dat, table, outdir = sys.argv[1:4]
d = pd.read_csv(table)

# Byte offset of every ADC = start of first scan + cumulative DMA lengths. Recompute
# them by walking the file again (cheap) so offsets match the CSV row order.
with open(dat, "rb") as f:
    _, count = struct.unpack("<II", f.read(8))
    ents = [struct.unpack("<IIQQ", f.read(24)) + (f.read(128),) for _ in range(count)]
    off = ents[-1][2]
    f.seek(off)
    hdr_len = struct.unpack("<I", f.read(4))[0]
    pos = off + hdr_len
    offsets = []
    for _ in range(len(d)):
        f.seek(pos)
        flags = struct.unpack("<I", f.read(4))[0]
        offsets.append(pos)
        pos += flags & 0x1FFFFFF
d["offset"] = offsets


def read_adc(f, row):
    """Return (channels, samples) complex64 array for one ADC."""
    ns, nc = int(row.samples), int(row.channels)
    f.seek(int(row.offset) + 192)
    out = np.empty((nc, ns), np.complex64)
    for c in range(nc):
        f.seek(32, 1)  # channel header
        out[c] = np.frombuffer(f.read(ns * 8), np.complex64)
    return out


fl = d["flags"].fillna("")
d["kind"] = np.select([fl.str.contains("PATREFSCAN"), fl.str.contains("PHASCOR")],
                      ["REF", "PC"], "IMG")
sel = d[(d.samples == 240) & (d.Lin == 78)]
profiles = {}
with open(dat, "rb") as f:
    for (kind, eco, phs), grp in sel.groupby(["kind", "Eco", "Phs"]):
        acc = []
        for _, row in grp.iterrows():
            x = read_adc(f, row)
            if "REFLECT" in row.flags:  # time-reversed echoes: flip to common kx direction
                x = x[:, ::-1]
            acc.append(np.sqrt((np.abs(x) ** 2).sum(0)))
        profiles[f"{kind}_eco{eco}_phs{phs}"] = np.mean(acc, 0)
        print(f"{kind} Eco{eco} Phs{phs}: n={len(acc)}  peak at sample "
              f"{int(np.argmax(profiles[f'{kind}_eco{eco}_phs{phs}']))} of 240")

np.savez(f"{outdir}/kx_profiles.npz", **profiles)
fig, axs = plt.subplots(1, 2, figsize=(12, 4), sharey=True)
for k, v in profiles.items():
    ax = axs[0] if "eco0" in k else axs[1]
    ax.plot(v, label=k)
for ax, t in zip(axs, ["Echo 1 (imaging, TE1)", "Echo 2 (navigator, TE2)"]):
    ax.set_title(t); ax.set_xlabel("ADC sample (REFLECT lines flipped)"); ax.legend(fontsize=7)
    ax.axvline(120, color="k", lw=0.5, ls="--")
axs[0].set_ylabel("RSS magnitude at ky centre (Lin 78)")
axs[0].set_yscale("log")
fig.tight_layout(); fig.savefig(f"{outdir}/kx_profiles.png", dpi=120)
