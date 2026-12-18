"""Build the equipment hierarchy for measurement mapping."""

import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from .signals import SIGNALS

PCS = r"([1-9]\d*[AB])PCS([1-9]\d*)"


def parse(tag):
    label, sep, asset = tag.partition(" [")
    if not sep or not asset.endswith("]") or label not in SIGNALS:
        raise ValueError(f"Unknown signal: {tag}")
    spec = SIGNALS[label]
    asset = asset[:-1]
    level = spec["level"]
    if level == "station" and asset == "BESS":
        return spec, asset, None
    if level == "pcs" and (m := re.fullmatch("Battery Inverter " + PCS, asset)):
        return spec, asset.removeprefix("Battery Inverter "), m[1]
    if level == "bcpc" and (m := re.fullmatch(r"BCPC (0[12]) - (" + PCS + ")", asset)):
        return spec, f"{m[2]}-BCPC{m[1]}", m[2]
    if level == "enclosure" and (
        m := re.fullmatch(
            r"Battery system ([1-9]\d*[AB])([1-9]\d*)BAT([1-9]\d*)", asset
        )
    ):
        return spec, asset.removeprefix("Battery system "), f"{m[1]}PCS{m[2]}"
    raise ValueError(f"Signal assigned to unexpected equipment: {tag}")


def evidence(raw, lookup, pcs, halves):
    """Compare both assignments on the same timestamps without filling missing sensors."""

    def values(asset, key):
        return raw[lookup[asset][key]].to_numpy(dtype=float)

    result = {"pcs_id": pcs}
    for metric, signal, operation, targets in [
        (
            "current_a",
            "enclosure_current",
            np.sum,
            [values(pcs, f"bus_{i}_current") for i in (1, 2)],
        ),
        (
            "soc_pct",
            "enclosure_soc",
            np.mean,
            [values(f"{pcs}-BCPC0{i}", "bcpc_soc") for i in (1, 2)],
        ),
    ]:
        groups = [
            operation([values(asset, signal) for asset in half], axis=0)
            for half in halves
        ]
        valid = np.isfinite(groups + targets).all(axis=0)
        result[metric + "_paired_minutes"] = int(valid.sum())
        for name, order in [("lower_to_1", targets), ("lower_to_2", targets[::-1])]:
            errors = [abs(a[valid] - b[valid]) for a, b in zip(groups, order)]
            result[metric + "_" + name + "_mae"] = (
                np.mean(errors) if valid.any() else np.nan
            )
    return result


def catalog(raw, inventory, site):
    expected, inferred = site["expected"], site["inferred"]
    station = site["station_id"]
    tags = inventory[inventory.role == "telemetry"]
    if tags.duplicated(["file", "column"]).any():
        raise ValueError("Duplicate source tag")
    types = tags.groupby("column").dtype.agg(lambda x: "|".join(sorted(set(x))))
    if not tags.groupby("file").size().eq(len(types)).all():
        raise ValueError("Signal inventory differs between exports")
    lookup, parents, levels, rows = defaultdict(dict), {}, {}, []
    for tag, dtype in types.items():
        spec, asset, parent = parse(tag)
        key, level = spec["signal"], spec["level"]
        if asset in levels and (levels[asset], parents[asset]) != (level, parent):
            raise ValueError(f"Inconsistent parent or level for {asset}")
        if key in lookup[asset]:
            raise ValueError(f"Duplicate signal key for {asset}: {key}")
        lookup[asset][key] = tag
        parents[asset], levels[asset] = parent, level
        rows.append(
            dict(
                original_tag=tag,
                **spec,
                asset_id=asset,
                source_dtype=dtype,
                sample_seconds=site["sample_seconds"],
            )
        )
    for asset, keys in lookup.items():
        required = {
            s["signal"] for s in SIGNALS.values() if s["level"] == levels[asset]
        }
        if set(keys) != required:
            raise ValueError(f"Incomplete signals for {asset}: {required - set(keys)}")
    pcs_ids = {k for k, v in levels.items() if v == "pcs"}
    blocks = expected["blocks"]
    required_pcs = {
        f"{block}PCS{i}"
        for block in blocks
        for i in range(1, expected["pcs_per_block"] + 1)
    }
    if pcs_ids != required_pcs or levels.get(station) != "station":
        raise ValueError("Station or PCS identifiers disagree with site configuration")
    for block in blocks:
        levels[block], parents[block] = "block", station
    for asset, parent in parents.items():
        if asset != station and parent not in levels:
            raise ValueError(f"Orphan asset {asset}")
    for key in ("bus", "controller"):
        if {inferred[h][key] for h in ("lower", "higher")} != {1, 2}:
            raise ValueError(f"Invalid {key} assignment")

    mappings, scores, counts = [], [], Counter()
    for pcs in sorted(pcs_ids):
        prefix = pcs.replace("PCS", "")
        bats = sorted(
            a for a in levels if levels[a] == "enclosure" and parents[a] == pcs
        )
        n = len(bats)
        if n not in (4, 6) or bats != [f"{prefix}BAT{i}" for i in range(1, n + 1)]:
            raise ValueError(f"Unexpected enclosure identifiers for {pcs}")
        counts[n] += 1
        halves = (bats[: n // 2], bats[n // 2 :])
        for name, half in zip(("lower", "higher"), halves):
            bus = inferred[name]["bus"]
            controller = f"{pcs}-BCPC{inferred[name]['controller']:02}"
            dc = f"{pcs}-BESS{bus}"
            if controller not in levels:
                raise ValueError(f"Missing controller {controller}")
            levels[dc], parents[dc], parents[controller] = "dc_input", pcs, dc
            observed = raw[lookup[controller]["closed_strings"]].max()
            for bat in half:
                parents[bat] = controller
                mappings.append(
                    {
                        "station_id": station,
                        "block_id": parents[pcs],
                        "pcs_id": pcs,
                        "dc_input_id": dc,
                        "bcpc_id": controller,
                        "enclosure_id": bat,
                        "group": name,
                        "status": "inferred",
                        "legacy_input": 1 if name == "lower" else 2,
                        "candidate_input": bus,
                        "max_observed_closed_strings_bcpc": observed,
                        "inferred_strings_bcpc": len(half)
                        * inferred["strings_per_enclosure"],
                        "review_voltage": pcs in site["review"]["voltage_assignment"],
                        "review_polarity": bat in site["review"]["polarity"],
                    }
                )
        scores.append(evidence(raw, lookup, pcs, halves))
    actual = {
        "pcs": len(pcs_ids),
        "bcpc": list(levels.values()).count("bcpc"),
        "enclosures": len(mappings),
        "four_enclosure_pcs": counts[4],
        "six_enclosure_pcs": counts[6],
        "signals": len(rows),
        "signal_types": len({r["signal"] for r in rows}),
    }
    for key, value in actual.items():
        if value != expected[key]:
            raise ValueError(f"Unexpected {key}: {value} vs {expected[key]}")

    def ancestry(asset):
        path = []
        while asset is not None:
            if asset in path or asset not in parents:
                raise ValueError(f"Invalid parent chain at {asset}")
            path.append(asset)
            asset = parents[asset]
        if path[-1] != station:
            raise ValueError("Disconnected asset")
        return " / ".join(reversed(path))

    master = pd.DataFrame(
        [
            {
                "asset_id": a,
                "level": level,
                "parent_id": parents[a],
                "asset_path": ancestry(a),
                "signal_count": len(lookup.get(a, {})),
                "parent_basis": "inferred"
                if level in ("bcpc", "enclosure")
                else "root"
                if level == "station"
                else "tag naming",
            }
            for a, level in sorted(levels.items())
        ]
    )
    dictionary = pd.DataFrame(rows).merge(
        master[["asset_id", "parent_id", "parent_basis", "asset_path"]],
        on="asset_id",
        validate="many_to_one",
    )
    return {
        "asset_master": master,
        "signal_dictionary": dictionary,
        "equipment_mapping": pd.DataFrame(mappings),
        "mapping_evidence": pd.DataFrame(scores),
    }


def export_catalog(raw, output, config):
    out = Path(output)
    site = yaml.safe_load(Path(config).read_text(encoding="utf-8"))
    inventory = pd.read_csv(out / "raw_data_inventory.csv")
    tables = catalog(raw, inventory, site)
    for name, table in tables.items():
        table.to_csv(out / f"{name}.csv", index=False)
    controllers = tables["equipment_mapping"].drop_duplicates("bcpc_id")
    review = controllers.loc[
        controllers.max_observed_closed_strings_bcpc.ne(
            controllers.inferred_strings_bcpc
        ),
        [
            "pcs_id",
            "bcpc_id",
            "max_observed_closed_strings_bcpc",
            "inferred_strings_bcpc",
        ],
    ]
    review.to_csv(out / "string_count_review.csv", index=False)
    # Tables are also used by the statistical profile.
    summary = tables["signal_dictionary"].groupby(
        ["level", "signal", "unit", "kpi_dependencies"]
    )
    summary.size().rename("tags").reset_index().to_csv(
        out / "signal_types.csv", index=False
    )
    return tables
