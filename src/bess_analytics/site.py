"""Translate configurable historian columns into measured DC energy."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

UNITS = {
    "current": {"A": 1.0, "mA": 0.001, "kA": 1000.0},
    "voltage": {"V": 1.0, "Vdc": 1.0, "mV": 0.001, "kV": 1000.0},
}


def demo(directory: Path) -> Path:
    """Write a deterministic synthetic export without replacing existing files."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "demo.parquet"
    frame = pd.DataFrame(
        {
            "time_end": pd.date_range("2025-01-01 23:50", periods=6, freq="5min"),
            "revision": 1,
            "North.current": [-12000.0, -6000.0, 0.0, 3000.0, None, 6000.0],
            "South.current": [9000.0, 6000.0, 0.0, -6000.0, -3000.0, -9000.0],
            "Converter1.bus1.voltage": [1.0, 1.0, 1.0, 1.0, 0.0, 1.0],
        }
    )
    with path.open("xb") as stream:
        frame.to_parquet(stream, index=False)
    return path


def layout(site: dict[str, Any]) -> pd.DataFrame:
    """Resolve physical identifiers, units and source tags for every enclosure."""
    seconds = site["sample_seconds"]
    if type(seconds) is not int or seconds <= 0 or 86400 % seconds:
        raise ValueError("sample_seconds must be a positive integer divisor of one day")
    limits = site["quality"]
    if not (
        0 <= limits["min_voltage_v"] < limits["max_voltage_v"]
        and limits["max_abs_current_a"] > 0
    ):
        raise ValueError("Invalid voltage or current thresholds")
    if not site["assets"] or not site["station_id"]:
        raise ValueError("Missing station or assets")
    rows = []
    for asset, fields in sorted(site["assets"].items()):
        strings = fields.get("strings", site.get("strings_per_enclosure"))
        if (
            not isinstance(asset, str)
            or not asset
            or type(fields["sign"]) is not int
            or fields["sign"] not in (-1, 1)
            or type(strings) is not int
            or strings <= 0
        ):
            raise ValueError(
                f"Invalid sign, enclosure name or string assumption for {asset}"
            )
        row = {
            "asset": asset,
            "block": fields["block"],
            "pcs": fields["pcs"],
            "input": fields["input"],
            "sign": fields["sign"],
            "strings": strings,
        }
        for kind, units in UNITS.items():
            signal = site["signals"][kind]
            if signal["unit"] not in units:
                raise ValueError(f"Unsupported {kind} unit")
            row[kind] = fields.get(kind) or signal["template"].format(**row)
            row[kind + "_factor"] = units[signal["unit"]]
        rows.append(row)
    m = pd.DataFrame(rows)
    if (
        m.current.duplicated().any()
        or set(m.current) & set(m.voltage)
        or m.groupby("pcs").block.nunique().gt(1).any()
        or m.groupby(["pcs", "input"]).voltage.nunique().gt(1).any()
        or m[["block", "pcs", "input"]].isna().any().any()
    ):
        raise ValueError("Conflicting source tags or topology")
    return m


def latest_rows(files: list[Path], site: dict, mapping: pd.DataFrame) -> pd.DataFrame:
    """Highest integer revision wins for a complete wide timestamp. Reject tied conflicts."""
    clock, rev = site["timestamp"], site.get("revision")
    tags = sorted(set(mapping.current) | set(mapping.voltage))
    cols = [clock] + ([rev] if rev else []) + tags
    if len(set(cols)) != len(cols) or set(cols) & {"_file", "_row", "_revision"}:
        raise ValueError("Reserved or repeated column")
    pieces = []
    for file in files:
        f = pq.read_table(file, columns=cols).to_pandas(ignore_metadata=True)
        if f.empty or any(f[k].dtype.kind not in "iuf" for k in tags):
            raise ValueError(f"Empty or nonnumeric telemetry in {file.name}")
        f[clock] = pd.to_datetime(f[clock], errors="raise")
        if f[clock].isna().any() or f[clock].dt.tz is not None:
            raise ValueError(
                "Provide non-null site-local interval ends without timezone offsets"
            )
        f["_revision"] = f[rev] if rev else 0
        if (
            f._revision.dtype.kind not in "iu"
            or f._revision.isna().any()
            or (f._revision < 0).any()
        ):
            raise ValueError("Revisions must be nonnegative integers")
        f["_file"], f["_row"] = file.name, np.arange(1, len(f) + 1)
        pieces.append(f)
    data = pd.concat(pieces, ignore_index=True)
    current = data[data._revision.eq(data.groupby(clock)._revision.transform("max"))]
    repeated = current[current.duplicated(clock, keep=False)]
    if (
        not repeated.empty
        and repeated.drop_duplicates([clock] + tags).duplicated(clock).any()
    ):
        raise ValueError("Conflicting records at the latest revision")
    return current.drop_duplicates(clock).set_index(clock).sort_index()


def calculate(files: list[Path], site: dict, scope: dict, out: Path) -> dict:
    """Recompute all selected intervals and dependent daily and period summaries."""
    mapping = layout(site)
    data = latest_rows(files, site, mapping)
    seconds = site["sample_seconds"]
    step = pd.Timedelta(seconds=seconds)
    if not data.index.equals(data.index.floor(step)):
        raise ValueError("Timestamp off configured grid")
    days = (data.index - step).normalize()
    keep = np.ones(len(data), dtype=bool)
    for field, op in [("start", np.greater_equal), ("end", np.less_equal)]:
        if scope[field]:
            keep &= op(days, pd.Timestamp(scope[field]))
    data, days = data.loc[keep], days[keep]
    if data.empty:
        raise ValueError("No readings in requested date range")
    selected = scope["assets"]
    if selected:
        if set(selected) - set(mapping.asset):
            raise ValueError("Unknown enclosure in scope")
        mapping = mapping[mapping.asset.isin(selected)]
    mapping.to_csv(out / "mapping.csv", index=False)
    q = site["quality"]
    daily = []
    # Bound memory to one enclosure's derived columns at a time.
    silver = out / "intervals"
    silver.mkdir()
    for i, row in enumerate(mapping.itertuples(index=False)):
        a = data[row.current] * row.current_factor * row.sign
        v = data[row.voltage] * row.voltage_factor
        missing = a.isna() | v.isna()
        valid = (
            np.isfinite(a)
            & np.isfinite(v)
            & a.abs().le(q["max_abs_current_a"])
            & v.gt(q["min_voltage_v"])
            & v.le(q["max_voltage_v"])
        )
        power = (a * v / 1000).where(valid)
        frame = pd.DataFrame(
            {
                "station": site["station_id"],
                "asset": row.asset,
                "day": days,
                "revision": data._revision,
                "source_file": data._file,
                "source_row": data._row,
                "current_a": a,
                "voltage_v": v,
                "power_kw": power,
                "valid": valid,
                "missing": missing,
                "invalid": ~valid & ~missing,
                "charge_kwh": -power.clip(upper=0) * seconds / 3600,
                "discharge_kwh": power.clip(lower=0) * seconds / 3600,
            }
        )
        frame.rename_axis("timestamp").reset_index().to_parquet(
            silver / f"part-{i:05}.parquet", index=False
        )
        g = frame.groupby("day")
        r = g[["charge_kwh", "discharge_kwh"]].sum(min_count=1)
        r[["valid", "missing", "invalid"]] = g[["valid", "missing", "invalid"]].sum()
        r["observed"] = g.size()
        daily.append(
            r.reset_index().assign(
                station=site["station_id"],
                asset=row.asset,
                block=row.block,
                pcs=row.pcs,
                dc_input=row.input,
            )
        )
    daily = pd.concat(daily, ignore_index=True)
    keys = ["station", "block", "pcs", "dc_input", "asset"]
    totals = daily.groupby(keys, as_index=False)[
        ["charge_kwh", "discharge_kwh", "observed", "valid", "missing", "invalid"]
    ].sum(min_count=1)
    for name, table in [("daily", daily), ("period", totals)]:
        table["coverage_pct"] = table.valid / table.observed * 100
        table["status"] = np.select(
            [table.valid.eq(0), table.valid.eq(table.observed)],
            ["unknown", "complete"],
            "partial",
        )
        if not (table.valid + table.missing + table.invalid).eq(table.observed).all():
            raise ValueError("Interval reconciliation failed")
        table.to_csv(out / (name + ".csv"), index=False)
    return {
        "assets": len(mapping),
        "dates": days.nunique(),
        "intervals": len(data) * len(mapping),
        "usable": int(daily.valid.sum()),
        "invalid": int(daily.invalid.sum()),
        "missing": int(daily.missing.sum()),
    }
