"""Power integration and daily enclosure-level energy calculations."""

from __future__ import annotations

import numpy as np
import pandas as pd


def calculate_daily_enclosure_energy(
    measurements: pd.DataFrame,
    max_gap_seconds: float = 90.0,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Each reading represents the preceding minute, including the first in an export."""
    required = {
        "timestamp",
        "source_file",
        "enclosure_id",
        "inverter_id",
        "dc_input",
        "power_kw",
    }
    missing = required.difference(measurements.columns)
    if missing:
        raise KeyError(f"Missing measurement fields: {sorted(missing)}")
    if max_gap_seconds <= 0:
        raise ValueError("max_gap_seconds must be positive")

    intervals = measurements.copy()
    clock = intervals["timestamp"]
    if clock.isna().any() or clock.ne(clock.dt.floor("min")).any():
        raise ValueError("Expected valid minute-ending timestamps")
    if intervals.duplicated(["timestamp", "enclosure_id"]).any():
        raise ValueError("Duplicate enclosure minute")
    valid = np.isfinite(intervals.power_kw)
    unknown = intervals.power_kw.isna()
    if {"voltage_v", "current_a"} <= set(intervals):
        unknown = intervals.current_a.isna() | intervals.voltage_v.isna()
        valid &= (
            np.isfinite(intervals.current_a)
            & np.isfinite(intervals.voltage_v)
            & (intervals.voltage_v > 0)
        )
    intervals["power_kw"] = intervals.power_kw.where(valid)
    intervals["date"] = (clock - pd.Timedelta("1min")).dt.normalize()
    intervals["charged_kwh"] = (-intervals.power_kw).clip(lower=0) / 60
    intervals["discharged_kwh"] = intervals.power_kw.clip(lower=0) / 60
    intervals["throughput_kwh"] = intervals.charged_kwh + intervals.discharged_kwh
    intervals["expected_interval"] = 1
    intervals["valid_interval"] = valid
    intervals["unknown_minute"] = ~valid & unknown
    intervals["invalid_minute"] = ~valid & ~unknown
    intervals["minute_status"] = np.select(
        [valid, unknown], ["valid", "unknown"], default="invalid"
    )
    daily = intervals.groupby(
        ["date", "enclosure_id", "inverter_id", "dc_input"], as_index=False
    ).agg(
        charged_energy_kwh=("charged_kwh", lambda values: values.sum(min_count=1)),
        discharged_energy_kwh=(
            "discharged_kwh",
            lambda values: values.sum(min_count=1),
        ),
        expected_intervals=("expected_interval", "sum"),
        valid_intervals=("valid_interval", "sum"),
        unknown_minutes=("unknown_minute", "sum"),
        invalid_minutes=("invalid_minute", "sum"),
        mean_power_kw=("power_kw", "mean"),
        max_abs_power_kw=("power_kw", lambda values: values.abs().max()),
    )
    daily["coverage_pct"] = np.where(
        daily["expected_intervals"] > 0,
        100.0 * daily["valid_intervals"] / daily["expected_intervals"],
        np.nan,
    )
    daily["date"] = daily.date.dt.date
    daily["valid_minutes"] = daily.valid_intervals
    daily["expected_minutes"] = daily.expected_intervals
    daily["throughput_kwh"] = daily.charged_energy_kwh + daily.discharged_energy_kwh
    daily["quality_status"] = status(daily)
    return daily.sort_values(["date", "enclosure_id"]).reset_index(drop=True), intervals


def status(frame):
    return np.select(
        [frame.valid_minutes == 0, frame.valid_minutes == frame.expected_minutes],
        ["unknown", "complete"],
        default="partial",
    )


def rank_lowest_enclosures(
    daily: pd.DataFrame,
    metric: str,
    n: int = 5,
) -> pd.DataFrame:
    """Rank enclosures by their total daily energy, lowest first."""
    if metric not in {"charged_energy_kwh", "discharged_energy_kwh"}:
        raise ValueError("metric must be charged_energy_kwh or discharged_energy_kwh")
    if n < 1:
        raise ValueError("n must be at least 1")
    totals = daily.groupby(
        ["enclosure_id", "inverter_id", "dc_input"], as_index=False
    ).agg(
        total_energy_kwh=(metric, lambda values: values.sum(min_count=1)),
        days_observed=("date", "nunique"),
        coverage_pct=("coverage_pct", "mean"),
    )
    totals = totals.dropna(subset=["total_energy_kwh"]).sort_values(
        ["total_energy_kwh", "enclosure_id"], kind="stable"
    )
    totals.insert(0, "rank", range(1, len(totals) + 1))
    return totals.head(n).reset_index(drop=True)
