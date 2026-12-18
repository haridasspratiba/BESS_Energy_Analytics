"""Build source-preserving Bronze and typed, measured-only Silver tables."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from .data_loader import LINEAGE, ingest
from .equipment import export_catalog
from .preprocessing import validated_signs
from .timing import audit_timing

FLAGS = {
    "ok": ("retain", "Passed the applied checks"),
    "missing": ("unknown", "No source reading"),
    "conflict": ("quarantine", "Competing source values at the same timestamp"),
    "nonfinite": ("quarantine", "Infinite reading"),
    "percent": ("quarantine", "SOC or capability outside 0 to 100"),
    "voltage": ("quarantine", "DC voltage at or below zero"),
    "strings": ("quarantine", "Count negative, fractional or above inferred maximum"),
    "limit": ("quarantine", "Current limit outside configured current range"),
    "availability": ("quarantine", "Negative availability"),
    "cell_range": ("quarantine", "Nonzero cell voltage outside configured cell range"),
    "cell_zero": ("quarantine", "Zero paired with positive cell voltage"),
    "cell_order": (
        "quarantine",
        "Minimum exceeds maximum and both pass individual checks",
    ),
    "stopped_dc": (
        "quarantine",
        "High DC reading with low voltage, near-zero AC and zero capability",
    ),
    "zero_review": ("retain", "Unresolved zero cell voltage, exclude from spread"),
    "scale_review": (
        "retain",
        "Availability units unverified or local command magnitude above 100%",
    ),
    "label_review": (
        "retain",
        "Voltage label under investigation, retain original assignment",
    ),
    "polarity": ("correct", "Configured current sign reversal"),
}
HOLD = {key for key, (action, _) in FLAGS.items() if action == "quarantine"}
KEYS = ["Timestamp", *LINEAGE]


def deduplicate(raw):
    """Select a deterministic row for agreed fields and withhold disputed fields."""
    ordered = raw.sort_values(KEYS, kind="stable").reset_index(drop=True)
    repeated = ordered.Timestamp.duplicated(keep=False)
    keep = ~ordered.Timestamp.duplicated()
    lineage = ordered[KEYS].copy()
    lineage["selected"] = keep
    lineage["disposition"] = np.where(repeated, "identical", "unique")
    disputed = []
    masks = {}
    if repeated.any():
        cols = ordered.columns.difference(KEYS)
        for ts, frame in ordered[repeated].groupby("Timestamp"):
            distinct = frame[cols].nunique(dropna=False)
            bad = distinct[distinct > 1].index
            if len(bad):
                lineage.loc[frame.index, "disposition"] = "conflicting"
                for col in bad:
                    masks.setdefault(col, set()).add(ts)
                    for name, row, value in frame[[*LINEAGE, col]].itertuples(
                        index=False, name=None
                    ):
                        disputed.append((ts, name, row, col, value))
                    ordered.loc[frame.index[0], col] = np.nan
    conflict = pd.DataFrame(disputed, columns=[*KEYS, "original_tag", "original_value"])
    return ordered.loc[keep].reset_index(drop=True), lineage, masks, conflict


def check_mapping(tables):
    """Require one parent per child and exactly two matched controllers per PCS."""
    m = tables["equipment_mapping"]
    tags = tables["signal_dictionary"]
    if (
        tags.duplicated(["asset_id", "signal"]).any()
        or tags.original_tag.duplicated().any()
    ):
        raise ValueError("Duplicate signal dictionary key")
    if m.enclosure_id.duplicated().any() or not m.candidate_input.isin([1, 2]).all():
        raise ValueError("Duplicate enclosure or invalid input")
    for level in ("pcs", "bcpc", "enclosure"):
        if set(m[level + "_id"]) != set(tags.loc[tags.level == level, "asset_id"]):
            raise ValueError(f"Unmatched {level} identifiers")
    for child, parent in [
        ("enclosure_id", "bcpc_id"),
        ("bcpc_id", "dc_input_id"),
        ("dc_input_id", "pcs_id"),
        ("pcs_id", "block_id"),
    ]:
        lookup = (
            tables["asset_master"]
            .set_index("asset_id", verify_integrity=True)
            .parent_id
        )
        if not m[child].map(lookup).eq(m[parent]).all():
            raise ValueError(f"Orphan or wrong parent for {child}")
    if not m.dc_input_id.eq(m.pcs_id + "-BESS" + m.candidate_input.astype(str)).all():
        raise ValueError("DC input label mismatch")
    if not m.groupby("pcs_id").bcpc_id.nunique().eq(2).all() or not (
        m.groupby("dc_input_id").bcpc_id.nunique().eq(1).all()
    ):
        raise ValueError("Controller assignment mismatch")


def clean_asset(
    values, conflicts, *, nominal=None, sign=1, label_review=False, thresholds=None
):
    """Classify each source field independently before downstream calculations."""
    limits = thresholds or {}
    low, high = limits.get("cell_v", [1.5, 4.5])
    maximum = limits.get("max_module_a", 2500)
    if not (0 < low < high and maximum > 0):
        raise ValueError("Invalid cell or module limits")
    flags = {}
    clean = {}
    for key, v in values.items():
        f = np.full(len(v), "ok", dtype=object)
        if key.endswith("_soc") or key == "pcs_capability":
            f[(v < 0) | (v > 100)] = "percent"
        elif key == "closed_strings":
            f[(v < 0) | (np.floor(v) != v) | (v > nominal)] = "strings"
        elif key.endswith("_voltage"):
            if label_review:
                f[:] = "label_review"
            f[v <= 0] = "voltage"
        elif key.startswith("cell_voltage_"):
            f[v == 0] = "zero_review"
            f[(v != 0) & ((v < low) | (v > high))] = "cell_range"
        elif key.endswith("_limit"):
            f[(v < 0) | (v > maximum)] = "limit"
        elif key.startswith("available_"):
            f[:] = "scale_review"
            f[v < 0] = "availability"
        elif key == "pcs_ac_setpoint":
            f[abs(v) > 100] = "scale_review"
        elif key == "enclosure_current" and sign == -1:
            f[:] = "polarity"
        f[np.isnan(v)] = "missing"
        f[np.isinf(v)] = "nonfinite"
        if key in conflicts:
            f[conflicts[key]] = "conflict"
        flags[key] = f
    if "cell_voltage_min" in values:
        a, b = "cell_voltage_min", "cell_voltage_max"
        lo, hi = values[a], values[b]
        flags[a][(lo == 0) & (hi > 0)] = "cell_zero"
        flags[b][(hi == 0) & (lo > 0)] = "cell_zero"
        inverted = (lo > hi) & (flags[a] == "ok") & (flags[b] == "ok")
        flags[a][inverted] = flags[b][inverted] = "cell_order"
    if "pcs_ac_power" in values:
        stopped = (abs(values["pcs_ac_power"]) <= 5) & (values["pcs_capability"] == 0)
        for j in (1, 2):
            v = values[f"dc_input_{j}_voltage"]
            for key in (f"bus_{j}_current", f"dc_input_{j}_power"):
                flags[key][
                    stopped
                    & (v >= 0)
                    & (v < 100)
                    & (abs(values[key]) > 100)
                    & (flags[key] == "ok")
                ] = "stopped_dc"
    for key, f in flags.items():
        v = values[key].copy()
        v[np.isin(f, list(HOLD) + ["missing"])] = np.nan
        clean[key] = v * sign if key == "enclosure_current" else v
    return clean, flags


def silver_schema(level, keys):
    fields = [
        pa.field("timestamp", pa.timestamp("us"), nullable=False),
        pa.field("operating_day", pa.date32(), nullable=False),
        pa.field("source_file", pa.string(), nullable=False),
        pa.field("source_row", pa.int64(), nullable=False),
        pa.field("asset_id", pa.string(), nullable=False),
        pa.field("parent_id", pa.string()),
    ]
    if level == "enclosure":
        fields += [
            pa.field(k, pa.string(), False)
            for k in ("pcs_id", "dc_input_id", "bcpc_id")
        ]
        fields += [
            pa.field("current_multiplier", pa.int8(), False),
            pa.field("energy_eligible", pa.bool_(), False),
            pa.field("energy_reason", pa.string(), False),
            pa.field("spread_eligible", pa.bool_(), False),
        ]
    for key in keys:
        fields += [
            pa.field("raw_" + key, pa.float64()),
            pa.field(key, pa.int32() if key == "closed_strings" else pa.float64()),
            pa.field(key + "_flag", pa.string(), False),
        ]
    return pa.schema(fields)


def write_silver(raw, tables, site, masks, out):
    check_mapping(tables)
    mapping = tables["equipment_mapping"].set_index(
        "enclosure_id", verify_integrity=True
    )
    signs = validated_signs(set(mapping.index), site["current_multipliers"])
    nominal = mapping.groupby("bcpc_id").inferred_strings_bcpc.first()
    clock = raw.Timestamp
    if clock.duplicated().any() or not clock.is_monotonic_increasing:
        raise ValueError("Silver requires ordered unique times")
    n = len(raw)
    base = {
        "timestamp": clock,
        "operating_day": (clock - pd.Timedelta(minutes=1)).dt.normalize(),
        "source_file": raw._source_file,
        "source_row": raw._source_row,
    }
    volts, counts, audit, rejected = {}, Counter(), {}, []
    tags = tables["signal_dictionary"]
    for level in ("station", "pcs", "bcpc", "enclosure"):
        fields = tags[tags.level == level]
        keys = sorted(fields.signal.unique())
        schema = silver_schema(level, keys)
        path = out / f"{level}.parquet"
        with pq.ParquetWriter(path, schema, compression="zstd") as writer:
            for asset, rows in fields.groupby("asset_id"):
                refs = dict(zip(rows.signal, rows.original_tag))
                if set(refs) != set(keys) or rows.parent_id.nunique(dropna=False) != 1:
                    raise ValueError(f"Ambiguous or incomplete asset {asset}")
                data = dict(
                    base,
                    asset_id=np.repeat(asset, n),
                    parent_id=[rows.parent_id.iloc[0]] * n,
                )
                values = {k: raw[tag].to_numpy(dtype=float) for k, tag in refs.items()}
                conflicts = {
                    k: clock.isin(masks[tag]).to_numpy()
                    for k, tag in refs.items()
                    if tag in masks
                }
                sign = signs.get(asset, 1)
                clean, flags = clean_asset(
                    values,
                    conflicts,
                    nominal=nominal.get(asset),
                    sign=sign,
                    thresholds=site.get("quality"),
                    label_review=asset in site["review"]["voltage_assignment"],
                )
                if level == "pcs":
                    for j in (1, 2):
                        key = f"dc_input_{j}_voltage"
                        volts[asset, j] = clean[key]
                if level == "enclosure":
                    link = mapping.loc[asset]
                    for k in ("pcs_id", "dc_input_id", "bcpc_id"):
                        data[k] = np.repeat(link[k], n)
                    data["current_multiplier"] = np.full(n, sign, dtype=np.int8)
                    v = volts[link.pcs_id, link.candidate_input]
                    i = clean["enclosure_current"]
                    valid_i, valid_v = np.isfinite(i), np.isfinite(v) & (v > 0)
                    data["energy_eligible"] = valid_i & valid_v
                    data["energy_reason"] = np.select(
                        [~valid_i & ~valid_v, ~valid_i, ~valid_v],
                        ["current_and_voltage", "current", "voltage"],
                        default="eligible",
                    )
                    data["spread_eligible"] = (flags["cell_voltage_min"] == "ok") & (
                        flags["cell_voltage_max"] == "ok"
                    )
                    counts["eligible_minutes"] += int(data["energy_eligible"].sum())
                    counts["spread_minutes"] += int(data["spread_eligible"].sum())
                for key in keys:
                    v, f = values[key], flags[key]
                    data["raw_" + key], data[key], data[key + "_flag"] = (
                        v,
                        clean[key],
                        f,
                    )
                    counts.update(f)
                    bad = ~np.isfinite(clean[key]) & (f != "missing")
                    if bad.any():
                        q = raw.loc[bad, KEYS].copy()
                        q["asset_id"], q["signal"] = asset, key
                        q["original_tag"], q["original_value"], q["reason"] = (
                            refs[key],
                            v[bad],
                            f[bad],
                        )
                        rejected.append(q)
                # Convert NaNs to Arrow nulls before casting nullable string counts to integers.
                arrays = [
                    pa.array(
                        data[field.name], type=field.type, from_pandas=True, safe=True
                    )
                    for field in schema
                ]
                batch = pa.Table.from_arrays(arrays, schema=schema)
                batch.validate(full=True)
                if any(
                    col.null_count
                    for field, col in zip(schema, batch.columns)
                    if not field.nullable
                ):
                    raise ValueError(f"Missing required key or flag on {asset}")
                writer.write_table(batch)
        saved = pq.ParquetFile(path)
        expected = fields.asset_id.nunique() * n
        if saved.metadata.num_rows != expected or saved.schema_arrow != schema:
            raise ValueError(f"Schema or row reconciliation failed for {level}")
        audit[level] = {
            "rows": int(expected),
            "assets": int(fields.asset_id.nunique()),
            "signals_per_asset": len(keys),
        }
    columns = [*KEYS, "asset_id", "signal", "original_tag", "original_value", "reason"]
    quarantine = (
        pd.concat(rejected, ignore_index=True)
        if rejected
        else pd.DataFrame(columns=columns)
    )
    return audit, counts, quarantine


def build_layers(source, output, site_path):
    """Stage private source copies, reconcile counts, then publish a complete snapshot."""
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    site_path = Path(site_path)
    site_bytes = site_path.read_bytes()
    site = yaml.safe_load(site_bytes)
    if site["sample_seconds"] != 60:
        raise ValueError("This transformation requires one-minute measurements")
    with TemporaryDirectory(dir=out) as temp:
        stage = Path(temp)
        bronze, silver = stage / "bronze", stage / "silver"
        bronze.mkdir()
        silver.mkdir()
        for path in sorted(Path(source).glob("*.parquet")):
            shutil.copyfile(path, bronze / path.name)
        raw, profile = ingest(bronze, output_dir=stage, allow_duplicate_files=True)
        for entry in profile["files"]:
            path = Path(source) / entry["file"]
            if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
                raise ValueError(f"Source changed during ingestion: {path}")
        if any(dtype.kind not in "iuf" for dtype in raw.drop(columns=KEYS).dtypes):
            raise TypeError("Expected numeric telemetry columns")
        raw, lineage, masks, conflict = deduplicate(raw)
        lineage.to_parquet(bronze / "row_lineage.parquet", index=False)
        conflict.to_parquet(stage / "conflicting_readings.parquet", index=False)
        raw = audit_timing(raw, stage / "timing", run_id=profile["run_id"])
        tables = export_catalog(raw, stage, site_path)
        if site_path.read_bytes() != site_bytes:
            raise ValueError("Site configuration changed during run")
        audits, counts, quarantine = write_silver(raw, tables, site, masks, silver)
        counts = dict(counts)
        eligible = counts.pop("eligible_minutes")
        spread = counts.pop("spread_minutes")
        cells = len(raw) * len(tables["signal_dictionary"])
        held = sum(counts.get(k, 0) for k in HOLD)
        if sum(counts.values()) != cells or len(quarantine) != held:
            raise ValueError("Signal flag counts do not reconcile")
        quarantine.to_parquet(stage / "quarantine.parquet", index=False)
        pd.DataFrame(
            [(k, *v, counts.get(k, 0)) for k, v in FLAGS.items()],
            columns=["flag", "action", "description", "cells"],
        ).to_csv(stage / "quality_flag_dictionary.csv", index=False)
        battery_minutes = audits["enclosure"]["rows"]
        report = {
            "run_id": profile["run_id"],
            "site_sha256": hashlib.sha256(site_bytes).hexdigest(),
            "source_rows": profile["rows"],
            "unique_minutes": len(raw),
            "duplicate_rows": profile["rows"] - len(raw),
            "conflict_candidates": len(conflict),
            "raw_cells": profile["source_signal_cells"],
            "raw_missing": profile["missing_signal_cells"],
            "raw_completeness_pct": 100
            * (1 - profile["missing_signal_cells"] / profile["source_signal_cells"]),
            "tables": audits,
            "silver_cells": cells,
            "missing": counts.get("missing", 0),
            "quarantined": held,
            "retained": cells - held - counts.get("missing", 0),
            "physical_screen_pass_pct": 100
            * (1 - held / (cells - counts.get("missing", 0)))
            if cells > counts.get("missing", 0)
            else None,
            "energy_eligible_minutes": eligible,
            "energy_coverage_pct": 100 * eligible / battery_minutes,
            "spread_eligible_minutes": spread,
            "spread_coverage_pct": 100 * spread / battery_minutes,
            "imputed": 0,
        }
        (stage / "transformation_audit.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8"
        )
        snapshot = out / profile["run_id"]
        stage.rename(snapshot)
        pointer = out / (profile["run_id"] + ".tmp")
        pointer.write_text(profile["run_id"] + "\n", encoding="utf-8")
        pointer.replace(out / "LATEST")
    return snapshot
