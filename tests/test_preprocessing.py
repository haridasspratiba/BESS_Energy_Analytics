import pandas as pd
import pytest

from bess_analytics.preprocessing import build_topology, prepare_bess_wide_measurements


def make_wide(count=4):
    timestamps = pd.date_range("2022-01-01 00:00", periods=3, freq="min")
    data = {"Timestamp": timestamps, "_source_file": ["x.parquet"] * 3}
    inverter = "9APCS1"
    data[f"DC voltage of the BESS1 (Vdc) [Battery Inverter {inverter}]"] = [1000] * 3
    data[f"DC voltage of the BESS2 (Vdc) [Battery Inverter {inverter}]"] = [1100] * 3
    for idx in range(1, count + 1):
        data[f"DC Meter Current (A) [Battery system 9A1BAT{idx}]"] = [10 * idx] * 3
    return pd.DataFrame(data)


def test_maps_four_enclosures_two_per_input():
    result = prepare_bess_wide_measurements(make_wide(4))
    assert len(result) == 12
    assert set(result.loc[result.dc_input == 2, "enclosure_id"]) == {
        "9A1BAT1",
        "9A1BAT2",
    }
    assert set(result.loc[result.dc_input == 1, "enclosure_id"]) == {
        "9A1BAT3",
        "9A1BAT4",
    }
    assert result.loc[result.enclosure_id == "9A1BAT1", "power_kw"].iloc[0] == 11
    assert result.loc[result.enclosure_id == "9A1BAT3", "power_kw"].iloc[0] == 30


def test_maps_six_enclosures_three_per_input():
    result = prepare_bess_wide_measurements(make_wide(6))
    assert set(result.loc[result.dc_input == 2, "enclosure_id"]) == {
        "9A1BAT1",
        "9A1BAT2",
        "9A1BAT3",
    }
    assert set(result.loc[result.dc_input == 1, "enclosure_id"]) == {
        "9A1BAT4",
        "9A1BAT5",
        "9A1BAT6",
    }
    topology = build_topology(result)
    assert topology.iloc[0].enclosure_count == 6
    assert topology.iloc[0].enclosures_per_dc_input == 3


def test_rejects_invalid_topology():
    wide = make_wide(4).drop(columns=["DC Meter Current (A) [Battery system 9A1BAT4]"])
    with pytest.raises(ValueError, match="expected sequential"):
        prepare_bess_wide_measurements(wide)
