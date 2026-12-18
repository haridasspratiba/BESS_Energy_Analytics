"""Measured, coverage-aware Gold tables for observed windows."""

import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from .capability import capability
from .dispatch import dispatch, tracking
from .health import cells, sharing, utilization
from .kpi_common import DAY, ID, KEY, MIN, T, energy, events, modes, runs, save
from .reconciliation import cycle, cycles, meters, residual

__all__ = [
    "DAY",
    "ID",
    "T",
    "build_gold",
    "cycle",
    "energy",
    "events",
    "modes",
    "residual",
    "runs",
    "tracking",
    "verify_gold",
]


def operations(out, p, s, mapping) -> None:
    """Build capability and tracking outputs using aligned inputs."""
    capability(out, p, mapping)
    dispatch(out, p, s)


def quality(out, frames, audit):
    rows = []
    for name, f, valid in frames:
        x = f[KEY].copy()
        cols = [k[4:] for k in f if k.startswith("raw_")]
        x["cells"] = len(cols)
        x["present"] = x["invalid"] = x["corrected"] = x["sentinel"] = x["flat"] = 0
        x["valid_minutes"] = valid
        x["minutes"] = 1
        new = f[T].diff().ne(MIN) | f[ID].ne(f[ID].shift())
        for col in cols:
            v = f["raw_" + col]
            x["present"] += v.notna().astype(int)
            x["invalid"] += (v.notna() & f[col].isna()).astype(int)
            x["corrected"] += f[col + "_flag"].eq("polarity").astype(int)
            if "limit" in col or "cell_voltage" in col:
                sentinel = 65535 if "limit" in col else 65.535
                x["sentinel"] += np.isclose(v, sentinel, rtol=0, atol=0.0001)
            seq = (new | v.ne(v.shift())).cumsum()
            x["flat"] += (v.groupby(seq).transform("count") >= 60).astype(int)
        q = x.groupby(KEY).sum().reset_index()
        for key in ("present", "invalid", "sentinel", "flat"):
            q[key + "_pct"] = 100 * q[key] / q.cells
        q["valid_pct"] = 100 * q.valid_minutes / q.minutes
        q["layer"] = name
        rows.append(q)
    result = pd.concat(rows)
    if (
        result.cells.sum() != audit["raw_cells"]
        or result.invalid.sum() != audit["quarantined"]
        or (result.cells - result.present).sum() != audit["raw_missing"]
    ):
        raise ValueError("Gold quality counts differ from Silver")
    save(out, "quality_daily", result)
    save(
        out,
        "quality_summary",
        pd.DataFrame(
            [
                {
                    "cells": result.cells.sum(),
                    "missing": audit["raw_missing"],
                    "duplicate_pct": 100
                    * audit["duplicate_rows"]
                    / audit["source_rows"],
                    "invalid": result.invalid.sum(),
                    "corrections": result.corrected.sum(),
                    "sentinel": result.sentinel.sum(),
                    "flat": result.flat.sum(),
                    "excluded_energy_minutes": audit["tables"]["enclosure"]["rows"]
                    - audit["energy_eligible_minutes"],
                    "excluded_spread_minutes": audit["tables"]["enclosure"]["rows"]
                    - audit["spread_eligible_minutes"],
                }
            ]
        ),
    )


def build_gold(root="outputs", options=None):
    root = Path(root)
    features, out = root / "features", root / "gold"
    out.mkdir(parents=True, exist_ok=True)
    start = perf_counter()
    log = out / "execution.jsonl"

    def record(status):
        with log.open("a") as stream:
            print(
                json.dumps(
                    {
                        "time": str(pd.Timestamp.now(tz="UTC")),
                        "status": status,
                        "seconds": perf_counter() - start,
                    }
                ),
                file=stream,
            )

    try:
        snap = root / "layers" / (root / "layers/LATEST").read_text().strip()
        audit = json.loads((snap / "transformation_audit.json").read_text())
        if (
            json.loads((features / "feature_audit.json").read_text())["snapshot"]
            != snap.name
        ):
            raise ValueError("Rebuild features for the active snapshot")
        m = pd.read_csv(snap / "equipment_mapping.csv")

        def read(name):
            f = pd.read_parquet(features / (name + "_features.parquet"))
            f[DAY] = pd.to_datetime(f[DAY])
            if f.duplicated([ID, T]).any() or len(f) != audit["tables"][name]["rows"]:
                raise ValueError("Invalid feature grid for " + name)
            return f.sort_values([ID, T], ignore_index=True)

        s, p, b, e = map(read, ["station", "pcs", "bcpc", "enclosure"])
        print("Quality", flush=True)
        quality(
            out,
            [
                ("station", s, s.tracking_eligible),
                ("pcs", p, p.pcs_capability.notna()),
                ("bcpc", b, b.strings_eligible),
                ("enclosure", e, e.energy_eligible),
            ],
            audit,
        )
        print("Station", flush=True)
        operations(out, p, s, m)
        cycles(out, s, e.enclosure_current.abs().groupby(e[T]).median())
        print("Utilization", flush=True)
        utilization(out, e, p, s, b, m, features)
        cells(out, e)
        print("Sharing", flush=True)
        inputs = sharing(out, e, b, p, m)
        meters(out, p, s, inputs, m)
        from .meter_review import review

        review(out, p, s, inputs, m, b, e, options)
        save(
            out,
            "events_by_rule",
            pd.read_csv(root / "quality/anomaly_register.csv")
            .groupby(["severity", "rule"])
            .agg(
                events=("asset", "size"),
                assets=("asset", "nunique"),
                signal_minutes=("duration_minutes", "sum"),
            )
            .reset_index(),
        )
        verify_gold(out, root, snap)
    except Exception:
        record("failed")
        raise
    record("passed")
    return out


def verify_gold(out, root, snap):
    def read(name):
        return pd.read_csv(out / (name + ".csv"))

    baseline = pd.read_csv(root / "tables/daily_enclosure_energy.csv")
    daily = read("enclosure_daily")
    index = (
        baseline.rename(columns={"date": DAY, "enclosure_id": ID})
        .set_index(KEY)
        .sort_index()
    )
    gold = daily.set_index(KEY).sort_index()
    if not gold.index.equals(index.index) or not gold.valid.equals(index.valid_minutes):
        raise ValueError("Unexpected enclosure dates or coverage")
    for k in ("charge", "discharge"):
        np.testing.assert_allclose(
            gold[k + "_mwh"] * 1000,
            index[k + "d_energy_kwh"],
            atol=1e-9,
            rtol=0,
            equal_nan=True,
        )
    daily["quality_status"] = index.quality_status.reindex(
        pd.MultiIndex.from_frame(daily[KEY])
    ).to_numpy()
    daily["discharge_kwh"] = daily.discharge_mwh * 1000
    daily["snapshot"] = snap.name

    for folder in [root, root / "quality"]:
        source = pd.read_csv(folder / "source_file_manifest.csv")
        if not source.sha256.equals(
            pd.read_csv(snap / "source_file_manifest.csv").sha256
        ):
            raise ValueError("Source mismatch")
    save(out, "heatmap", daily)
    print("Verified daily enclosure energy and coverage", flush=True)
