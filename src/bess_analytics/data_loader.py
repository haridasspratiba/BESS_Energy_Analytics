"""Read flat historian exports and reconcile source rows and schemas."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pyarrow.parquet as pq

EMPTY_FIELD = "Unnamed: 2812"
LINEAGE = ["_source_file", "_source_row"]


def discover_files(directory: str | Path, pattern: str = "*.parquet") -> list[Path]:
    files = sorted(Path(directory).glob(pattern))
    if not files:
        raise FileNotFoundError(f"No files matching {pattern!r} found in {directory}")
    return files


def _read(path):
    try:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
            size = stream.tell()
            if not size:
                raise ValueError("empty file")
            stream.seek(0)
            parquet = pq.ParquetFile(stream)
            metadata = parquet.metadata
            schema = parquet.schema
            # Keep the physical timestamp even when pandas metadata marks it as an index.
            frame = parquet.read().to_pandas(ignore_metadata=True)
    except Exception as exc:
        raise ValueError(f"Cannot read {path.name}: {exc}") from exc
    if frame.empty or len(frame) != metadata.num_rows:
        raise ValueError(f"{path.name}: empty export or row count mismatch")
    if not frame.columns.is_unique or set(LINEAGE).intersection(frame):
        raise ValueError(f"{path.name}: duplicate or reserved column name")
    return frame, schema, metadata, size, digest.hexdigest()


def _compare(previous, current, old, new):
    common = old.keys() & new.keys()
    before = [c for c in old if c in common]
    after = [c for c in new if c in common]
    positions = {c: i for i, c in enumerate(before)}
    return {
        "previous_file": previous,
        "file": current,
        "added": sorted(new.keys() - old.keys()),
        "removed": sorted(old.keys() - new.keys()),
        "reordered": [c for i, c in enumerate(after) if positions[c] != i],
        "type_changes": [
            {"column": c, "before": old[c], "after": new[c]}
            for c in after
            if old[c] != new[c]
        ],
    }


def ingest(
    directory,
    pattern="*.parquet",
    output_dir=None,
    timestamp_column="Timestamp",
    *,
    allow_duplicate_files=False,
):
    """Return validated rows and a run summary. Row numbers start at one per file."""
    run_id = uuid4().hex
    frames, manifest, inventory, comparisons = [], [], [], []
    seen, previous = {}, {}
    for path in discover_files(directory, pattern):
        name = str(path.relative_to(directory))
        frame, schema, meta, size, checksum = _read(path)
        if checksum in seen and not allow_duplicate_files:
            raise ValueError(f"Duplicate content: {name} and {seen[checksum]}")
        seen[checksum] = name
        if timestamp_column not in frame:
            raise ValueError(f"{name}: missing {timestamp_column}")
        times = pd.to_datetime(frame[timestamp_column], errors="raise")
        if times.isna().any():
            raise ValueError(f"{name}: missing timestamp")
        missing = frame.isna().sum()
        if EMPTY_FIELD in frame and missing[EMPTY_FIELD] != len(frame):
            raise ValueError(f"{name}: unexpected data in {EMPTY_FIELD}")
        types = {}
        for i, column in enumerate(frame):
            field = schema.column(i)
            types[column] = (field.physical_type, str(field.logical_type))
            role = "telemetry"
            if column == timestamp_column:
                role = "timestamp"
            elif column == EMPTY_FIELD:
                role = "excluded_empty"
            stats = [
                meta.row_group(g).column(i).statistics
                for g in range(meta.num_row_groups)
            ]
            nulls = [s.null_count if s is not None else None for s in stats]
            inventory.append(
                {
                    "run_id": run_id,
                    "file": name,
                    "position": i + 1,
                    "column": column,
                    "role": role,
                    "physical_type": field.physical_type,
                    "logical_type": str(field.logical_type),
                    "dtype": str(frame[column].dtype),
                    "footer_nulls": sum(nulls) if None not in nulls else None,
                    "missing": int(missing[column]),
                    "valid": len(frame) - int(missing[column]),
                }
            )
        if previous:
            comparisons.append(_compare(manifest[-1]["file"], name, previous, types))
        previous = types
        signals = frame.columns.drop([timestamp_column, EMPTY_FIELD], errors="ignore")
        manifest.append(
            {
                "run_id": run_id,
                "file": name,
                "bytes": size,
                "sha256": checksum,
                "rows": meta.num_rows,
                "column_count": meta.num_columns,
                "row_groups": meta.num_row_groups,
                "format_version": meta.format_version,
                "created_by": meta.created_by,
                "first_timestamp": str(times.min()),
                "last_timestamp": str(times.max()),
                "signals": len(signals),
                "missing_signal_cells": int(missing[signals].sum()),
            }
        )
        if EMPTY_FIELD in frame:
            frame = frame.drop(columns=[EMPTY_FIELD]).copy()
        frame[timestamp_column] = times
        frame["_source_file"] = name
        frame["_source_row"] = range(1, len(frame) + 1)
        frames.append(frame)

    raw = pd.concat(frames, ignore_index=True, sort=False)
    counts = raw["_source_file"].value_counts().to_dict()
    if (
        counts != {m["file"]: m["rows"] for m in manifest}
        or raw.duplicated(LINEAGE).any()
    ):
        raise ValueError("Source row reconciliation failed")
    report = {
        "run_id": run_id,
        "engine": "pyarrow",
        "files": manifest,
        "rows": len(raw),
        "unique_timestamps": raw[timestamp_column].nunique(),
        "first_timestamp": str(raw[timestamp_column].min()),
        "last_timestamp": str(raw[timestamp_column].max()),
        "signals": len(raw.columns) - len(LINEAGE) - 1,
        "source_signal_cells": sum(m["rows"] * m["signals"] for m in manifest),
        "missing_signal_cells": sum(m["missing_signal_cells"] for m in manifest),
    }
    if output_dir is not None:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(manifest).to_csv(out / "source_file_manifest.csv", index=False)
        pd.DataFrame(inventory).to_csv(out / "raw_data_inventory.csv", index=False)
        for key, data in [
            ("schema_comparison", {"run_id": run_id, "pairs": comparisons}),
            ("data_profile", report),
        ]:
            (out / f"{key}.json").write_text(
                json.dumps(data, indent=2), encoding="utf-8"
            )
    return raw, report


def load_parquet_files(directory, pattern="*.parquet"):
    return ingest(directory, pattern)[0]


def profile_parquet_files(directory, pattern="*.parquet", output_dir="outputs"):
    return ingest(directory, pattern, output_dir)[1]
