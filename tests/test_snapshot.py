import base64
import gzip

import numpy as np
import pandas as pd
import pytest

from bess_analytics.snapshot import DAY, T, day_groups, exposure, pack


def test_snapshot_binary_roundtrip():
    x = np.arange(1440, dtype=float) / 7
    x[1] = np.nan
    encoded = pack(x, -x)
    assert encoded == pack(x, -x)
    data = np.frombuffer(gzip.decompress(base64.b64decode(encoded)), dtype="u1")
    np.testing.assert_equal(
        data.reshape(8, -1).T.copy().view("<f8").reshape(2, -1), [x, -x]
    )
    with pytest.raises(ValueError):
        pack(x[:-1])


def test_snapshot_dates():
    days = ["2024-01-01", "2024-01-04"]
    frame = pd.concat(
        [
            pd.DataFrame({DAY: d, T: pd.date_range(d, periods=1441, freq="min")[1:]})
            for d in days
        ],
        ignore_index=True,
    )
    assert [g[T].iloc[-1].hour for g in day_groups(frame, days)] == [0, 0]
    with pytest.raises(ValueError):
        list(day_groups(frame.iloc[1:], days))
    frame.loc[1, T] = frame.loc[0, T]
    with pytest.raises(ValueError):
        list(day_groups(frame, days))


def test_exposure_denominator():
    f = pd.DataFrame(
        {
            DAY: ["a", "a", "b"],
            "low_soc_minutes": [60, 30, 0],
            "high_soc_minutes": [0, 30, 0],
            "soc_minutes": [120, 60, 0],
        }
    )
    x = exposure(f)
    assert x.low_pct[0] == 50 and x.low_enclosure_hours[0] == 1.5
    assert np.isnan(x.high_pct[1])
