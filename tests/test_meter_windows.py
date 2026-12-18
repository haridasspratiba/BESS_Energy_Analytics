import numpy as np
import pandas as pd
import pytest

from bess_analytics.reconciliation import cycle


def sample():
    return pd.DataFrame(
        {
            "timestamp": pd.date_range("2020-01-01 23:59", periods=3, freq="min"),
            "station_active_power": [-6e6, -60000, 51000],
            "station_soc": [5, 91, 6],
            "asset_id": "X",
        }
    )


def test_midnight_start_power_is_outside_window():
    r = cycle(sample())
    assert (
        r["minutes"],
        r["charge_mwh"],
        r["discharge_mwh"],
        r["observed_ratio_pct"],
    ) == (2, 1, 0.85, 85)
    assert cycle(sample().assign(station_active_power=[np.nan, -60000, 51000]))[
        "matched"
    ]


@pytest.mark.parametrize(
    "column,values",
    [
        ("station_active_power", [0, 0, 50]),
        ("station_active_power", [1, np.inf, 5]),
        ("station_soc", [5, 90, 7]),
        ("station_soc", [-1, 90, 0]),
        ("asset_id", ["X", "X", "Y"]),
        ("timestamp", pd.date_range("2020", periods=3, freq="2min")),
        ("timestamp", pd.to_datetime(["2020", "2020", "2020"])),
    ],
)
def test_ineligible(column, values):
    assert not cycle(sample().assign(**{column: values}))["matched"]


from bess_analytics.meter_review import compare, state_flags


def test_directional_screen_preserves_anomaly_and_reverse():
    a, b = pd.Series([120.0, -10, 0, np.nan, 200]), pd.Series([140.0, 10, 40, 80, 180])
    r = compare(a, b, 2, 1)
    assert (
        r["included_minutes"],
        r["opposite_minutes"],
        r["idle_from_minutes"],
        r["missing_from_minutes"],
    ) == (4, 1, 1, 1)
    assert r["warning"] and r["to_over_from_pct"] > 100
    assert r["sum_interval_absolute_mwh"] > r["absolute_net_mwh"]
    assert compare(a, b, 2, 1, floor=100)["included_minutes"] == 2
    assert np.isnan(compare(a, b, 2, -1)["coverage_pct"])
    assert np.isnan(compare(a * 0, b, 2, 1)["to_over_from_pct"])


def test_low_positive_voltage_requires_state_and_contradiction():
    f = pd.DataFrame(
        {
            "asset_id": "A",
            "raw_dc_input_1_voltage": [900, 10, 10],
            "raw_bus_1_current": [300, 0, 25],
            "raw_dc_input_1_power": [270, 0, 3000],
            "raw_pcs_capability": [100, 0, 0],
            "raw_pcs_ac_power": [260, 0, 0],
        }
    )
    flags = state_flags(f, 1)
    assert flags.suspect.tolist() == [False, False, True]
    assert flags.vi_kw.iloc[-1] == 0.25
