"""Build a private offline performance dashboard from a trusted snapshot and reviewed tables."""

import argparse
import base64
import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd
from plotly.offline import get_plotlyjs

UI = Path(__file__).resolve().parents[1] / "performance"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def compare(expected, actual, keys, name):
    """Reject missing or extra rows, duplicate keys, changed nulls and schema drift."""
    for frame in (expected, actual):
        require(not frame.duplicated(keys).any(), f"{name}: duplicate {keys}")
    left = expected.set_index(keys).sort_index()
    right = actual.set_index(keys).sort_index()
    pd.testing.assert_frame_equal(
        left, right[left.columns], check_dtype=False, atol=1e-9, rtol=1e-11, obj=name
    )


def channel(packed):
    raw = gzip.decompress(base64.b64decode(packed, validate=True))
    return np.frombuffer(
        np.frombuffer(raw, dtype="u1").reshape(8, -1).T.tobytes(), dtype="<f8"
    ).reshape(-1, 1440)[0]


def pool(power, ids, use):
    """Store totals once per distinct daily validity mask. Apply PCS exclusions in the browser."""
    samples = power[:, use]
    valid = np.isfinite(samples).all(axis=1)
    rows = samples[valid]
    totals = np.column_stack(
        (np.maximum(-rows, 0).sum(axis=1), np.maximum(rows, 0).sum(axis=1))
    )
    return dict(zip(np.asarray(ids)[valid], totals.tolist()))


def benchmarks(data, traces):
    pools = []
    for pos, day in enumerate(data["days"]):
        rows = [r for r in data["records"] if r["day"] == day]
        ids = [r["id"] for r in rows]
        voltages = {r: channel(traces[r][pos]) for r in {x["input"] for x in rows}}
        power = []
        for r in rows:
            v = voltages[r["input"]]
            amps = channel(traces[r["id"]][pos])
            power.append(np.where(v > 0, amps * v / 60000, np.nan))
        power = np.asarray(power)
        masks = {}
        for r, series in zip(rows, power):
            use = np.isfinite(series)
            require(int(use.sum()) == r["valid"], "Minute coverage mismatch")
            if not use.any():
                r["pool"] = None
                require(
                    r["charge"] is None and r["discharge"] is None,
                    "Missing day has energy",
                )
                continue
            key = use.tobytes()
            if key not in masks:
                masks[key] = len(pools)
                pools.append(pool(power, ids, use))
            r["pool"] = masks[key]
            np.testing.assert_allclose(
                pools[r["pool"]][r["id"]],
                [r["charge"], r["discharge"]],
                rtol=0,
                atol=1e-8,
                err_msg=r["id"] + " " + day,
            )
    return pools


def command_levels(frame):
    if "command_pp" in frame:
        if "command_pct" in frame:
            if not frame.command_pct.equals(frame.command_pp):
                raise ValueError("Conflicting command levels")
            return frame.drop(columns="command_pp")
        return frame.rename(columns={"command_pp": "command_pct"})
    return frame


def build(folder, output):
    data, traces = json.loads(
        gzip.decompress((folder / "snapshot.json.gz").read_bytes())
    )
    if "electrical" not in data["extra"]:
        raise ValueError(
            "Rebuild performance_data from current full analysis before rendering"
        )
    daily = pd.read_csv(folder / "tables/daily_enclosure_energy.csv")
    records = pd.DataFrame(data["records"])
    fields = {
        "id": "enclosure_id",
        "day": "date",
        "pcs": "inverter_id",
        "input": "dc_input_id",
        "size": "enclosures_per_pcs",
        "charge": "charged_energy_kwh",
        "discharge": "discharged_energy_kwh",
        "throughput": "throughput_kwh",
        "coverage": "coverage_pct",
        "valid": "valid_minutes",
        "invalid": "invalid_minutes",
        "status": "quality_status",
    }
    compare(
        records[list(fields)].rename(columns=fields),
        daily,
        ["enclosure_id", "date"],
        "snapshot",
    )
    require(sorted(daily.date.unique()) == data["days"], "Snapshot dates differ")
    require(
        len(daily) == daily.enclosure_id.nunique() * len(data["days"]),
        "Incomplete grid",
    )
    pools = benchmarks(data, traces)
    inv = folder / "investigations"
    strict = pd.read_csv(inv / "full_capability_daily.csv")
    detail = command_levels(pd.read_csv(inv / "full_capability_minutes.csv"))
    require(
        strict.asset_id.nunique() == 1 and strict.asset_id.iloc[0] in set(records.pcs),
        "Unknown PCS",
    )
    require(
        sorted(strict.operating_day) == data["days"], "Inconsistent comparison dates"
    )
    require(
        not detail.timestamp.duplicated().any()
        and detail.asset_id.eq(strict.asset_id.iloc[0]).all()
        and detail.pcs_capability.eq(100).all()
        and detail.peers.ge(5).all()
        and detail.command_pct.ge(50).all()
        and detail.operating_day.isin(data["days"]).all()
        and detail.below_peer.eq(detail.actual_kw < detail.peer_kw).all(),
        "Invalid matched minutes",
    )
    from bess_analytics.peer_comparisons import daily_matches

    expected = daily_matches(detail.set_index("timestamp"), data["days"])
    expected["below_peer_minutes"] = expected.below_peer_minutes.astype(float)
    compare(expected, strict, ["operating_day"], "Inverter comparison")
    context = command_levels(pd.read_csv(inv / "matched_power.csv"))
    extra = {
        "pools": pools,
        "strict": json.loads(strict.to_json(orient="records", double_precision=15)),
        "context": {
            "days": sorted(context.operating_day.unique()),
            "minutes": len(context),
            "capability": context.pcs_capability.mean()
            if context.pcs_capability.notna().any()
            else None,
        },
    }
    payload = json.dumps(
        [data, traces, extra], allow_nan=False, separators=(",", ":")
    ).replace("<", r"\u003c")
    html = (
        (UI / "index.html").read_text(encoding="utf-8")
        + "<script>"
        + get_plotlyjs()
        + "</script>\n"
        + '<script type="application/json" id="snapshot">'
        + payload
        + "</script>\n<script>\n"
        + (UI / "app.js").read_text(encoding="utf-8")
        + "\n</script></html>\n"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding="utf-8")
    print(
        f"{output} · {len(records)} daily records · {len(detail)} matched inverter minutes"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.data, args.output)
