"""Transform the station's wide Parquet exports into enclosure-level power."""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

CURRENT_RE = re.compile(
    r"^DC Meter Current \(A\) \[Battery system (?P<prefix>\d+[AB]\d+)BAT(?P<battery>\d+)\]$"
)


def _inverter_id(prefix: str) -> str:
    """Convert a battery-system prefix such as 9A3 to inverter ID 9APCS3."""
    match = re.fullmatch(r"(?P<block>\d+)(?P<side>[AB])(?P<unit>\d+)", prefix)
    if not match:
        raise ValueError(f"Unrecognized battery-system prefix: {prefix}")
    return f"{match.group('block')}{match.group('side')}PCS{match.group('unit')}"


def validated_signs(ids, current_multipliers):
    signs = {} if current_multipliers is None else current_multipliers
    if (
        not isinstance(signs, dict)
        or set(signs) - ids
        or any(type(v) is not int or v not in (-1, 1) for v in signs.values())
    ):
        raise ValueError("Invalid current multiplier or unknown enclosure")
    return signs


def prepare_bess_wide_measurements(
    raw: pd.DataFrame,
    timestamp_column: str = "Timestamp",
    source_column: str = "_source_file",
    *,
    mapping=None,
    current_multipliers=None,
) -> pd.DataFrame:
    """Create one row per timestamp and battery system.

    Enclosure DC power is calculated as current (A) multiplied by the voltage
    of the associated inverter DC input (V), divided by 1,000 to obtain kW.
    Battery system suffixes are split evenly across BESS1 and BESS2 for each
    inverter. Without a site table, use the inferred lower group on BESS2
    and higher group on BESS1. Corrections are only applied from explicit settings.
    """
    if timestamp_column not in raw:
        raise KeyError(f"Timestamp column {timestamp_column!r} not found")
    if source_column not in raw:
        raise KeyError(f"Source-file column {source_column!r} not found")

    current_columns: dict[str, list[tuple[int, str]]] = {}
    for column in raw.columns:
        match = CURRENT_RE.match(str(column))
        if match:
            current_columns.setdefault(match.group("prefix"), []).append(
                (int(match.group("battery")), str(column))
            )
    if not current_columns:
        raise ValueError("No 'DC Meter Current (A) [Battery system ...]' columns found")

    timestamps = pd.to_datetime(raw[timestamp_column], errors="coerce")
    if timestamps.isna().all():
        raise ValueError("Timestamp column contains no valid timestamps")

    ids = {
        f"{prefix}BAT{index}"
        for prefix, items in current_columns.items()
        for index, _ in items
    }
    signs = validated_signs(ids, current_multipliers)
    if mapping is not None:
        mapping = mapping.set_index("enclosure_id", verify_integrity=True)
        if set(mapping.index) != ids:
            raise ValueError("Mapping must cover exactly the source enclosures")
    pieces: list[pd.DataFrame] = []
    for prefix, items in sorted(current_columns.items()):
        items = sorted(items)
        battery_indices = [index for index, _ in items]
        count = len(items)
        if count not in (4, 6) or battery_indices != list(range(1, count + 1)):
            raise ValueError(
                f"{prefix} has {battery_indices}; expected sequential BAT1..BAT4 or BAT1..BAT6"
            )
        inverter = _inverter_id(prefix)
        per_input = count // 2
        for battery_index, current_column in items:
            enclosure = f"{prefix}BAT{battery_index}"
            dc_input = 2 if battery_index <= per_input else 1
            if mapping is not None:
                row = mapping.loc[enclosure]
                if row.pcs_id != inverter or row.candidate_input not in (1, 2):
                    raise ValueError(f"Invalid input assignment for {enclosure}")
                dc_input = int(row.candidate_input)
            multiplier = signs.get(enclosure, 1)
            voltage_column = (
                f"DC voltage of the BESS{dc_input} (Vdc) [Battery Inverter {inverter}]"
            )
            if voltage_column not in raw:
                raise KeyError(f"Missing voltage column: {voltage_column}")
            current = pd.to_numeric(raw[current_column], errors="coerce")
            voltage = pd.to_numeric(raw[voltage_column], errors="coerce")
            normalized = current.astype(float) * multiplier
            eligible = np.isfinite(normalized) & np.isfinite(voltage) & (voltage > 0)
            power = (normalized * voltage / 1000.0).where(eligible)
            pieces.append(
                pd.DataFrame(
                    {
                        "timestamp": timestamps,
                        "source_file": raw[source_column].astype(str),
                        "enclosure_id": f"{prefix}BAT{battery_index}",
                        "inverter_id": inverter,
                        "dc_input": dc_input,
                        "raw_current_a": current,
                        "current_multiplier": multiplier,
                        "current_a": normalized,
                        "eligible": eligible,
                        "voltage_v": voltage,
                        "power_kw": power,
                    }
                )
            )

    result = pd.concat(pieces, ignore_index=True)
    result = result.dropna(subset=["timestamp"]).sort_values(
        ["source_file", "enclosure_id", "timestamp"], kind="stable"
    )
    return result.reset_index(drop=True)


def build_topology(measurements: pd.DataFrame) -> pd.DataFrame:
    """Return one row per inverter and its number of enclosures per DC input."""
    distinct = measurements[
        ["inverter_id", "enclosure_id", "dc_input"]
    ].drop_duplicates()
    topology = distinct.groupby("inverter_id", as_index=False).agg(
        enclosure_count=("enclosure_id", "nunique")
    )
    per_input = (
        distinct.groupby(["inverter_id", "dc_input"]).size().unstack(fill_value=0)
    )
    if not (per_input.get(1, 0) == per_input.get(2, 0)).all():
        raise ValueError("Inverter topology is not evenly split across BESS1 and BESS2")
    topology["enclosures_per_dc_input"] = topology["inverter_id"].map(per_input[1])
    return topology.sort_values("inverter_id").reset_index(drop=True)
