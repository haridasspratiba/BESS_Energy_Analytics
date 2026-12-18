import json

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest
import yaml
from test_equipment import fixture

from bess_analytics.equipment import catalog
from bess_analytics.layers import build_layers, check_mapping, clean_asset, deduplicate


def test_identical_and_conflicting_replays_are_order_independent():
    data = pd.DataFrame(
        {
            "Timestamp": pd.to_datetime(["2022-01-01"] * 2 + ["2022-01-02"] * 2),
            "_source_file": ["b", "a", "d", "c"],
            "_source_row": 1,
            "v": [5.0, 5.0, 9.0, 10.0],
            "i": [0.0, 0.0, 4.0, 4.0],
        }
    )
    chosen, lineage, masks, disputed = deduplicate(data)
    pd.testing.assert_frame_equal(chosen, deduplicate(data.iloc[::-1])[0])
    assert chosen._source_file.tolist() == ["a", "c"]
    assert chosen.i.tolist() == [0, 4] and np.isnan(chosen.v.iloc[1])
    assert set(disputed.original_value) == {9, 10} and list(masks) == ["v"]
    assert lineage.selected.sum() == 2


def test_invalid_pair_does_not_erase_current_or_fill_soc():
    data = {
        "cell_voltage_min": np.array([65.535, 3.2, 0.0]),
        "cell_voltage_max": np.array([0.0, 3.0, 0.0]),
        "enclosure_current": np.array([0.0, 20.0, np.nan]),
        "enclosure_soc": np.array([100.0, np.nan, 101.0]),
    }
    clean, flags = clean_asset(data, {}, sign=-1)
    np.testing.assert_allclose(clean["enclosure_current"], [0.0, -20.0, np.nan])
    np.testing.assert_allclose(clean["enclosure_soc"], [100.0, np.nan, np.nan])
    assert flags["cell_voltage_max"].tolist() == [
        "cell_zero",
        "cell_order",
        "zero_review",
    ]
    assert data["enclosure_current"][1] == 20.0


def test_reject_wrong_parent():
    tables = catalog(*fixture())
    tables["equipment_mapping"].loc[0, "bcpc_id"] = "9APCS1-BCPC02"
    with pytest.raises(ValueError, match="parent"):
        check_mapping(tables)


def test_stopped_proxy_holds_affected_channels_only():
    data = {
        name: np.array(vals, float)
        for name, vals in {
            "pcs_ac_power": [0, 300],
            "pcs_capability": [0, 100],
            "dc_input_1_voltage": [10, 900],
            "dc_input_2_voltage": [10, 900],
            "bus_1_current": [3335, 300],
            "bus_2_current": [25, 300],
            "dc_input_1_power": [-1, 270],
            "dc_input_2_power": [3331, 270],
            "module_2_charge_limit": [65535, 0],
            "pcs_ac_setpoint": [130, 60],
        }.items()
    }
    clean, flags = clean_asset(data, {})
    assert flags["dc_input_2_power"].tolist() == ["stopped_dc", "ok"]
    assert flags["bus_1_current"][0] == "stopped_dc"
    assert clean["bus_2_current"][0] == 25 and clean["pcs_ac_setpoint"][0] == 130
    np.testing.assert_allclose(clean["module_2_charge_limit"], [np.nan, 0])


def test_end_to_end_snapshot_and_failed_retry(tmp_path):
    raw, _, site = fixture()
    site["current_multipliers"] = {"9A1BAT1": -1}
    source = tmp_path / "source"
    source.mkdir()
    path = tmp_path / "site.yaml"
    path.write_text(yaml.safe_dump(site))
    raw.index = pd.date_range(
        "2022-01-02 00:00", periods=2, freq="min", name="Timestamp"
    )
    count = "Number of strings with contactor closed (-) [BCPC 01 - 9APCS1]"
    raw.loc[raw.index[0], count] = np.nan
    raw.to_parquet(source / "a.parquet")
    other = raw.copy()
    col = "DC Meter Current (A) [Battery system 9A1BAT1]"
    other.loc[raw.index[0], col] = 12
    other.to_parquet(source / "b.parquet")
    dest = tmp_path / "layers"
    snap = build_layers(source, dest, path)
    checks = json.loads((snap / "transformation_audit.json").read_text())
    assert checks["conflict_candidates"] == 2 and checks["duplicate_rows"] == 2
    assert pq.read_table(snap / "silver/bcpc.parquet")["closed_strings"].null_count == 1
    values = pd.read_parquet(snap / "silver/enclosure.parquet")
    battery = values[values.asset_id == "9A1BAT1"]
    assert battery.enclosure_current_flag.tolist() == ["conflict", "polarity"]
    assert battery.energy_eligible.tolist() == [False, True]
    assert str(battery.operating_day.iloc[0]) == "2022-01-01"
    assert len(values) == 8
    assert (snap / "bronze/a.parquet").read_bytes() == (
        source / "a.parquet"
    ).read_bytes()
    site["current_multipliers"] = {"unknown": -1}
    path.write_text(yaml.safe_dump(site))
    with pytest.raises(ValueError, match="Invalid current"):
        build_layers(source, dest, path)
    assert (dest / "LATEST").read_text().strip() == snap.name
