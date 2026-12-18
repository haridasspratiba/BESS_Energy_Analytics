import numpy as np
import pandas as pd
import pytest

from bess_analytics.profiling import classify, describe, dynamics, precision, summarize


def test_finite_statistics():
    values = np.array([-1.0, 0.0, 0.0, 3.0, np.nan, np.inf, -np.inf])
    result = describe(values)
    assert (result["valid"], result["infinite"], result["missing"]) == (4, 2, 1)
    assert result["nonfinite_pct"] == pytest.approx(300 / 7)
    assert result["distinct"] == 3 and result["zero_pct"] == 50
    assert result["negative_pct"] == 25 and result["modal_value_pct"] == 50
    clean = pd.Series(values[:4])
    for key in ("variance", "std", "skewness", "median"):
        method = {"variance": "var", "skewness": "skew"}.get(key, key)
        assert result[key] == pytest.approx(getattr(clean, method)())
    assert result["iqr"] == pytest.approx(1.0)


def test_null_and_constant_are_different():
    empty = describe(np.array([np.nan, np.nan]))
    assert not empty["constant"] and empty["valid"] == 0 and "mean" not in empty
    constant = describe(np.array([1.0, 1.0, np.nan]))
    assert constant["constant"] and constant["std"] == 0


def test_flatline_stops_at_gaps_and_nan():
    x = np.array([1.0, 1.0, 1.0, 1.0, 1.0, np.nan, 9.0])
    result, hits = dynamics(x, np.array([True, False, True, True, True, True]))
    assert result["longest_equal_minutes"] == 3
    assert result["adjacent_pairs"] == 3 and result["repeated_runs"] == 2
    assert result["unchanged_pct"] == 100 and not hits.size


def test_jump_and_sentinel():
    x = np.r_[np.zeros(300), 65535.0, 65.535]
    stats, hits = dynamics(x, np.ones(len(x) - 1, dtype=bool))
    assert hits.tolist() == [300, 301] and stats["peak_abs_change_per_minute"] == 65535
    assert precision(x)["count_65_535"] == precision(x)["count_65535"] == 1


def test_provisional_mode_boundaries():
    power = np.array([-1001.0, -1000.0, 0.0, 1000.0, 1001.0, np.nan, np.inf])
    assert classify(power, 1000).tolist() == [
        "charge",
        "idle",
        "idle",
        "idle",
        "discharge",
        "unknown",
        "unknown",
    ]
    with pytest.raises(ValueError):
        classify(power, -1)


def test_completeness_weighting():
    table = pd.DataFrame(
        {
            "file": ["x", "x"],
            "expected": [2, 8],
            "valid": [0, 8],
            "missing": [2, 0],
            "infinite": [0, 0],
        }
    )
    assert summarize(table, "file").finite_pct.iloc[0] == 80
