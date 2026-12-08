"""Measure BP and glucose relationships in NHANES 2017-18 (adults 35-55) to calibrate the
sample-data generator. The NHANES files stay outside the repo; pass their folder:

    python scripts/calibrate_nhanes.py ~/myclaude/myBalance/real-data/nhanes

Needs DEMO_J, BPX_J, GLU_J and GHB_J .XPT files from
https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/2017/DataFiles/ . Prints summary numbers only.
"""

import sys

import numpy as np
import pandas as pd


def read(folder: str, name: str) -> pd.DataFrame:
    return pd.read_sas(f"{folder}/{name}.XPT", format="xport").set_index("SEQN")


def main(folder: str) -> None:
    demo, bp = read(folder, "DEMO_J"), read(folder, "BPX_J")
    glu, ghb = read(folder, "GLU_J"), read(folder, "GHB_J")
    df = demo[["RIDAGEYR", "RIAGENDR"]].join(bp).join(glu[["LBXGLU"]]).join(ghb[["LBXGH"]])
    ad = df[df.RIDAGEYR.between(35, 55)]
    print(f"adults 35-55: {len(ad)} (men {(ad.RIAGENDR == 1).sum()})")

    g = ad.dropna(subset=["LBXGLU", "LBXGH"])
    g = g[(g.LBXGH < 6.5) & (g.LBXGLU < 126)]  # non-diabetic
    r = g[["LBXGLU", "LBXGH"]].corr().iloc[0, 1]
    b = np.polyfit(g.LBXGH, g.LBXGLU, 1)
    print(f"\nFasting glucose vs HbA1c (non-diabetic, n={len(g)}): corr {r:.2f}")
    print(f"  FPG = {b[0]:.1f} * A1c + {b[1]:.1f}")
    for lo, hi in [(5.2, 5.4), (5.4, 5.6), (5.6, 5.8), (5.8, 6.0)]:
        s = g[(g.LBXGH >= lo) & (g.LBXGH < hi)].LBXGLU
        q1, q3 = s.quantile(0.25), s.quantile(0.75)
        print(f"  A1c {lo}-{hi}: n={len(s)}, FPG median {s.median():.0f} (IQR {q1:.0f}-{q3:.0f})")

    sy, di = ["BPXSY1", "BPXSY2", "BPXSY3"], ["BPXDI1", "BPXDI2", "BPXDI3"]
    bpd = ad.dropna(subset=sy + di).copy()
    bpd = bpd[(bpd[di] > 0).all(axis=1)]
    bpd["SBP"], bpd["DBP"] = bpd[sy].mean(axis=1), bpd[di].mean(axis=1)
    corr = bpd[["SBP", "DBP"]].corr().iloc[0, 1]
    print(f"\nBlood pressure (n={len(bpd)}): {bpd.SBP.mean():.1f}/{bpd.DBP.mean():.1f} mmHg, "
          f"sd {bpd.SBP.std():.1f}/{bpd.DBP.std():.1f}, corr {corr:.2f}")  # fmt: skip
    pp = bpd.SBP - bpd.DBP
    print(f"  pulse pressure 1st-99th percentile: {pp.quantile(0.01):.0f}-{pp.quantile(0.99):.0f}")
    d_s, d_d = bpd.BPXSY2 - bpd.BPXSY1, bpd.BPXDI2 - bpd.BPXDI1
    print(f"  2nd minus 1st reading: {d_s.mean():+.1f} / {d_d.mean():+.1f} mmHg")
    ws = bpd[sy].sub(bpd[sy].mean(axis=1), axis=0)
    wd = bpd[di].sub(bpd[di].mean(axis=1), axis=0)
    sd_s = np.sqrt((ws**2).sum(axis=1).mean() / 2)
    sd_d = np.sqrt((wd**2).sum(axis=1).mean() / 2)
    print(f"  reading-to-reading sd in one sitting: {sd_s:.1f} / {sd_d:.1f} mmHg")
    p = bpd.dropna(subset=["BPXPLS"])
    k_s, k_d = np.polyfit(p.BPXPLS, p.SBP, 1)[0], np.polyfit(p.BPXPLS, p.DBP, 1)[0]
    print(f"  per 1 bpm higher pulse: {k_s:+.2f} / {k_d:+.2f} mmHg")
    men = bpd[bpd.RIAGENDR == 1]
    print(f"  men 35-55: {men.SBP.mean():.0f}/{men.DBP.mean():.0f} mmHg, "
          f"pulse {men.BPXPLS.mean():.0f} bpm")  # fmt: skip


if __name__ == "__main__":
    main(sys.argv[1])
