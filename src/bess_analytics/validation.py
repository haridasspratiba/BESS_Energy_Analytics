"""Cross-check enclosure-derived power against inverter DC input power."""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

DIRECT_RE = re.compile(
    r"^BESS(?P<dc>[12]) DC Input Power \(kW\) "
    r"\[Battery Inverter (?P<inverter>\d+[AB]PCS\d+)\]$"
)


def validate_inverter_power(
    raw: pd.DataFrame,
    measurements: pd.DataFrame,
    timestamp_column: str = "Timestamp",
    source_column: str = "_source_file",
) -> tuple[pd.DataFrame, dict[str, float], pd.DataFrame]:
    """Compare summed enclosure power with the direct inverter DC power tags."""
    calc = measurements.groupby(
        ["source_file", "timestamp", "inverter_id", "dc_input"], as_index=False
    ).agg(
        calculated_power_kw=("power_kw", "sum"),
        enclosures_reporting=("power_kw", "count"),
        expected_enclosures=("enclosure_id", "size"),
    )
    calc.loc[
        calc.enclosures_reporting != calc.expected_enclosures, "calculated_power_kw"
    ] = np.nan
    direct_pieces = []
    for column in raw.columns:
        match = DIRECT_RE.match(str(column))
        if not match:
            continue
        direct_pieces.append(
            pd.DataFrame(
                {
                    "source_file": raw[source_column].astype(str),
                    "timestamp": pd.to_datetime(raw[timestamp_column], errors="coerce"),
                    "inverter_id": match.group("inverter"),
                    "dc_input": int(match.group("dc")),
                    "measured_power_kw": pd.to_numeric(raw[column], errors="coerce"),
                }
            )
        )
    if not direct_pieces:
        raise ValueError(
            "No direct BESS1/BESS2 DC input power columns found for validation"
        )
    direct = pd.concat(direct_pieces, ignore_index=True)
    detail = calc.merge(
        direct,
        on=["source_file", "timestamp", "inverter_id", "dc_input"],
        how="inner",
        validate="one_to_one",
    )
    detail["error_kw"] = detail["calculated_power_kw"] - detail["measured_power_kw"]
    detail["absolute_error_kw"] = detail["error_kw"].abs()
    valid = detail.dropna(subset=["calculated_power_kw", "measured_power_kw"])
    grouped = valid.groupby(["inverter_id", "dc_input"], sort=True)
    report = grouped.agg(
        paired_readings=("error_kw", "count"),
        mean_absolute_error_kw=("absolute_error_kw", "mean"),
        mean_bias_kw=("error_kw", "mean"),
        measured_mean_kw=("measured_power_kw", "mean"),
        calculated_mean_kw=("calculated_power_kw", "mean"),
    ).reset_index()
    correlations = (
        grouped.apply(
            lambda frame: frame["calculated_power_kw"].corr(frame["measured_power_kw"]),
            include_groups=False,
        )
        .rename("correlation")
        .reset_index()
    )
    report = report.merge(correlations, on=["inverter_id", "dc_input"], how="left")

    def fit(frame):
        x = frame.measured_power_kw
        y = frame.calculated_power_kw
        slope = x.cov(y) / x.var() if len(x) > 1 and x.var() > 0 else np.nan
        return pd.Series({"slope": slope, "offset_kw": y.mean() - slope * x.mean()})

    fits = grouped.apply(fit, include_groups=False).reset_index()
    report = report.merge(fits, on=["inverter_id", "dc_input"], validate="one_to_one")
    overall = {
        "paired_readings": float(len(valid)),
        "overall_correlation": float(
            valid["calculated_power_kw"].corr(valid["measured_power_kw"])
        ),
        "mean_absolute_error_kw": float(valid["absolute_error_kw"].mean()),
        "mean_bias_kw": float(valid["error_kw"].mean()),
        "median_group_correlation": float(report["correlation"].median()),
        "minimum_group_correlation": float(report["correlation"].min()),
    }
    return report, overall, valid
