import numpy as np
import pandas as pd
import pytest

from bess_analytics.electrical import energy, sign_check, wiring_scores
from bess_analytics.preprocessing import prepare_bess_wide_measurements


def test_polarity_and_one_minute_gaps():
    current = np.array([0.0, -150.0, -200.0, -110.0, 50.0])
    soc = np.array([10.0, 9.0, 8.0, 9.0, 10.0])
    peers = np.full(5, 140.0)
    ok, reverse, paired, opposite = sign_check(
        current, soc, peers, np.array([True, False, True, True])
    )
    assert ok.tolist() == [False, True, False, True, False]
    assert reverse.sum() == 1 and paired.sum() == opposite.sum() == 3


def test_balanced_partition_scoring():
    current = {str(i): np.array([float(i), 0.0]) for i in range(4)}
    bus = [np.array([5.0, 100.0]), np.array([1.0, 0.0])]
    results = list(wiring_scores(current, bus, np.array([True, False])))
    assert len(results) == 6
    best = min(results, key=lambda r: r["mae_a"])
    assert best["input1"] == "2|3" and best["mae_a"] == 0
    assert best["asymmetric_pairs"] == 0 and np.isnan(best["asymmetric_mae_a"])


def test_raw_preserved_sign_and_voltage_gate():
    fields = {
        "Timestamp": pd.date_range("2022-01-01", periods=3, freq="min"),
        "_source_file": "s",
    }
    for i in range(1, 5):
        fields[f"DC Meter Current (A) [Battery system 9A1BAT{i}]"] = [120.0, 0.0, -5.0]
    for j in (1, 2):
        fields[f"DC voltage of the BESS{j} (Vdc) [Battery Inverter 9APCS1]"] = [
            1000 * j,
            1,
            -1,
        ]
    data = pd.DataFrame(fields)
    result = prepare_bess_wide_measurements(data, current_multipliers={"9A1BAT1": -1})
    battery = result[result.enclosure_id == "9A1BAT1"]
    assert battery.raw_current_a.tolist() == [120, 0, -5]
    assert battery.current_a.tolist() == [-120, 0, 5]
    np.testing.assert_allclose(battery.power_kw, [-240, 0, np.nan])
    for config in ({"bad": -1}, {"9A1BAT1": 0}, {"9A1BAT1": True}):
        with pytest.raises(ValueError):
            prepare_bess_wide_measurements(data, current_multipliers=config)


def test_minute_conversion_and_unknowns():
    result = energy(np.array([-120.0, 60.0, 50.0]), np.array([1000.0, 1000.0, 0.0]))
    assert result == {"minutes": 2, "charge_mwh": 0.002, "discharge_mwh": 0.001}
    assert np.isnan(energy(np.array([np.nan]), np.array([900.0]))["charge_mwh"])
