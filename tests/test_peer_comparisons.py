import numpy as np
import pandas as pd
import pytest

from bess_analytics.peer_comparisons import EnergyPeers, daily_matches, inverter_matches
from bess_analytics.rankings import ranked


def test_energy_requires_every_target_minute_and_other_parent():
    clock = pd.to_datetime(["2022-01-01 23:59", "2022-01-02 00:00", "2022-01-02 00:01"])
    samples = {
        "target": [-60, 0, np.nan],
        "sibling": [-900, -900, 0],
        "wrong_size": [-600, -600, 0],
        "missing_zero": [-240, np.nan, 0],
        "good": [-120, 60, -900],
        "other": [60, -240, np.nan],
    }
    mins = (
        pd.DataFrame(samples, index=clock)
        .rename_axis("timestamp")
        .reset_index()
        .melt(id_vars="timestamp", var_name="enclosure_id", value_name="power_kw")
    )
    meta = pd.DataFrame(
        {
            "enclosure_id": list(samples),
            "inverter_id": list("AABCDE"),
            "enclosures_per_pcs": [4, 4, 6, 4, 4, 4],
            "quality_status": "partial",
        }
    )
    peers = EnergyPeers(mins.sample(frac=1, random_state=2), meta)
    target = meta.iloc[:1].assign(
        date=pd.Timestamp("2022-01-01").date(),
        valid_minutes=2,
        expected_minutes=2,
        charged_energy_kwh=1.0,
        discharged_energy_kwh=0.0,
        invalid_minutes=0,
        unknown_minutes=0,
        coverage_pct=100.0,
        dc_input=1,
    )
    charge = ranked(target, "charged_energy_kwh", 1, peers, daily=True).iloc[0]
    assert (
        charge.peer_count,
        charge.peer_median_kwh,
        charge.difference_from_peer_kwh,
    ) == (2, 3, -2)
    assert charge.difference_from_peer_pct == pytest.approx(-200 / 3)
    assert ranked(target, "discharged_energy_kwh", 1, peers).peer_median_kwh.item() == 1
    with pytest.raises(ValueError, match="minute counts"):
        ranked(target.assign(valid_minutes=1), "charged_energy_kwh", 1, peers)


def test_energy_no_peers_and_real_zero_denominator():
    meta = pd.DataFrame(
        {
            "enclosure_id": ["a", "b"],
            "inverter_id": ["P", "Q"],
            "enclosures_per_pcs": 4,
            "quality_status": "complete",
        }
    )
    target = meta.iloc[:1].assign(
        valid_minutes=1,
        expected_minutes=1,
        charged_energy_kwh=1.0,
        invalid_minutes=0,
        unknown_minutes=0,
        coverage_pct=100.0,
        dc_input=1,
    )
    for value in (np.nan, 0.0):
        mins = meta.assign(timestamp=pd.Timestamp("2020"), power_kw=[-60.0, value])
        row = ranked(target, "charged_energy_kwh", 1, EnergyPeers(mins, meta)).iloc[0]
        assert row.peer_count == int(np.isfinite(value))
        assert pd.isna(row.difference_from_peer_pct)
        if pd.isna(value):
            assert pd.isna(row.peer_median_kwh) and pd.isna(
                row.difference_from_peer_kwh
            )
        else:
            assert row.peer_median_kwh == 0 and row.difference_from_peer_kwh == 1


def test_strict_discharge_thresholds_and_empty_day():
    ids = list("ABCDEFG")
    sizes = pd.Series([4] * 6 + [6], index=ids)
    data = pd.DataFrame(
        {
            "timestamp": 1,
            "asset_id": ids,
            "operating_day": "day",
            "pcs_ac_power": [100, 200, 300, 400, 500, 600, 700],
            "pcs_soc": [50, 45, 55, 50, 50, 50, 50],
            "pcs_ac_setpoint": [50, 45, 55, 50, 50, 50, 50],
            "pcs_capability": 100.0,
        }
    )
    result = inverter_matches(data, sizes, "A")
    assert result.peers.item() == 5 and result.peer_kw.item() == 400
    daily = daily_matches(result, ["day", "other"])
    assert daily.matched_minutes.tolist() == [1, 0]
    assert daily.below_median_pct.iloc[0] == 75
    assert pd.isna(daily.actual_median_kw.iloc[1])
    for i, key, value in [
        (0, "pcs_capability", 75),
        (1, "pcs_capability", 99),
        (2, "pcs_soc", 55.1),
        (0, "pcs_soc", np.nan),
        (1, "pcs_ac_setpoint", 44.9),
        (0, "pcs_ac_setpoint", 49),
        (2, "pcs_ac_power", np.nan),
        (0, "pcs_ac_power", np.inf),
    ]:
        changed = data.copy()
        changed[key] = changed[key].astype(float)
        changed.loc[i, key] = value
        empty = inverter_matches(changed, sizes, "A")
        assert empty.empty
        assert daily_matches(empty, ["day"]).below_peer_minutes.isna().all()
