import numpy as np

from bess_analytics.quality import cell_flags, deadband, direction


def test_cell_codes_order_and_zero_context():
    lo = np.array([0.0, 0.0, 65.535004, 3.0, np.nan, 3.1])
    hi = np.array([0.0, 3.0, 0.0, 3.2, 0.0, 3.0])
    flags = cell_flags(lo, hi)
    assert np.flatnonzero(flags["cell_order"]).tolist() == [2, 5]
    assert np.flatnonzero(flags["cell_zero"]).tolist() == [1, 2]
    assert np.flatnonzero(flags["cell_code"]).tolist() == [2]


def test_direction_ignores_gap_reversal_small_change_and_nulls():
    i = np.array([100.0, 110.0, 110.0, -150.0, -150.0, -150.0, -150.0, 0.0])
    soc = np.array([50.0, 51.0, 52.0, 51.0, 51.01, 52.0, np.nan, 51.0])
    ok, wrong = direction(i, soc, np.array([True, False, True, True, True, True, True]))
    assert np.flatnonzero(ok).tolist() == [1, 5]
    assert np.flatnonzero(wrong).tolist() == [1]


def test_deadband_never_changes_raw_or_converts_missing_to_zero():
    i = np.array([4.5, -4.5, -5.0, 6.0, np.nan, 0.0, 0.0])
    v = np.array([1000.0, 1000.0, 1000.0, 1000.0, 1000.0, 0.0, -3.0])
    before = i.copy()
    actual = deadband(i, v, 4.5)
    np.testing.assert_allclose(actual, [0.0, 0.0, -5.0, 6.0, np.nan, np.nan, np.nan])
    np.testing.assert_equal(i, before)
