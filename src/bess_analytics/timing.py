"""Audit minute-ending timestamps without filling missing observations."""

import json
from pathlib import Path

import pandas as pd

MINUTE = pd.Timedelta(minutes=1)
POWER = "BESS active power (kW) [BESS]"
REQUEST = "External active power setpoint (kW) [BESS]"


def lag_scan(reference, response):
    """Compare changes over a common sample. Positive lag means response follows."""
    x, y = reference.diff(), response.diff()
    paired = pd.DataFrame({lag: y.shift(-lag) for lag in range(-5, 6)})
    paired["x"] = x
    paired = paired.dropna()
    x = paired.pop("x")
    for lag, series in paired.items():
        valid = len(x) >= 3 and x.nunique() > 1 and series.nunique() > 1
        yield lag, len(x), x.corr(series) if valid else None


def _alignment(frame, clock, out):
    columns = [c for c in frame if c.startswith("Power Inverter AC (kW) [")]
    pairs = {}
    if POWER in frame and REQUEST in frame:
        pairs["setpoint_to_station"] = (frame[REQUEST], frame[POWER])
    if POWER in frame and columns:
        total = frame[columns].sum(axis=1, min_count=len(columns))
        pairs["station_to_pcs_sum"] = (frame[POWER], total)
    windows = clock.diff().ne(MINUTE).cumsum()
    rows = []
    for label, (x, y) in pairs.items():
        for window, indices in windows.groupby(windows).groups.items():
            for lag, n, r in lag_scan(x.loc[indices], y.loc[indices]):
                rows.append([label, window, clock.loc[indices[0]], lag, n, r])
    pd.DataFrame(
        rows,
        columns=[
            "pair",
            "window",
            "first_timestamp",
            "lag_minutes",
            "paired_changes",
            "correlation",
        ],
    ).to_csv(out / "signal_alignment.csv", index=False)


def _distribution(clock):
    counts = clock.diff().dt.total_seconds().value_counts().sort_index()
    return {str(seconds): int(n) for seconds, n in counts.items()}


def audit_timing(raw, output_dir, timestamp_column="Timestamp", run_id=None):
    """Publish diagnostics before rejecting ambiguous timestamps in downstream use."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    clock = pd.to_datetime(raw[timestamp_column], errors="raise")
    if clock.empty or clock.isna().any():
        raise ValueError("A valid timestamp is required for each reading")
    if clock.dt.tz is not None:
        raise ValueError(
            "Configure the site operating timezone before processing aware times"
        )
    files = []
    for name, group in raw.groupby("_source_file"):
        original = clock.loc[group.sort_values("_source_row").index]
        files.append(
            {
                "file": name,
                "rows": len(group),
                "unique": original.nunique(),
                "first": str(original.min()),
                "last": str(original.max()),
                "ordered": original.is_monotonic_increasing,
                "interval_seconds": _distribution(original.sort_values()),
            }
        )
    files.sort(key=lambda f: f["first"])
    overlaps = [
        [a["file"], b["file"]]
        for i, a in enumerate(files)
        for b in files[i + 1 :]
        if b["first"] <= a["last"]
    ]
    frame = raw.loc[clock.sort_values(kind="stable").index].reset_index(drop=True)
    clock = pd.to_datetime(frame[timestamp_column])
    duplicates = []
    repeated = clock.duplicated(keep=False)
    for ts, group in frame[repeated].groupby(timestamp_column):
        signals = group.drop(columns=[timestamp_column, "_source_file", "_source_row"])
        conflicts = signals.nunique(dropna=False).gt(1)
        duplicates.append(
            {
                "timestamp": str(ts),
                "rows": len(group),
                "kind": "conflicting" if conflicts.any() else "identical",
                "differing_columns": conflicts[conflicts].index.tolist(),
            }
        )
    off_grid = int(clock.ne(clock.dt.floor("min")).sum())
    report = {
        "run_id": run_id,
        "timezone": "unknown",
        "rows": len(raw),
        "unique_timestamps": clock.nunique(),
        "off_minute_grid": off_grid,
        "duplicate_rows": int(clock.duplicated().sum()),
        "duplicate_groups": duplicates,
        "overlapping_files": overlaps,
        "files": files,
        "interval_seconds": _distribution(clock),
        "convention": "Inferred: minute ending at timestamp, midnight closes prior day",
    }
    unsafe = bool(duplicates or overlaps or off_grid)
    report["status"] = "blocked" if unsafe else "accepted"
    (out / "timestamp_quality_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    if unsafe:
        raise ValueError(
            f"Ambiguous timestamps. See {out / 'timestamp_quality_report.json'}"
        )

    source = frame["_source_file"]
    delta = clock.diff()
    events = []
    for i in delta[delta > MINUTE].index:
        events.append(
            [
                source[i - 1],
                source[i],
                clock[i - 1],
                clock[i],
                clock[i - 1] + MINUTE,
                clock[i] - MINUTE,
                delta[i] // MINUTE - 1,
            ]
        )
    pd.DataFrame(
        events,
        columns=[
            "previous_file",
            "next_file",
            "previous_timestamp",
            "next_timestamp",
            "first_missing_end",
            "last_missing_end",
            "missing_minutes",
        ],
    ).to_csv(
        out / "interval_gap_events.csv", index=False, date_format="%Y-%m-%d %H:%M:%S"
    )

    minutes = frame[["_source_file", "_source_row"]].copy()
    minutes["interval_end"] = clock
    minutes["interval_start"] = clock - MINUTE
    minutes["operating_day"] = minutes.interval_start.dt.normalize()
    minutes["window"] = delta.ne(MINUTE).cumsum()
    minutes.to_csv(out / "observed_minutes.csv", index=False)
    days = minutes.groupby("operating_day")
    calendar = days.agg(
        unique_minutes=("interval_end", "nunique"),
        first_end=("interval_end", "min"),
        last_end=("interval_end", "max"),
        files=("_source_file", lambda s: "|".join(s.unique())),
    )
    calendar = calendar.asfreq("D")
    calendar["unique_minutes"] = calendar.unique_minutes.fillna(0).astype(int)
    calendar["unrecorded_minutes"] = 1440 - calendar.unique_minutes
    calendar["status"] = "partial"
    calendar.loc[calendar.unique_minutes == 1440, "status"] = "observed"
    calendar.loc[calendar.unique_minutes == 0, "status"] = "unobserved"
    calendar.index = calendar.index.date
    calendar.to_csv(
        out / "calendar.csv",
        index_label="operating_day",
        date_format="%Y-%m-%d %H:%M:%S",
    )
    _alignment(frame, clock, out)
    return frame
