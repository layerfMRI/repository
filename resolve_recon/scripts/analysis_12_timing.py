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
yap = lambda k: float(re.search(r"^" + re.escape(k) + r"\s*=\s*(\S+)", txt, re.M).group(1))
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
im["copy"] = im.groupby(["Rep", "Phs", "Sli"]).cumcount()
ns, nseg = im.Sli.nunique(), im.Phs.nunique()
im["TRno"] = np.arange(len(im)) // ns
exc = lambda t: t - (TE - NE * ESP / 2)               # first ADC -> excitation
first = im[im["copy"] == 0].groupby("Rep").agg(b=("b", "first"), start=("t", "min"), last=("t", "max"))
v = pd.DataFrame(dict(b=first.b, start_s=exc(first.start), end_s=exc(first.start) + nseg * TR))
v["centre_s"] = v.start_s + (int(yap("sFastImaging.lReadoutSegments")) // 2 + 0.5) * TR   # TR of the central segment
v["reacquired_shots"] = im[im["copy"] > 0].groupby("Rep").size().reindex(v.index, fill_value=0)
v.round(3).to_csv(f"{out}/volume_timing.csv")
trs = im.groupby("TRno").t.min().diff().dropna()
print(f"nominal TR {TR * 1e3:.0f} ms, measured {trs.mean() * 1e3:.2f} ms; {ns} slices, {nseg} segments, {len(v)} volumes")
print(f"phase-correction TR starts {exc(d.t[kind == 'pc'].min()):.2f} s, GRAPPA reference TR {d.t[kind == 'ref'].min():.2f} s")
print(f"first volume: start {v.start_s.iloc[0]:.2f} s, complete {v.end_s.iloc[0]:.2f} s")
print("volume-to-volume:", v.start_s.diff().round(2).value_counts().to_dict())
for b, g in v.groupby("b"):
    print(f"b{b}: spacing", g.start_s.diff().round(2).value_counts().to_dict())
print("reacquired shots:", int((im["copy"] > 0).sum()), "in TRs starting at",
      im[im["copy"] > 0].groupby("TRno").t.min().round(2).tolist(), "s; end of scan", round(d.t.max(), 2), "s")
sl = im[(im["copy"] == 0) & (im.Rep == 0) & (im.Phs == 0)].t.diff().mean()
print(f"slice spacing in a TR {sl * 1e3:.1f} ms")

C = {0: "#2a78d6", 1: "#eb6834"}
bs = sorted(v.b.unique())
fig, axs = plt.subplots(2, 1, figsize=(13, 5.6), gridspec_kw=dict(hspace=0.75))
for ax, lim in zip(axs, ((0, 40), (0, d.t.max() + 2))):
    ax.axvspan(0, exc(d.t[kind == "pc"].min()), color="#e4e4e4")
    ax.axvspan(exc(d.t[kind == "pc"].min()), v.start_s.iloc[0], color="#bfe3d2")
    for r, x in v.iterrows():
        ax.broken_barh([(x.start_s + 0.04, nseg * TR - 0.08)], (0, 1), color=C[bs.index(x.b)])
        if x.start_s + 4 < lim[1] and lim[1] < 60:
            ax.text(x.start_s + nseg * TR / 2, 0.5, f"vol {r}\nb{int(x.b)}", ha="center", va="center", color="w", fontsize=9)
    for t in im[im["copy"] > 0].groupby("TRno").t.min():
        ax.broken_barh([(exc(t), TR)], (0, 1), color="#222222")
    ax.set(xlim=lim, ylim=(0, 1), yticks=[], xlabel="time from the first ADC (s)")
    for s in ("top", "left", "right"):
        ax.spines[s].set_visible(False)
axs[0].text(1.55, 0.5, "noise scan,\npreparation", ha="center", va="center", fontsize=8)
axs[0].text(4.67, 0.5, "phase corr.\n+ GRAPPA\nreference", ha="center", va="center", fontsize=8)
y = 1.12
axs[0].annotate("", (v.start_s[2], y), (v.start_s[0], y), arrowprops=dict(arrowstyle="<->"), annotation_clip=False)
axs[0].text(v.start_s[1], y + 0.05, f"same contrast: {v.start_s[2] - v.start_s[0]:.2f} s", ha="center", fontsize=9)
axs[1].text(v.start_s[19], 1.06, "black: reacquired shots (one TR each)", ha="center", fontsize=9)
fig.savefig(f"{out}/timing.png", dpi=120, bbox_inches="tight")
