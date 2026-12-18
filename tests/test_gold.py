import numpy as np
import pandas as pd
import pytest

from bess_analytics.gold import DAY, ID, T, cycle, energy, events, tracking


def test_cycle_rejects_incomplete_and_unmatched():
    f = pd.DataFrame(
        {
            T: pd.date_range("2020", periods=3, freq="min"),
            "station_active_power": [-9000, -100, 80],
            "station_soc": [5, 90, 6],
        }
    )
    assert cycle(f)["observed_ratio_pct"] == pytest.approx(80)
    assert not cycle(f.assign(station_soc=[5, 90, 7]))["matched"]
    assert not cycle(f.assign(station_soc=[5, 35, 5]))["matched"]
    assert not cycle(f.assign(station_active_power=[-100, np.nan, 80]))["matched"]
    assert not cycle(
        f.assign(
            timestamp=f.timestamp.where(f.index < 2, f.timestamp + pd.Timedelta(days=1))
        )
    )["matched"]


def test_events_break_on_gaps_and_unknown():
    f = pd.DataFrame(
        {
            T: pd.to_datetime(
                [
                    "2020-01-01 00:01",
                    "2020-01-02 00:01",
                    "2020-01-02 00:02",
                    "2020-01-02 00:03",
                    "2020-01-02 00:04",
                ]
            ),
            DAY: 1,
            ID: "P",
            "cap": [0, 0, None, 90, 100],
        }
    )
    e = events(f, f.cap.lt(100), f.cap.eq(100))
    assert e.minutes.tolist() == [1, 1, 1]
    assert e.recovered.tolist() == [False, False, True]


def test_directional_weighting_and_strict_threshold():
    f = pd.DataFrame(
        {
            DAY: 1,
            "command": [-30000, 60000, 20000, 50000],
            "actual": [-33000, -6000, 0, None],
        }
    )
    r = tracking(f, [DAY], 20000).iloc[0]
    assert r.minutes == 2 and r.opposite == 1
    assert r.delivery_pct == pytest.approx(30)
    assert r.shortfall_mwh == pytest.approx(1.1)


def test_energy_preserves_missing_and_idle():
    f = pd.DataFrame({ID: ["A", "A", "B"], "kw": [-60, 3, None]})
    r = energy(f, f.kw, [ID], 5)
    assert r.idle_minutes.tolist() == [1, 0]
    assert r.net_mwh.iloc[0] == pytest.approx(-57 / 60000)
    assert np.isnan(r.throughput_mwh.iloc[1])
