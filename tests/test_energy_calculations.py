import pandas as pd
import pytest

from bess_analytics.energy_calculations import (
    calculate_daily_enclosure_energy,
    rank_lowest_enclosures,
)


def measurements(times, powers, enclosure="9A1BAT1", source="x.parquet"):
    return pd.DataFrame(
        {
            "timestamp": pd.to_datetime(times),
            "source_file": source,
            "enclosure_id": enclosure,
            "inverter_id": "9APCS1",
            "dc_input": 1,
            "power_kw": powers,
        }
    )


def test_sign_split_before_sum_and_midnight():
    frame = measurements(
        ["2022-01-01 23:59", "2022-01-02 00:00", "2022-01-02 00:01"], [-60, 60, 0]
    )
    daily, _ = calculate_daily_enclosure_energy(frame)
    assert daily.charged_energy_kwh.tolist() == [1, 0]
    assert daily.discharged_energy_kwh.tolist() == [1, 0]
    assert daily.throughput_kwh.tolist() == [2, 0]
    assert daily.valid_minutes.tolist() == [2, 1]


def test_gap_does_not_create_extra_energy_or_days():
    frame = measurements(["2022-01-01 00:01", "2022-01-04 00:01"], [60, 60])
    daily, _ = calculate_daily_enclosure_energy(frame)
    assert daily.discharged_energy_kwh.tolist() == [1, 1]
    assert daily.expected_minutes.tolist() == [1, 1]


def test_missing_invalid_and_valid_zero():
    frame = measurements(
        [
            "2022-01-01 00:01",
            "2022-01-01 00:02",
            "2022-01-02 00:01",
            "2022-01-02 00:02",
        ],
        [None, 0, None, 0],
    )
    frame["current_a"] = [None, 0, None, 0]
    frame["voltage_v"] = [1000, 0, 1000, 1000]
    daily, _ = calculate_daily_enclosure_energy(frame)
    assert daily.invalid_minutes.tolist() == [1, 0]
    assert daily.unknown_minutes.tolist() == [1, 1]
    assert daily.quality_status.tolist() == ["unknown", "partial"]
    assert pd.isna(daily.discharged_energy_kwh.iloc[0])
    assert daily.discharged_energy_kwh.iloc[1] == 0


def test_duplicate_reading_cannot_double_count():
    with pytest.raises(ValueError, match="Duplicate"):
        calculate_daily_enclosure_energy(measurements(["2022-01-01"] * 2, [60, 60]))


def test_rank_lowest_enclosures():
    frame = pd.DataFrame(
        {
            "date": [pd.to_datetime("2022-01-01").date()] * 3,
            "enclosure_id": ["A", "B", "C"],
            "inverter_id": ["9APCS1"] * 3,
            "dc_input": [1, 1, 2],
            "charged_energy_kwh": [3.0, 1.0, 2.0],
            "discharged_energy_kwh": [30.0, 10.0, 20.0],
            "coverage_pct": [100.0] * 3,
        }
    )
    result = rank_lowest_enclosures(frame, "charged_energy_kwh", n=2)
    assert result.enclosure_id.tolist() == ["B", "C"]
