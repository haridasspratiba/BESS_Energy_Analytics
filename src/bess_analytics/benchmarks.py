"""Rebuild measured results in isolation and check a fixed private reference."""

import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import yaml

from .config import load_config
from .data_loader import LINEAGE, ingest
from .pipeline import run_pipeline


def raw_metrics(config):
    timestamp = config["timestamp_column"]
    raw, profile = ingest(
        config.get("directory", "Original_dataset"),
        config.get("pattern", "*.parquet"),
        timestamp_column=timestamp,
    )
    signals = raw.drop(columns=[timestamp, *LINEAGE])
    missing = int(signals.isna().sum().sum())
    return {
        "file_rows": [item["rows"] for item in profile["files"]],
        "unique_timestamps": raw[timestamp].nunique(),
        "signals": signals.shape[1],
        "source_signal_cells": signals.size,
        "missing_signal_cells": missing,
        "completeness_pct": 100 * (1 - missing / signals.size),
        "signals_with_nulls": int(signals.isna().any().sum()),
        "nonempty_constants": int(signals.nunique(dropna=True).eq(1).sum()),
        "duplicate_timestamps": int(raw[timestamp].duplicated().sum()),
        "infinities": int(np.isinf(signals).sum().sum()),
    }


def compare(reference, raw, folder, published=None):
    rows = []

    def check(name, actual, expected, tolerance=0):
        if isinstance(actual, np.generic):
            actual = actual.item()
        if isinstance(expected, np.generic):
            expected = expected.item()
        passed = (
            math.isclose(actual, expected, rel_tol=0, abs_tol=tolerance)
            if tolerance
            else actual == expected
        )
        if isinstance(actual, float) and not math.isfinite(actual):
            actual, passed = str(actual), False
        if isinstance(expected, float) and not math.isfinite(expected):
            expected, passed = str(expected), False
        rows.append(
            {
                "metric": name,
                "actual": actual,
                "expected": expected,
                "absolute_tolerance": tolerance,
                "passed": bool(passed),
            }
        )

    def read(name):
        filename = name + ".csv"
        frame = pd.read_csv(folder / filename)
        if published is not None:
            try:
                pd.testing.assert_frame_equal(
                    frame,
                    pd.read_csv(published / filename),
                    atol=1e-9,
                    rtol=0,
                    check_dtype=False,
                )
                result = "match"
            except (AssertionError, FileNotFoundError) as exc:
                result = str(exc)[:500]
            check("published." + name, result, "match")
        return frame

    for key, value in raw.items():
        check(
            "raw." + key,
            value,
            reference["raw"][key],
            5e-5 if key.endswith("_pct") else 0,
        )
    daily = read("daily_enclosure_energy")
    overview = read("daily_energy_overview")
    period = read("period_energy")
    check("period_rows", len(period), 1)
    for key in ("expected_minutes", "valid_minutes", "coverage_pct"):
        actual = (
            100 * daily.valid_minutes.sum() / daily.expected_minutes.sum()
            if key == "coverage_pct"
            else daily[key].sum()
        )
        check(
            key, actual, reference["minutes"][key], 5e-5 if key == "coverage_pct" else 0
        )
        check("period." + key, period[key].iloc[0], actual, 1e-9)
    check("duplicate_days", daily.duplicated(["date", "enclosure_id"]).sum(), 0)
    check("days", len(daily), sum(reference["days"].values()))
    for status in ("complete", "partial", "unknown"):
        check(status, daily.quality_status.eq(status).sum(), reference["days"][status])
    unknown = daily.quality_status.eq("unknown")
    check(
        "unknown_days",
        sorted((daily.date + "/" + daily.enclosure_id)[unknown]),
        sorted(reference["unknown_days"]),
    )
    check("unknown_without_minutes", unknown.equals(daily.valid_minutes.eq(0)), True)
    dates = reference["daily_mwh"]
    check("dates", sorted(daily.date.unique()), sorted(dates))
    check("overview_dates", sorted(overview.date), sorted(dates))
    ranked = []
    for index, direction in enumerate(("charged", "discharged")):
        metric = direction + "_energy_kwh"
        check(
            direction + ".missing_only_when_unknown",
            daily[metric].isna().equals(unknown),
            True,
        )
        totals = daily.groupby("date")[metric].sum(min_count=1)
        exported = overview.groupby("date")[metric].sum(min_count=1)
        for date, pair in dates.items():
            check(
                date + "." + direction + "_mwh",
                totals.get(date, np.nan) / 1000,
                pair[index],
                5e-7,
            )
            check(
                date + "." + direction + "_export_kwh",
                exported.get(date, np.nan),
                totals.get(date, np.nan),
                1e-9,
            )
        check(
            direction + ".period_mwh",
            period[metric].iloc[0] / 1000,
            reference["period_mwh"][index],
            5e-6,
        )
        check(direction + ".sum_kwh", totals.sum(), period[metric].iloc[0], 1e-8)
        ranking = read(f"lowest_{direction}_enclosures")
        ranked.append(ranking)
        expected = reference[direction]
        check(
            direction + ".positions",
            ranking["rank"].tolist(),
            list(range(1, len(expected) + 1)),
        )
        check(
            direction + ".order",
            ranking.enclosure_id.tolist(),
            [x[0] for x in expected],
        )
        for rank, (_, energy) in enumerate(expected, 1):
            value = ranking.total_energy_kwh.get(rank - 1, np.nan)
            check(f"{direction}.rank_{rank}_mwh", value / 1000, energy, 5e-4)
    combined = pd.concat(ranked)
    check(
        "distinct_enclosures",
        combined.enclosure_id.nunique(),
        reference["distinct_enclosures"],
    )
    check("distinct_pcs", combined.inverter_id.nunique(), reference["distinct_pcs"])
    return rows


def verify(config_path, reference_path):
    cfg = load_config(config_path)
    output = cfg.setdefault("output", {})
    published = Path(output.get("directory", "outputs"))
    published.mkdir(parents=True, exist_ok=True)
    report = published / "benchmark_checks.json"

    def save(status, **details):
        report.write_text(
            json.dumps(dict(status=status, **details), indent=2, allow_nan=False) + "\n"
        )

    save("incomplete")
    reference = yaml.safe_load(Path(reference_path).read_text())
    raw = raw_metrics(cfg["input"])
    with TemporaryDirectory() as directory:
        root = Path(directory)
        output.update(directory=directory, report_filename="verification.docx")
        config = root / "config.yaml"
        config.write_text(yaml.safe_dump(cfg))
        run_pipeline(config)
        checks = compare(reference, raw, root / "tables", published / "tables")
        profile = json.loads((root / "data_profile.json").read_text())
    failed = [row["metric"] for row in checks if not row["passed"]]
    save(
        "failed" if failed else "passed",
        run_id=profile["run_id"],
        sources={f["file"]: f["sha256"] for f in profile["files"]},
        checks=checks,
    )
    if failed:
        raise SystemExit(f"Review {report}. Failed checks: {', '.join(failed)}")
    return f"{len(checks)} checks passed. See {report}"
