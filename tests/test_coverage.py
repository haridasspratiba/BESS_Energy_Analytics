import numpy as np
import pandas as pd

from bess_analytics.coverage import coabsence, coverage_rows, eligibility, gap_runs


def test_split_missing_runs_at_unrecorded_days():
    missing = np.array([True, False, True, True, True, True])
    adjacent = np.array([True, True, True, False, True])
    assert gap_runs(missing, adjacent) == [(0, 0), (2, 3), (4, 5)]
    assert gap_runs(~np.ones(6, dtype=bool), adjacent) == []


def test_union_preserves_zero_current_and_rejects_bad_voltage():
    current = np.array([0, np.nan, 3, 2, 5, np.inf, 2])
    voltage = np.array([900, np.nan, 0, -1, np.inf, 900, 500])
    flags = eligibility(current, voltage)
    assert flags["excluded"].tolist() == [False, True, True, True, True, True, False]
    assert flags["overlap"].sum() == 1


def test_unknown_partial_complete():
    mapping = pd.DataFrame(
        {"enclosure_id": ["a"], "pcs_id": ["p"], "dc_input_id": ["v"], "bcpc_id": ["c"]}
    )
    reasons = eligibility(np.array([[0], [1], [np.nan], [np.nan]]), np.ones((4, 1)))
    result = coverage_rows(mapping, reasons, np.array([1, 2, 2, 3]), "day")
    assert result.status.tolist() == ["complete", "partial", "unknown"]
    assert result.coverage_pct.tolist() == [100, 50, 0]
    assert "energy" not in result.columns


def test_coincident_gaps():
    mapping = pd.DataFrame({"enclosure_id": ["a"], "pcs_id": ["p"]})
    x = np.array([np.nan, 1, 2, np.nan])
    y = np.array([1, np.nan, 2, np.nan])
    values = {("a", "enclosure_current"): x, ("a", "enclosure_soc"): y}
    for i in [1, 2]:
        values["p", f"dc_input_{i}_voltage"] = x
        values["p", f"bus_{i}_current"] = y
        values["p", f"dc_input_{i}_power"] = x
    first, second = dict(coabsence(values, mapping)).values()
    assert first.iloc[0, 1:].tolist() == [1, 1, 1, 1]
    assert second.all_three.tolist() == [1, 1]
    assert second.voltage_power.tolist() == [1, 1]


def test_unknown_energy_does_not_become_zero():
    from bess_analytics.pipeline import _build_station_daily

    daily = pd.DataFrame(
        {
            "date": ["a", "b"],
            "enclosure_id": ["x", "x"],
            "charged_energy_kwh": [np.nan, 0.0],
            "discharged_energy_kwh": [np.nan, 0.0],
            "coverage_pct": [0, 100],
            "valid_intervals": [0, 1],
            "expected_intervals": [1, 1],
        }
    )
    result = _build_station_daily(daily)
    assert result.enclosures_reporting.tolist() == [0, 1]
    for col in ["charged_energy_kwh", "discharged_energy_kwh"]:
        assert pd.isna(result[col][0]) and result[col][1] == 0
