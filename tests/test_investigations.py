import numpy as np
import pandas as pd

from bess_analytics.investigations import A, D, T, peers, rank_checks, windows


def test_windows_do_not_span_gaps_or_unselected_minutes():
    t = pd.to_datetime(
        [
            "2020-01-01 00:01",
            "2020-01-01 00:02",
            "2020-01-01 00:03",
            "2020-01-03 00:01",
            "2020-01-03 00:02",
        ]
    )
    f = pd.DataFrame({D: t.date, "ok": [True, False, True, True, True]}, index=t)
    assert [len(x) for x in windows(f, f.ok)] == [1, 1, 2]


def test_peers_exclude_self_different_size_and_different_command():
    p = pd.DataFrame(
        {
            T: [1] * 5,
            A: list("abcde"),
            "pcs_ac_setpoint": [60, 61, 55, 60, 40],
            "pcs_ac_power": [10, 100, 200, 20, 15],
        }
    )
    sizes = pd.Series([4, 4, 4, 6, 4], index=list("abcde"))
    result = peers(p, sizes, "a").iloc[0]
    assert result.peer_kw == 150 and result.peers == 2


def test_rank_sensitivity_no_imputation():
    f = pd.DataFrame(
        {
            "charge_mwh": [1.0, 2.0, np.nan],
            "valid": [1, 10, 0],
            "coverage_pct": [10, 100, 0],
        }
    )
    result = rank_checks(f, 0)
    assert result["rank"].iloc[:2].tolist() == [1, 2]
    assert pd.isna(result["rank"].iloc[-1])
    assert result.eligible.tolist() == [2, 2, 1]
