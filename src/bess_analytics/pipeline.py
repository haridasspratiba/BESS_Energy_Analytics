"""End-to-end pipeline for the supplied wide-format BESS exports."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import yaml

from .config import load_config
from .data_loader import ingest
from .energy_calculations import calculate_daily_enclosure_energy
from .energy_outputs import publish_energy
from .equipment import export_catalog
from .preprocessing import build_topology, prepare_bess_wide_measurements
from .reporting import generate_findings_report
from .timing import audit_timing
from .validation import validate_inverter_power
from .visualizations import create_all_figures


def _build_enclosure_summary(daily: pd.DataFrame) -> pd.DataFrame:
    summary = daily.groupby(
        ["enclosure_id", "inverter_id", "dc_input"], as_index=False
    ).agg(
        total_charged_energy_kwh=(
            "charged_energy_kwh",
            lambda values: values.sum(min_count=1),
        ),
        total_discharged_energy_kwh=(
            "discharged_energy_kwh",
            lambda values: values.sum(min_count=1),
        ),
        days_observed=("date", "nunique"),
        expected_intervals=("expected_intervals", "sum"),
        valid_intervals=("valid_intervals", "sum"),
        mean_daily_charge_kwh=("charged_energy_kwh", "mean"),
        mean_daily_discharge_kwh=("discharged_energy_kwh", "mean"),
    )
    summary["coverage_pct"] = (
        100.0
        * summary["valid_intervals"]
        / summary["expected_intervals"].replace(0, pd.NA)
    )
    return summary.sort_values("enclosure_id").reset_index(drop=True)


def _build_station_daily(daily: pd.DataFrame) -> pd.DataFrame:
    return daily.groupby("date", as_index=False).agg(
        charged_energy_kwh=("charged_energy_kwh", lambda x: x.sum(min_count=1)),
        discharged_energy_kwh=("discharged_energy_kwh", lambda x: x.sum(min_count=1)),
        enclosures_reporting=("discharged_energy_kwh", "count"),
        mean_coverage_pct=("coverage_pct", "mean"),
        valid_intervals=("valid_intervals", "sum"),
        expected_intervals=("expected_intervals", "sum"),
    )


def _build_quality(measurements: pd.DataFrame, intervals: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for filename, frame in measurements.groupby("source_file", sort=True):
        interval_frame = intervals.loc[intervals["source_file"] == filename]
        rows.append(
            {
                "file": filename,
                "enclosure_time_rows": len(frame),
                "missing_current": int(frame["current_a"].isna().sum()),
                "missing_voltage": int(frame["voltage_v"].isna().sum()),
                "missing_derived_power": int(frame["power_kw"].isna().sum()),
                "valid_power_pct": float(100 * frame["power_kw"].notna().mean()),
                "intervals_valid": int(interval_frame["valid_interval"].sum()),
                "intervals_expected": int(interval_frame["expected_interval"].sum()),
            }
        )
    return pd.DataFrame(rows)


def _build_topology_detail(measurements: pd.DataFrame) -> pd.DataFrame:
    rows = []
    distinct = measurements[
        ["inverter_id", "enclosure_id", "dc_input"]
    ].drop_duplicates()
    for inverter, frame in distinct.groupby("inverter_id", sort=True):
        dc1 = sorted(frame.loc[frame.dc_input == 1, "enclosure_id"].tolist())
        dc2 = sorted(frame.loc[frame.dc_input == 2, "enclosure_id"].tolist())
        rows.append(
            {
                "inverter_id": inverter,
                "enclosure_count": len(dc1) + len(dc2),
                "enclosures_per_dc_input": len(dc1),
                "dc1_enclosures": "; ".join(dc1),
                "dc2_enclosures": "; ".join(dc2),
            }
        )
    return pd.DataFrame(rows)


def run_pipeline(config_path: str | Path = "config/config.yaml") -> dict:
    cfg = load_config(config_path)
    input_cfg = cfg.get("input", {})
    analysis_cfg = cfg.get("analysis", {})
    output_cfg = cfg.get("output", {})
    output_dir = Path(output_cfg.get("directory", "outputs"))
    tables_dir = output_dir / "tables"
    figures_dir = output_dir / "figures"
    reports_dir = output_dir / "reports"
    for directory in (tables_dir, figures_dir, reports_dir):
        directory.mkdir(parents=True, exist_ok=True)

    raw, profile = ingest(
        input_cfg.get("directory", "Original_dataset"),
        input_cfg.get("pattern", "*.parquet"),
        output_dir,
        input_cfg.get("timestamp_column", "Timestamp"),
    )
    raw = audit_timing(
        raw,
        output_dir / "timing",
        input_cfg.get("timestamp_column", "Timestamp"),
        profile["run_id"],
    )
    site_path = Path(input_cfg["site"])
    site = yaml.safe_load(site_path.read_text(encoding="utf-8"))
    tables = export_catalog(raw, output_dir, site_path)
    measurements = prepare_bess_wide_measurements(
        raw,
        input_cfg.get("timestamp_column", "Timestamp"),
        "_source_file",
        mapping=tables["equipment_mapping"],
        current_multipliers=site["current_multipliers"],
    )
    daily, intervals = calculate_daily_enclosure_energy(
        measurements,
        # On the audited minute grid, never bridge a missing reading.
        min(60, float(analysis_cfg.get("max_gap_seconds", 90))),
    )
    summary = _build_enclosure_summary(daily)
    station = _build_station_daily(daily)
    rankings = publish_energy(
        daily,
        intervals,
        tables["equipment_mapping"],
        tables_dir,
        int(analysis_cfg.get("lowest_n", 5)),
    )
    station["throughput_kwh"] = (
        station.charged_energy_kwh + station.discharged_energy_kwh
    )
    validation, validation_overall, _validation_detail = validate_inverter_power(
        raw,
        measurements,
        input_cfg.get("timestamp_column", "Timestamp"),
        "_source_file",
    )
    quality = _build_quality(measurements, intervals)
    build_topology(measurements)
    topology_detail = _build_topology_detail(measurements)

    # Persist all requested outputs and supporting diagnostics.
    daily.to_csv(tables_dir / "daily_enclosure_energy.csv", index=False)
    summary.to_csv(tables_dir / "enclosure_energy_summary.csv", index=False)
    station.to_csv(tables_dir / "daily_aggregate_enclosure_dc_energy.csv", index=False)
    rankings["lowest_charged"].to_csv(
        tables_dir / "lowest_charged_enclosures.csv", index=False
    )
    rankings["lowest_discharged"].to_csv(
        tables_dir / "lowest_discharged_enclosures.csv", index=False
    )
    validation.to_csv(tables_dir / "inverter_power_validation.csv", index=False)
    quality.to_csv(tables_dir / "data_quality_summary.csv", index=False)
    topology_detail.to_csv(tables_dir / "inverter_topology.csv", index=False)
    pd.DataFrame([validation_overall]).to_csv(
        tables_dir / "validation_overall_summary.csv", index=False
    )

    figures = create_all_figures(
        daily, station, summary, rankings, validation, figures_dir
    )
    source_profile = []
    for item in profile["files"]:
        frame = raw.loc[raw["_source_file"] == item["file"]]
        ts = pd.to_datetime(
            frame[input_cfg.get("timestamp_column", "Timestamp")], errors="coerce"
        )
        source_profile.append(
            {
                "file": item["file"],
                "rows": item["rows"],
                "source_columns": item["column_count"],
                "start_timestamp": str(ts.min()),
                "end_timestamp": str(ts.max()),
                "median_interval_seconds": float(
                    ts.sort_values().diff().dropna().dt.total_seconds().median()
                ),
            }
        )
    report_path = generate_findings_report(
        daily,
        station,
        summary,
        rankings,
        validation,
        validation_overall,
        quality,
        topology_detail,
        figures,
        reports_dir / output_cfg.get("report_filename", "BESS_Findings_Report.docx"),
        source_profile,
    )
    return {
        "daily": daily,
        "summary": summary,
        "station": station,
        "rankings": rankings,
        "validation": validation,
        "validation_overall": validation_overall,
        "quality": quality,
        "topology": topology_detail,
        "figures": figures,
        "report": report_path,
    }
