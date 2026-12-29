#!/usr/bin/env python3
"""Timing of a RESOLVE diffusion time series from the ADC time stamps (2.5 ms resolution).
t = 0 is the first ADC of the measurement (noise scan). Excitation = first imaging ADC - (TE1 - half echo train).
Outputs in <outdir>: volume_timing.csv (one row per volume), timing.png
Usage: python3 -I analysis_12_timing.py <mdh dir> <outdir>"""
import os
import re
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

mdh, out = sys.argv[1:3]
os.makedirs(out, exist_ok=True)
txt = open(f"{mdh}/protocol_header.txt", encoding="latin1").read()


def yap(key, default=None):
    m = re.search(r"^" + re.escape(key) + r"\s*=\s*(\S+)", txt, re.M)
    if m is None and default is None:
        sys.exit(f"ERROR: {key} not found in the protocol")
    return float(m.group(1)) if m else default


NCONC = int(yap("sSliceArray.lConc", 1))              # concatenations: TRs needed for all slices
TR, TE, ESP = yap("alTR[0]") / 1e6, yap("alTE[0]") / 1e6, yap("sFastImaging.lEchoSpacing") / 1e6
NE = int(yap("sFastImaging.lEPIFactor"))
d = pd.read_csv(f"{mdh}/mdh_table.csv")
fl = d["flags"].fillna("")
d = d[d.samples > 0].assign(fl=fl)
d["t"] = (d.timestamp_ms - d.timestamp_ms.iloc[0]) / 1000
kind = np.select([d.fl.str.contains("NOISEADJ"), d.fl.str.contains("PATREF"), d.fl.str.contains("PHASCOR"), d.Eco == 1],
                 ["noise", "ref", "pc", "nav"], "img")
im = d[(kind == "img") & (d.Seg == 0)].copy()
im["b"] = im.ice_para.str.split(" ").str[6].astype(int) - 16384
im["dir"] = im.ice_para.str.split(" ").str[7].astype(int)
im["copy"] = im.groupby(["Rep", "Phs", "Sli"]).cumcount()
ns, nseg = im.Sli.nunique(), im.Phs.nunique()
im["TRno"] = np.arange(len(im)) // ns                # one TR (or NCONC TRs with concatenations)
exc = lambda t: t - (TE - NE * ESP / 2)               # first ADC -> excitation
first = im[im["copy"] == 0].groupby("Rep").agg(b=("b", "first"), dir=("dir", "first"), start=("t", "min"), last=("t", "max"))
TR_ALL = TR * NCONC
v = pd.DataFrame(dict(b=first.b, dir=first.dir, start_s=exc(first.start), end_s=exc(first.start) + nseg * TR_ALL))
v["contrast"] = [f"b{int(b)}" + (f" dir{int(q) + 1}" if v.dir[v.b == b].nunique() > 1 else "") for b, q in zip(v.b, v.dir)]
v["centre_s"] = v.start_s + (int(yap("sFastImaging.lReadoutSegments")) // 2 + 0.5) * TR_ALL   # TR of the central segment
v["reacquired_shots"] = im[im["copy"] > 0].groupby("Rep").size().reindex(v.index, fill_value=0)
v.round(3).to_csv(f"{out}/volume_timing.csv")
trs = im.groupby("TRno").t.min().diff().dropna()
print(f"nominal TR {TR * 1e3:.0f} ms, measured {trs.mean() * 1e3 / NCONC:.2f} ms; {ns} slices, {nseg} segments, {len(v)} volumes")
print(f"phase-correction TR starts {exc(d.t[kind == 'pc'].min()):.2f} s, GRAPPA reference TR {d.t[kind == 'ref'].min():.2f} s")
print(f"first volume: start {v.start_s.iloc[0]:.2f} s, complete {v.end_s.iloc[0]:.2f} s")
print("volume-to-volume:", v.start_s.diff().round(2).value_counts().to_dict())
for c, g in v.groupby("contrast", sort=False):
    print(f"{c}: {len(g)} volume(s), spacing", g.start_s.diff().round(2).value_counts().to_dict())
print("reacquired shots:", int((im["copy"] > 0).sum()), "in TRs starting at",
      im[im["copy"] > 0].groupby("TRno").t.min().round(2).tolist(), "s; end of scan", round(d.t.max(), 2), "s")
sl = im[(im["copy"] == 0) & (im.Rep == 0) & (im.Phs == 0)].t.diff().mean()
print(f"slice spacing in a TR {sl * 1e3:.1f} ms")

names = list(dict.fromkeys(v.contrast))
cols = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#8a5cd6", "#c23b6b", "#4aa7a0", "#8c6d3f"]
C = {c: cols[i % len(cols)] for i, c in enumerate(names)}
pc0, img0, dur = exc(d.t[kind == "pc"].min()), v.start_s.iloc[0], nseg * TR_ALL
fig, axs = plt.subplots(2, 1, figsize=(13, 5.6), gridspec_kw=dict(hspace=0.75))
zoom = min(img0 + 4.3 * dur, d.t.max() + 2)
for i, (ax, lim) in enumerate(zip(axs, ((0, zoom), (0, d.t.max() + 2)))):
    ax.axvspan(0, pc0, color="#e4e4e4")
    ax.axvspan(pc0, img0, color="#bfe3d2")
    for k, x in v.iterrows():
        ax.broken_barh([(x.start_s + 0.005 * dur, 0.99 * dur)], (0, 1), color=C[x.contrast])
        if i == 0 and x.start_s + 0.6 * dur < lim[1]:
            ax.text(x.start_s + dur / 2, 0.5, f"vol {k}\n{x.contrast}", ha="center", va="center", color="w", fontsize=9)
    for t in im[im["copy"] > 0].groupby("TRno").t.min():
        ax.broken_barh([(exc(t), TR_ALL)], (0, 1), color="#222222")
    ax.set(xlim=lim, ylim=(0, 1), yticks=[], xlabel="time from the first ADC (s)")
    for s in ("top", "left", "right"):
        ax.spines[s].set_visible(False)
axs[0].text(pc0 / 2, 0.5, "noise scan,\npreparation", ha="center", va="center", fontsize=8)
axs[0].text((pc0 + img0) / 2, 0.5, "phase corr.\n+ GRAPPA\nreference", ha="center", va="center", fontsize=8)
same = v.start_s[v.contrast == names[0]]
if len(same) > 1 and same.iloc[1] < zoom:             # spacing of the first contrast, if repeated
    axs[0].annotate("", (same.iloc[1], 1.12), (same.iloc[0], 1.12), arrowprops=dict(arrowstyle="<->"), annotation_clip=False)
    axs[0].text(same.iloc[:2].mean(), 1.17, f"same contrast: {same.iloc[1] - same.iloc[0]:.2f} s", ha="center", fontsize=9)
axs[1].set_title("black: reacquired shots" if (im["copy"] > 0).any() else "whole scan", fontsize=9)
fig.savefig(f"{out}/timing.png", dpi=120, bbox_inches="tight")
