import numpy as np
import pandas as pd

from bess_analytics.robustness import (
    A,
    T,
    baselines,
    energy,
    neighbors,
    ranks,
    run_lengths,
)


def test_baseline_excludes_self_and_sparse_inverters():
    frame = pd.DataFrame(
        [
            (k, 1, v)
            for k, v in enumerate([90, 10, 11, 12, 13, 14, 500])
            for _ in range(9 if k == 6 else 10)
        ],
        columns=["pcs_id", "band", "mv"],
    )
    r = baselines(frame, ["band"]).set_index("pcs_id")
    assert r.loc[0, "peer_count"] == 5
    assert r.loc[0, "peer_mv"] == 12
    assert r.loc[0, "mad_mv"] == 1
    sparse = baselines(frame[frame.pcs_id != 5], ["band"]).set_index("pcs_id")
    assert np.isnan(sparse.loc[0, "peer_mv"])


def test_ranks_and_unknown_energy():
    x = pd.DataFrame({A: ["B", "A", "C", "D"], "power": [-5, -5, None, 0]})
    result = energy(x, x.power)
    assert np.isnan(result.loc["C", "charge"])
    assert result.loc["D", "charge"] == 0
    order = ranks(result.charge)
    assert order.loc["A"] == 2 and order.loc["B"] == 3 and pd.isna(order.loc["C"])


def test_persistence_requires_contiguous_positive_minutes_same_asset():
    frame = pd.DataFrame(
        {
            A: list("AAAAABB"),
            T: pd.to_datetime(
                [
                    "2022-01-01 00:01",
                    "2022-01-01 00:02",
                    "2022-01-01 00:03",
                    "2022-01-01 00:04",
                    "2022-01-03 00:01",
                    "2022-01-03 00:02",
                    "2022-01-03 00:03",
                ]
            ),
        }
    )
    assert run_lengths(
        frame, pd.Series([True, True, False, True, True, True, True])
    ).tolist() == [2, 2, 0, 1, 1, 2, 2]


def test_neighbors_exclude_siblings_and_incomplete_observations():
    scores = pd.DataFrame(
        {"median_residual_mv": range(7), "p95_z": range(7), "eligible": True}
    )
    scores.index.name = A
    period = pd.DataFrame(
        {
            "pcs_size": 4,
            "kwh_per_valid_minute": range(7),
            "coverage_pct": [100] * 6 + [50],
        }
    )
    m = pd.DataFrame({"enclosure_id": range(7), "pcs_id": list("aabcdef")})
    d = neighbors(scores, period, m).set_index(A)
    assert pd.isna(d.loc[0, "distance"]) and pd.isna(d.loc[6, "distance"])
    assert d.loc[3, "distance"] > 0
