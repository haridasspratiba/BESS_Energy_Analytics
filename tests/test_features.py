import numpy as np
import pandas as pd

from bess_analytics.features import ramp


def test_changes_stop_at_gaps_and_missing_values():
    d = pd.DataFrame(
        {
            "asset_id": ["a"] * 5 + ["b"],
            "timestamp": pd.to_datetime(
                [
                    "2022-01-01 00:00",
                    "2022-01-01 00:01",
                    "2022-01-03 00:00",
                    "2022-01-03 00:01",
                    "2022-01-03 00:02",
                    "2022-01-03 00:03",
                ]
            ),
            "value": [1, 3, 5, np.nan, 7, 90],
        }
    )
    np.testing.assert_allclose(
        ramp(d, "value"), [np.nan, 2, np.nan, np.nan, np.nan, np.nan]
    )
