"""Measure planted effects on a generated Dataset (sanity check) and summarise it."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from mybalance.generator.core import Dataset

SUMMED = ("steps", "calories", "protein", "carbs", "fiber", "sat_fat", "unsat_fat")


def frame(ds: Dataset) -> pd.DataFrame:
    """One row per date: daily metric values (aggregated) plus condition flags."""
    obs = pd.DataFrame(ds.observations, columns=["date", "metric_id", "value"])
    summed = obs["metric_id"].isin(SUMMED)
    wide = pd.concat(
        [
            obs[summed].groupby(["date", "metric_id"])["value"].sum(),
            obs[~summed].groupby(["date", "metric_id"])["value"].mean(),
        ]
    ).unstack()
    flags = pd.DataFrame.from_dict(ds.flags, orient="index")
    return flags.join(wide)


def _ols(df: pd.DataFrame, y: str, cols: list[str]) -> dict[str, Any]:
    d = df.dropna(subset=[y])
    X = np.column_stack([np.ones(len(d))] + [d[c].astype(float).to_numpy() for c in cols])
    beta, *_ = np.linalg.lstsq(X, d[y].to_numpy(float), rcond=None)
    out: dict[str, Any] = {k: float(b) for k, b in zip(["const", *cols], beta, strict=True)}
    out["residuals"] = pd.Series(d[y].to_numpy(float) - X @ beta, index=d.index)
    return out


def measure_effects(ds: Dataset) -> dict[str, float]:
    df = frame(ds)
    for loc in ("korea", "india"):
        df[f"in_{loc}"] = (df["home"] == loc) & ~df["travel"]
    df["travel"] = df["travel"].astype(bool)
    out: dict[str, float] = {}
    s = _ols(df, "sleep_score", ["in_korea", "in_india", "late_prev", "jetlag", "travel"])
    out.update(P1=s["late_prev"], P5_sleep=s["jetlag"])
    exp = df["adhered"].astype(bool)
    st = _ols(df[~exp], "steps", ["in_korea", "in_india", "heavy", "travel"])
    out.update(P2=st["in_korea"], P6=st["heavy"])
    resid = st["residuals"]
    home = df.loc[resid.index, "home"].where(~df.loc[resid.index, "travel"], "travel")
    sd = resid.groupby(home).std()
    out["P3"] = float(sd["india"] / sd["seattle"])
    r = _ols(
        df,
        "resting_hr",
        ["in_korea", "in_india", "early_prev", "jetlag", "drift", "late_prev", "travel"],
    )
    out.update(P4=r["early_prev"], P5_rhr=r["jetlag"], P7=r["drift"])
    hb = [v for _, v in sorted((d, v) for d, m, v in ds.observations if m == "hba1c")]
    out["P8"] = hb[-1] - hb[-3]
    food = df[df["food_logged"] & (df["home"] == "seattle")]
    out["P9"] = float(
        food[food["late"]]["calories"].mean() - food[~food["late"]]["calories"].mean()
    )
    return out


def bucket_spread(ds: Dataset, metric: str) -> dict[str, float]:
    """Largest difference between bucket means, for location, weekday and schedule buckets."""
    df = frame(ds)
    df = df[~df["travel"]]
    df["weekday"] = [d.weekday() for d in df.index]
    out = {}
    buckets = ("home", "weekday", "late", "late_prev", "heavy", "early_prev")
    for key in buckets:
        name = "location" if key == "home" else key
        means = df.groupby(key)[metric].mean().dropna()
        out[name] = float(means.max() - means.min()) if len(means) > 1 else 0.0
    return out


def summary(ds: Dataset) -> str:
    df = frame(ds)
    metrics = [m for m in ("sleep_score", "steps", "resting_hr", "meeting_hours", "calories")
               if m in df.columns]  # fmt: skip
    df["weekday"] = [d.strftime("%a") for d in df.index]
    lines = [f"Scenario {ds.scenario} (seed {ds.seed}), {ds.start} to {ds.end}", ""]
    days = df["location"].value_counts()
    lines.append("Days by location: " + ", ".join(f"{k} {v}" for k, v in days.items()))
    lines += ["", "Mean by location:"]
    lines.append(df.groupby("location")[metrics].mean().round(1).to_string())
    lines += ["", "Mean by weekday (Seattle days):"]
    sea = df[df["location"] == "seattle"]
    order = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    lines.append(sea.groupby("weekday")[metrics].mean().reindex(order).round(1).to_string())
    logged = df.groupby("home")["food_logged"].mean().mul(100).round(0)
    lines += ["", "Food logged (% of days): " + ", ".join(f"{k} {v:g}%" for k, v in logged.items())]
    return "\n".join(lines)


def describe(effects: dict[str, Any]) -> str:
    return "\n".join(f"  {k}: {v:.2f}" for k, v in effects.items())
