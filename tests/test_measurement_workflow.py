"""Business rules at the boundaries between measurement, aggregation and reporting."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bess_analytics.capability import capability
from bess_analytics.energy_calculations import calculate_daily_enclosure_energy
from bess_analytics.layers import clean_asset
from bess_analytics.preprocessing import prepare_bess_wide_measurements
from bess_analytics.publication import publish
from bess_analytics.reconciliation import cycles, residual
from bess_analytics.robustness import classify
from bess_analytics.site import demo
from tools.build_performance import compare


def minutes(n, asset="P"):
    return pd.DataFrame(
        {
            "timestamp": pd.date_range("2022-01-01 00:01", periods=n, freq="min"),
            "asset_id": asset,
            "operating_day": pd.Timestamp("2022-01-01"),
        }
    )


def test_current_to_daily_energy():
    values = {"Timestamp": minutes(6).timestamp, "_source_file": "sample"}
    for i in range(1, 5):
        values[f"DC Meter Current (A) [Battery system 9A1BAT{i}]"] = [
            120.0,
            -60.0,
            0.0,
            np.nan,
            10.0,
            10.0,
        ]
    for bus in (1, 2):
        values[f"DC voltage of the BESS{bus} (Vdc) [Battery Inverter 9APCS1]"] = [
            1000.0,
            500.0,
            800.0,
            900.0,
            0.0,
            np.nan,
        ]
    frame = prepare_bess_wide_measurements(
        pd.DataFrame(values), current_multipliers={"9A1BAT1": -1}
    )
    daily, _ = calculate_daily_enclosure_energy(frame)
    row = daily.set_index("enclosure_id").loc["9A1BAT1"]
    assert (row.charged_energy_kwh, row.discharged_energy_kwh) == (2, 0.5)
    assert (row.valid_minutes, row.invalid_minutes, row.unknown_minutes) == (3, 1, 2)


def test_soc_and_controller_limits():
    clean, flags = clean_asset(
        {
            "enclosure_soc": np.array([-1.0, 0.0, 100.0, 101.0, np.nan]),
            "closed_strings": np.array([-1.0, 0.0, 16.0, 17.0, 2.5]),
        },
        {},
        nominal=16,
    )
    np.testing.assert_allclose(clean["enclosure_soc"], [np.nan, 0, 100, np.nan, np.nan])
    np.testing.assert_allclose(clean["closed_strings"], [np.nan, 0, 16, np.nan, np.nan])
    assert flags["closed_strings"].tolist() == [
        "strings",
        "ok",
        "ok",
        "strings",
        "strings",
    ]


def test_capability_missing_and_partial(tmp_path):
    p = minutes(5).assign(pcs_capability=[0.0, 50.0, np.nan, 50.0, 100.0])
    capability(
        tmp_path,
        pd.concat(
            [p, p.assign(asset_id="Q", pcs_capability=np.nan)], ignore_index=True
        ),
        pd.DataFrame({"pcs_id": ["P", "P", "Q"]}),
    )
    daily = pd.read_csv(tmp_path / "pcs_capability_daily.csv").set_index("asset_id")
    assert daily.loc["P", "downstream_enclosure_minutes"] == 6
    assert daily.loc["P", "deficit_pp_hours"] == pytest.approx(200 / 60)
    assert (
        daily.loc[
            "Q",
            ["deficit_pp_hours", "restricted_minutes", "downstream_enclosure_minutes"],
        ]
        .isna()
        .all()
    )
    assert pd.read_csv(tmp_path / "restrictions.csv").minutes.tolist() == [2, 1]


def test_overlapping_restrictions_count_only_uncovered_child_minutes():
    p = minutes(10).assign(
        pcs_capability=[0] * 5 + [100] * 5,
        dc_input_1_power_flag="ok",
        dc_input_2_power_flag="ok",
        dc_input_1_power=100,
        dc_input_2_power=100,
        bus_1_current=100,
        bus_2_current=100,
        dc_input_1_voltage=1000,
        dc_input_2_voltage=1000,
    )
    b = minutes(10, "B").assign(
        pcs_id="P", amps=100, closed_strings=15, nominal_strings=16
    )
    e = pd.concat(
        [minutes(10, "A").assign(power_kw=5), minutes(10, "C").assign(power_kw=100)],
        ignore_index=True,
    ).assign(
        enclosure_current_flag="ok",
        enclosure_soc=5,
        pcs_id="P",
        dc_input_id="P-BESS1",
        cell_spread_v=0.01,
    )
    m = pd.DataFrame({"pcs_id": ["P", "P"], "bcpc_id": "B", "dc_input_id": "P-BESS1"})
    rules, _, overlap = classify(
        e,
        p,
        b,
        minutes(10, "S").assign(command=0, actual=0),
        e.assign(robust_z=np.nan, flag=False),
        m,
    )
    assert overlap.loc[0, ["controller_overlap", "soc_overlap"]].tolist() == [5, 5]
    assert rules.set_index("category").minutes.to_dict() == {
        "PCS restriction": 5,
        "SOC limit": 5,
        "battery/string restriction": 5,
    }


def test_meter_matched_only_and_zero_reference():
    result = residual(
        minutes(5),
        pd.Series([400.0, np.nan, 7.0, 99.0, np.nan]),
        pd.Series([200.0, 300.0, 0.0, np.nan, -200.0]),
        "pair",
    ).set_index("mode")
    assert result.loc["discharge", "pairs"] == 1
    assert result.loc["discharge", "signed_mwh"] == pytest.approx(200 / 60000)
    assert result.loc["idle", "mae"] == 7
    assert pd.isna(result.loc["idle", "median_ratio"])
    assert pd.isna(result.loc["charge", "signed_mwh"])


def test_cycle_selection_does_not_bridge_days(tmp_path):
    charge = minutes(120).assign(
        station_active_power=-30000.0, station_soc=np.linspace(5, 95, 120)
    )
    discharge = minutes(120).assign(
        station_active_power=24000.0, station_soc=np.linspace(95, 5, 120)
    )

    def shift(frame, **offset):
        return frame.assign(timestamp=frame.timestamp + pd.Timedelta(**offset))

    stream = pd.concat(
        [
            charge,
            shift(discharge, days=2),
            shift(charge, days=4),
            shift(discharge, days=4, hours=2),
        ],
        ignore_index=True,
    )
    cycles(tmp_path, stream, pd.Series(0.0, index=stream.timestamp))
    chosen = pd.read_csv(tmp_path / "cycles.csv")
    assert chosen.minutes.tolist() == [239]
    assert chosen.observed_ratio_pct.tolist() == pytest.approx([100*24000*120/(30000*119)])


def test_shuffled_files_same_totals(tmp_path):
    path = demo(tmp_path / "original")
    frame = pd.read_parquet(path)
    results = []
    for order in (0, 1):
        folder = tmp_path / str(order)
        folder.mkdir()
        for i in (0, 1):
            frame.iloc[i::2].iloc[::-1].to_parquet(
                folder / f"{i ^ order}.parquet", index=False
            )
        release = publish(
            folder,
            tmp_path / "out",
            Path(__file__).parents[1] / "src/bess_analytics/site.example.yaml",
        )
        results.append(
            [(release / file).read_bytes() for file in ("daily.csv", "period.csv")]
        )
    assert results[0] == results[1]


def test_validation_rejects_duplicate_missing_and_false_zero():
    expected = pd.DataFrame({"id": ["A", "B"], "value": [0.0, np.nan]})
    for bad in (expected.fillna(0), expected.head(1), pd.concat([expected, expected])):
        with pytest.raises((ValueError, AssertionError)):
            compare(expected, bad, ["id"], "energy")
