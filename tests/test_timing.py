import json

import numpy as np
import pandas as pd
import pytest

from bess_analytics.timing import audit_timing, lag_scan


def readings(offsets):
    return pd.DataFrame(
        {
            "Timestamp": pd.Timestamp("2022-11-01")
            + pd.to_timedelta(offsets, unit="min"),
            "_source_file": "sample",
            "_source_row": range(1, len(offsets) + 1),
            "power": offsets,
        }
    )


def test_midnight_sort_and_missing_day(tmp_path):
    raw = readings([0, -1, 1441])
    ordered = audit_timing(raw, tmp_path)
    assert ordered._source_row.tolist() == [2, 1, 3]
    report = json.loads((tmp_path / "timestamp_quality_report.json").read_text())
    assert not report["files"][0]["ordered"]
    cal = pd.read_csv(tmp_path / "calendar.csv")
    assert cal.operating_day.tolist() == ["2022-10-31", "2022-11-01", "2022-11-02"]
    assert cal.unique_minutes.tolist() == [2, 0, 1]
    assert cal.status.tolist() == ["partial", "unobserved", "partial"]
    assert pd.read_csv(
        tmp_path / "interval_gap_events.csv"
    ).missing_minutes.tolist() == [1440]
    mins = pd.read_csv(tmp_path / "observed_minutes.csv")
    assert mins.window.tolist() == [1, 1, 2]
    assert mins.interval_start.iloc[-1] == "2022-11-02 00:00:00"


@pytest.mark.parametrize("kind", ["identical", "conflicting"])
def test_duplicate_classification(tmp_path, kind):
    raw = readings([1, 1])
    raw.loc[1, "_source_file"] = "second"
    if kind == "conflicting":
        raw.loc[1, "power"] = 99
    with pytest.raises(ValueError, match="Ambiguous"):
        audit_timing(raw, tmp_path)
    report = json.loads((tmp_path / "timestamp_quality_report.json").read_text())
    assert report["duplicate_groups"][0]["kind"] == kind
    assert len(report["overlapping_files"]) == 1


def test_interleaved_exports(tmp_path):
    raw = readings([1, 3, 2])
    raw.loc[2, "_source_file"] = "second"
    with pytest.raises(ValueError, match="Ambiguous"):
        audit_timing(raw, tmp_path)


def test_off_grid(tmp_path):
    with pytest.raises(ValueError, match="Ambiguous"):
        audit_timing(readings([0, 0.5]), tmp_path)


def test_known_delay():
    x = pd.Series(np.random.default_rng(5).normal(size=100))
    best = max(lag_scan(x, x.shift(2)), key=lambda row: row[2])
    assert best[0] == 2
    assert best[2] == pytest.approx(1)
