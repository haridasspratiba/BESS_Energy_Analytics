import base64
import gzip

import numpy as np
import pytest

from tools.build_performance import benchmarks, channel, pool


def pack(values):
    raw = np.asarray(values, dtype="<f8").view("u1").reshape(-1, 8).T.tobytes()
    return base64.b64encode(gzip.compress(raw)).decode()


def test_mask_keeps_zero_and_rejects_missing_peer():
    p = np.array([[0.0, -2.0, np.nan], [np.nan, 1.0, 2.0], [1.0, -3.0, 50.0]])
    assert pool(p, ["a", "b", "c"], np.array([True, True, False])) == {
        "a": [2.0, 0.0],
        "c": [3.0, 1.0],
    }


def test_snapshot_zero_voltage_unknown_and_mismatch():
    amps = np.zeros(1440)
    amps[:3] = [-120, 60, 90]
    v = np.full(1440, 1000.0)
    v[2] = 0
    traces = {"a": [pack(amps)], "b": [pack(np.full(1440, np.nan))], "v": [pack(v)]}
    np.testing.assert_array_equal(channel(traces["a"][0]), amps)
    a = {
        "id": "a",
        "day": "x",
        "input": "v",
        "charge": 2.0,
        "discharge": 1.0,
        "valid": 1439,
    }
    b = {
        "id": "b",
        "day": "x",
        "input": "v",
        "charge": None,
        "discharge": None,
        "valid": 0,
    }
    data = {"days": ["x"], "records": [a, b]}
    assert benchmarks(data, traces) == [{"a": [2.0, 1.0]}]
    assert b["pool"] is None
    a["valid"] = 1440
    with pytest.raises(ValueError, match="coverage"):
        benchmarks(data, traces)
