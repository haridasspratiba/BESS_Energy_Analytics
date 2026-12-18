import pandas as pd
import pytest

from bess_analytics.equipment import catalog, parse
from bess_analytics.signals import SIGNALS


def fixture():
    site = {
        "station_id": "BESS",
        "sample_seconds": 60,
        "expected": {
            "blocks": ["9A"],
            "pcs_per_block": 1,
            "pcs": 1,
            "bcpc": 2,
            "enclosures": 4,
            "four_enclosure_pcs": 1,
            "six_enclosure_pcs": 0,
            "signals": 39,
            "signal_types": 25,
        },
        "inferred": {
            "lower": {"bus": 2, "controller": 1},
            "higher": {"bus": 1, "controller": 2},
            "strings_per_enclosure": 8,
        },
        "review": {"voltage_assignment": [], "polarity": []},
    }
    assets = {
        "station": ["BESS"],
        "pcs": ["Battery Inverter 9APCS1"],
        "bcpc": ["BCPC 01 - 9APCS1", "BCPC 02 - 9APCS1"],
        "enclosure": [f"Battery system 9A1BAT{i}" for i in range(1, 5)],
    }
    values = {
        f"{label} [{asset}]": [1.0, 2.0]
        for label, spec in SIGNALS.items()
        for asset in assets[spec["level"]]
    }
    values["DC Current bus 1 (A) [Battery Inverter 9APCS1]"] = [6.0, 8.0]
    values["DC Current bus 2 (A) [Battery Inverter 9APCS1]"] = [2.0, 4.0]
    for i in (3, 4):
        values[f"DC Meter Current (A) [Battery system 9A1BAT{i}]"] = [3.0, 4.0]
    inventory = pd.DataFrame(
        {
            "column": list(values),
            "file": "test",
            "role": "telemetry",
            "dtype": "float64",
        }
    )
    return pd.DataFrame(values), inventory, site


def test_complete_graph_and_scores():
    tables = catalog(*fixture())
    master = tables["asset_master"].set_index("asset_id")
    assert master.index.is_unique
    assert master.loc["9A1BAT1", "asset_path"] == (
        "BESS / 9A / 9APCS1 / 9APCS1-BESS2 / 9APCS1-BCPC01 / 9A1BAT1"
    )
    assert tables["signal_dictionary"].signal.nunique() == 25
    score = tables["mapping_evidence"].iloc[0]
    assert score.current_a_lower_to_2_mae == 0
    assert score.current_a_lower_to_1_mae == 4


def test_reject_orphan():
    raw, inv, site = fixture()
    inv.column = inv.column.str.replace("9A1BAT1", "9A2BAT1")
    with pytest.raises(ValueError, match="Orphan"):
        catalog(raw, inv, site)


def test_reject_duplicate_and_incomplete_tags():
    raw, inv, site = fixture()
    with pytest.raises(ValueError, match="Duplicate"):
        catalog(raw, pd.concat([inv, inv]), site)
    with pytest.raises(ValueError, match="Incomplete"):
        catalog(raw, inv.iloc[1:], site)


def test_reject_wrong_equipment_and_controller_collision():
    with pytest.raises(ValueError, match="unexpected equipment"):
        parse("BESS SOC (%) [Battery Inverter 9APCS1]")
    raw, inv, site = fixture()
    site["inferred"]["higher"]["controller"] = 1
    with pytest.raises(ValueError, match="controller"):
        catalog(raw, inv, site)
