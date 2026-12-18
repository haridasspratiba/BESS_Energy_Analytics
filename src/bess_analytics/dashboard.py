"""Build the private, self-contained station dashboard from a consistent local run."""

import base64
import gzip
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

UI = Path(__file__).with_name("dashboard_ui")
FIELDS = {
    "enclosure": "power_kw enclosure_soc enclosure_current voltage_v cell_spread_v current_share raw_enclosure_current",
    "pcs": "pcs_ac_power pcs_ac_setpoint pcs_soc pcs_capability module_1_charge_limit module_2_charge_limit module_1_discharge_limit module_2_discharge_limit",
    "bcpc": "closed_strings bcpc_soc",
    "station": "external_setpoint station_active_power station_soc",
}


def pack(raw):
    return base64.b64encode(gzip.compress(raw, compresslevel=2, mtime=0)).decode(
        "ascii"
    )


def pack_series(frame, fields):
    return pack(frame[fields].to_numpy(dtype="<f4", na_value=np.nan).T.tobytes())


def payload(root):
    root = Path(root)
    snap = (root / "layers/LATEST").read_text().strip()
    audit = json.loads((root / "features/feature_audit.json").read_text())
    runs = [
        json.loads(x) for x in (root / "gold/execution.jsonl").read_text().splitlines()
    ]
    if audit["snapshot"] != snap or runs[-1]["status"] != "passed":
        raise ValueError("Rebuild the current features and Gold outputs")
    d = {"snapshot": snap, "run": runs[-1], "series": {}}

    def add(key, path, columns=None):
        f = pd.read_csv(
            root / (path + ".csv"), usecols=columns.split() if columns else None
        )
        if "snapshot" in f and set(f.snapshot) != {snap}:
            raise ValueError("Snapshot mismatch in " + path)
        d[key] = json.loads(
            f.drop(columns=["mapping_sha256", "snapshot"], errors="ignore").to_json(
                orient="records", double_precision=14
            )
        )
        return f

    mapping = add(
        "map",
        f"layers/{snap}/equipment_mapping",
        "block_id pcs_id dc_input_id bcpc_id enclosure_id inferred_strings_bcpc",
    )
    heat = add("energy", "gold/heatmap")
    dates = sorted(heat.operating_day.unique())
    d["dates"] = dates
    if (
        heat.duplicated(["operating_day", "asset_id"]).any()
        or set(heat.asset_id) != set(mapping.enclosure_id)
        or len(heat) != len(dates) * len(mapping)
        or not heat.quality_status.eq("unknown").equals(heat.discharge_kwh.isna())
    ):
        raise ValueError("Incomplete or inconsistent enclosure grid")
    for direction in ("charge", "discharge"):
        np.testing.assert_allclose(
            heat[direction + "_mwh"].sum(), audit[direction + "_mwh"], rtol=0, atol=1e-8
        )
    for name in (
        "pcs_capability_daily",
        "fleet_capability",
        "station_daily",
        "dispatch_daily",
        "dispatch_direction",
        "dispatch_mismatch",
        "restrictions",
        "cell_watchlist",
        "soc_screen",
        "input_1_minus_2",
        "sharing",
        "meter_residuals",
        "meter_windows",
        "cycles",
        "cycle_sensitivity",
        "episodes",
        "quality_daily",
        "quality_summary",
        "pcs_scale",
        "strings_daily",
        "frozen_review",
    ):
        add(name, "gold/" + name)
    for name in ("watchlist", "anomaly_scores", "robustness_matrix"):
        add(name, "robustness/" + name)
    for direction in ("charge", "discharge"):
        peers = add(direction + "_peers", f"tables/lowest_{direction}d_enclosures")
        measured = heat.groupby("asset_id")[direction + "_mwh"].sum(min_count=1)
        np.testing.assert_allclose(
            peers.total_energy_kwh,
            measured.loc[peers.enclosure_id] * 1000,
            atol=1e-8,
            rtol=0,
        )
    add("full_capability", "investigations/full_capability_daily")
    add("cases", "investigations/investigation_summary")
    add("events", "investigations/event_evidence")
    add(
        "issues",
        "quality/anomaly_register",
        "asset signal rule severity start end duration_minutes treatment recommended_check",
    )
    track = pd.read_csv(
        root / "gold/station_tracking_minutes.csv", parse_dates=["timestamp"]
    )
    d["tracking"] = json.loads(
        track[["command", "actual"]].to_json(orient="values", double_precision=14)
    )
    d["tests"] = None
    for report in [
        root / "dashboard/tests.log",
        root / "robustness/tests.log",
        root / "gold/tests.log",
    ]:
        if report.exists():
            result = report.read_text().strip().splitlines()
            if result and re.search(r"\d+ (passed|failed)", result[-1]):
                d["tests"] = {
                    "report": str(report.relative_to(root)),
                    "result": result[-1],
                }
                break
    clock = pd.DatetimeIndex(track.timestamp)
    if clock.has_duplicates or not clock.is_monotonic_increasing:
        raise ValueError("Invalid station clock")
    d["clock"] = clock.strftime("%Y-%m-%d %H:%M").tolist()
    d["day"] = track.operating_day.tolist()
    d["cap"] = json.loads(track.cap.to_json(orient="values"))
    d["mismatch"] = track.mismatch.tolist()
    d["fields"] = {k: v.split() for k, v in FIELDS.items()}
    for layer, fields in d["fields"].items():
        f = pd.read_parquet(
            root / "features" / (layer + "_features.parquet"),
            columns=["asset_id", "timestamp"] + fields,
        )
        for asset, g in f.groupby("asset_id", sort=False):
            if len(g) != len(clock) or not (g.timestamp == clock).all():
                raise ValueError("Minute grid mismatch for " + asset)
            if layer == "station":
                d["station"] = asset
                np.testing.assert_allclose(
                    g.station_active_power, track.actual, equal_nan=True
                )
            d["series"][asset] = pack_series(g, fields)
    for col in ["pcs_id", "bcpc_id", "enclosure_id"]:
        if set(mapping[col]) - d["series"].keys():
            raise ValueError("Missing series for " + col)
    return pack(json.dumps(d, separators=(",", ":"), allow_nan=False).encode())


def render(root, data):
    dest = Path(root) / "dashboard"
    dest.mkdir(exist_ok=True)
    page = (
        (UI / "index.html")
        .read_text()
        .replace("/*STYLE*/", (UI / "style.css").read_text())
    )
    page = page.replace("/*APP*/", (UI / "app.js").read_text()).replace(
        "__PAYLOAD__", data
    )
    path = dest / "BESS_Operations.html"
    temp = path.with_suffix(".tmp")
    temp.write_text(page, encoding="utf-8")
    temp.replace(path)
    return path


def build_dashboard(root="outputs"):
    return render(root, payload(root))
