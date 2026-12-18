import pandas as pd
import pytest

from bess_analytics.config import ConfigurationError, validate_config
from bess_analytics.preprocessing import prepare_bess_wide_measurements
from bess_analytics.validation import validate_inverter_power


def test_validation_compares_summed_enclosure_power_to_direct_input():
    times = pd.date_range("2022-01-01", periods=3, freq="min")
    raw = pd.DataFrame({"Timestamp": times, "_source_file": ["a.parquet"] * 3})
    raw["DC voltage of the BESS1 (Vdc) [Battery Inverter 9APCS1]"] = [1000] * 3
    raw["DC voltage of the BESS2 (Vdc) [Battery Inverter 9APCS1]"] = [1000] * 3
    raw["DC Meter Current (A) [Battery system 9A1BAT1]"] = [1, 2, 3]
    raw["DC Meter Current (A) [Battery system 9A1BAT2]"] = [2, 4, 6]
    raw["DC Meter Current (A) [Battery system 9A1BAT3]"] = [4, 5, 6]
    raw["DC Meter Current (A) [Battery system 9A1BAT4]"] = [3, 5, 7]
    raw["BESS1 DC Input Power (kW) [Battery Inverter 9APCS1]"] = [7, 10, 13]
    raw["BESS2 DC Input Power (kW) [Battery Inverter 9APCS1]"] = [3, 6, 9]
    prepared = prepare_bess_wide_measurements(raw)
    report, overall, detail = validate_inverter_power(raw, prepared)
    assert len(report) == 2
    assert overall["overall_correlation"] == pytest.approx(1.0)
    assert detail.calculated_power_kw.mean() == pytest.approx(8.0)


def test_config_validation_requires_timestamp():
    with pytest.raises(ConfigurationError):
        validate_config({"input": {}, "analysis": {}})


def test_config_validation_accepts_project_defaults():
    validate_config(
        {
            "input": {"timestamp_column": "Timestamp"},
            "analysis": {"max_gap_seconds": 90, "lowest_n": 5},
        }
    )
