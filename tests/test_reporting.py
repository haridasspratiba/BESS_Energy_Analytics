import pandas as pd

from bess_analytics.reporting import generate_findings_report


def test_generates_findings_docx(tmp_path):
    daily = pd.DataFrame(
        {
            "date": [pd.to_datetime("2022-01-01").date()],
            "enclosure_id": ["9A1BAT1"],
            "charged_energy_kwh": [2.0],
            "discharged_energy_kwh": [3.0],
        }
    )
    station = pd.DataFrame(
        {
            "date": [pd.to_datetime("2022-01-01").date()],
            "charged_energy_kwh": [2.0],
            "discharged_energy_kwh": [3.0],
            "enclosures_reporting": [1],
            "mean_coverage_pct": [100.0],
        }
    )
    summary = pd.DataFrame(
        {
            "enclosure_id": ["9A1BAT1"],
            "inverter_id": ["9APCS1"],
            "dc_input": [1],
            "total_charged_energy_kwh": [2.0],
            "total_discharged_energy_kwh": [3.0],
            "days_observed": [1],
            "expected_intervals": [1],
            "valid_intervals": [1],
            "mean_daily_charge_kwh": [2.0],
            "mean_daily_discharge_kwh": [3.0],
            "coverage_pct": [100.0],
        }
    )
    ranking = pd.DataFrame(
        {
            "rank": [1],
            "enclosure_id": ["9A1BAT1"],
            "inverter_id": ["9APCS1"],
            "dc_input": [1],
            "total_energy_kwh": [2.0],
            "days_observed": [1],
            "coverage_pct": [100.0],
        }
    )
    validation = pd.DataFrame(
        {
            "inverter_id": ["9APCS1"],
            "dc_input": [1],
            "paired_readings": [1],
            "mean_absolute_error_kw": [0.0],
            "mean_bias_kw": [0.0],
            "measured_mean_kw": [3.0],
            "calculated_mean_kw": [3.0],
            "correlation": [1.0],
        }
    )
    quality = pd.DataFrame(
        {
            "file": ["x.parquet"],
            "enclosure_time_rows": [2],
            "missing_current": [0],
            "missing_voltage": [0],
            "missing_derived_power": [0],
            "valid_power_pct": [100.0],
            "intervals_valid": [1],
            "intervals_expected": [1],
        }
    )
    topology = pd.DataFrame(
        {
            "inverter_id": ["9APCS1"],
            "enclosure_count": [4],
            "enclosures_per_dc_input": [2],
            "dc1_enclosures": ["9A1BAT1; 9A1BAT2"],
            "dc2_enclosures": ["9A1BAT3; 9A1BAT4"],
        }
    )
    path = tmp_path / "findings.docx"
    generate_findings_report(
        daily,
        station,
        summary,
        {"lowest_charged": ranking, "lowest_discharged": ranking},
        validation,
        {
            "paired_readings": 1,
            "overall_correlation": 1.0,
            "mean_absolute_error_kw": 0.0,
            "mean_bias_kw": 0.0,
            "median_group_correlation": 1.0,
            "minimum_group_correlation": 1.0,
        },
        quality,
        topology,
        {},
        path,
        [
            {
                "file": "x.parquet",
                "rows": 2,
                "source_columns": 8,
                "start_timestamp": "2022-01-01",
                "end_timestamp": "2022-01-01",
                "median_interval_seconds": 60.0,
            }
        ],
    )
    assert path.exists() and path.stat().st_size > 1000
