"""Rebuild the private performance view exclusively from the current full run."""

import base64
import gzip
import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

from . import __version__
from .kpi_common import DAY, ID, MIN, T
from .meter_review import CAUTION


def pack(*channels):
    a = np.asarray(channels, dtype="<f8")
    if a.ndim != 2 or a.shape[1] != 1440:
        raise ValueError("Expected a full operating day of minute traces")
    raw = a.view("u1").reshape(-1, 8).T.tobytes()
    return base64.b64encode(gzip.compress(raw, compresslevel=4, mtime=0)).decode()


def clean(value):
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [clean(v) for v in value]
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or pd.isna(value):
        return None
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def day_traces(f, days, fields):
    return [
        pack(*(group[k].to_numpy() for k in fields)) for group in day_groups(f, days)
    ]


def day_groups(f, days):
    groups = f.groupby(DAY, sort=True)
    if sorted(groups.groups) != days:
        raise ValueError("Missing operating days")
    for day, group in groups:
        expected = pd.date_range(day, periods=1440, freq="min") + MIN
        if not np.array_equal(group[T].values, expected.values):
            raise ValueError("Missing or duplicate minute endings")
        yield group


def exposure(frame):
    x = frame.groupby(DAY)[["low_soc_minutes", "high_soc_minutes", "soc_minutes"]].sum(
        min_count=1
    )
    for label in ("low", "high"):
        n = x[label + "_soc_minutes"]
        x[label + "_enclosure_hours"] = n / 60
        x[label + "_pct"] = 100 * n / x.soc_minutes.where(x.soc_minutes > 0)
    return x.reset_index()


def generate(root, options=None):
    root = Path(root)
    target = root / "performance_data"
    target.mkdir(exist_ok=True)

    def read(name, folder="gold"):
        return pd.read_csv(
            root / folder / (name + ".csv"), float_precision="round_trip"
        )

    def features(name, cols):
        f = pd.read_parquet(
            root / "features" / (name + "_features.parquet"),
            columns=[ID, T, DAY] + cols.split(),
        )
        f[DAY] = pd.to_datetime(f[DAY]).dt.strftime("%Y-%m-%d")
        return f.sort_values([ID, T], ignore_index=True)

    daily = read("daily_enclosure_energy", "tables")
    days = sorted(daily.date.unique())
    m = pd.read_csv(root / "equipment_mapping.csv").set_index("enclosure_id")
    soc = read("enclosure_daily")
    exp = exposure(soc)
    exp.to_csv(root / "gold/soc_exposure.csv", index=False)
    soc = soc.set_index([ID, DAY])
    caps = read("pcs_capability_daily").set_index([ID, DAY])
    strings = read("strings_daily").set_index([ID, DAY])
    res = read("meter_residuals")
    err = (
        res[
            (res.boundary == "enclosure_vi_minus_bus_vi")
            & res["mode"].isin(["charge", "discharge"])
        ]
        .groupby([ID, DAY])
        .median_abs_pct.median()
    )
    traces = {}
    station = features("station", "station_active_power external_setpoint station_soc")
    traces["station"] = day_traces(
        station, days, ["station_active_power", "external_setpoint"]
    )
    activity = []
    for day, f in zip(days, day_groups(station, days)):
        part = daily[daily.date == day]
        c = part.charged_energy_kwh.sum(min_count=1)
        d = part.discharged_energy_kwh.sum(min_count=1)
        activity.append(
            [
                c,
                d,
                "Charging" if c > d else "Discharging",
                f.station_soc.iloc[0],
                f.station_soc.iloc[-1],
            ]
        )
    limits = [f"module_{i}_{k}_limit" for i in (1, 2) for k in ("charge", "discharge")]
    volts = [
        prefix + f"dc_input_{i}_voltage" for i in (1, 2) for prefix in ("", "raw_")
    ]
    pcs = features("pcs", " ".join(["pcs_capability", *limits, *volts]))
    for unit, f in pcs.groupby(ID):
        traces[unit] = day_traces(f, days, ["pcs_capability"])
        traces[unit + "-limits"] = day_traces(f, days, limits)
        for j in (1, 2):
            key = f"dc_input_{j}_voltage"
            traces[unit + f"-BESS{j}"] = [
                pack(g[key].where(g[key] > 0), g["raw_" + key].notna())
                for g in day_groups(f, days)
            ]
    for unit, f in features("bcpc", "closed_strings").groupby(ID):
        traces[unit] = day_traces(f, days, ["closed_strings"])
    bat = features(
        "enclosure",
        "enclosure_current enclosure_soc cell_spread_v voltage_v share_deviation",
    )
    bat["spread"] = 1000 * bat.cell_spread_v
    bat["conditional"] = bat.spread.where(
        bat.enclosure_current.abs().gt(100) & bat.enclosure_soc.between(20, 80)
    )
    by = bat.groupby([ID, DAY])
    p95 = by.conditional.quantile(0.95)
    stats = by.agg(
        samples=("conditional", "count"),
        current=("enclosure_current", "count"),
        share=("share_deviation", "mean"),
    )
    voltage = bat.voltage_v.gt(0).groupby([bat[ID], bat[DAY]]).sum()
    for unit, f in bat.groupby(ID):
        traces[unit] = day_traces(
            f, days, ["enclosure_current", "enclosure_soc", "spread"]
        )
    records = []
    for row in daily.itertuples():
        unit, day = row.enclosure_id, row.date
        key = (unit, day)
        meta = m.loc[unit]
        pc = caps.loc[(meta.pcs_id, day)]
        b = strings.loc[(meta.bcpc_id, day)]
        ss = soc.loc[key]
        r = stats.loc[key]
        records.append(
            {
                "id": unit,
                "day": day,
                "block": row.block_id,
                "pcs": meta.pcs_id,
                "input": meta.dc_input_id,
                "bc": meta.bcpc_id,
                "charge": row.charged_energy_kwh,
                "discharge": row.discharged_energy_kwh,
                "throughput": row.throughput_kwh,
                "coverage": row.coverage_pct,
                "status": row.quality_status,
                "valid": row.valid_minutes,
                "invalid": row.invalid_minutes,
                "min": ss.soc_min,
                "max": ss.soc_max,
                "swing": ss.soc_swing_pp,
                "lowSOC": ss.low_soc_minutes,
                "highSOC": ss.high_soc_minutes,
                "deficit": b.deficit_under_load,
                "zero": pc.zero_minutes,
                "partial": pc.partial_minutes,
                "cap": pc.mean_pct,
                "restricted": pc.restricted_minutes,
                "strings": b.connected_pct,
                "closed": b.mean_closed,
                "nominal": b.nominal,
                "spread": p95.loc[key],
                "samples": int(r.samples),
                "currentMinutes": int(r.current),
                "voltageMinutes": int(voltage.loc[key]),
                "sharing": 100 * r.share,
                "dc": err.get((meta.dc_input_id, day)),
                "size": row.enclosures_per_pcs,
                "polarity": meta.review_polarity,
                "voltageReview": meta.review_voltage,
            }
        )
    q = read("quality_summary").iloc[0]
    pc = read("pcs_capability_period")
    dispatch = read("dispatch_daily").set_index(DAY).reindex(days)
    watch = read("cell_watchlist").sort_values("conditional_p95_mv", ascending=False)
    fleet = {
        "raw": 100 * (1 - q.missing / q.cells),
        "cap": pc.mean_pct.mean(),
        "zero": pc.zero_minutes.gt(0).sum(),
        "partial": pc.partial_minutes.sum(),
        "missingCapability": pc.unknown_minutes.sum(),
        "delivery": 100 * dispatch.directed_mwh.sum() / dispatch.request_mwh.sum()
        if dispatch.request_mwh.sum() > 0
        else None,
        "shortfall": dispatch.shortfall_mwh.sum(min_count=1),
        "spread": watch.conditional_p95_mv.median(),
        "missing": q.missing,
        "corrected": q.corrections,
        "invalid": q.invalid,
        "sentinel": q.sentinel,
    }

    def rows(df, cols):
        return df[cols.split()].values.tolist()

    cases = read("investigation_summary", "investigations")
    insights = rows(
        cases[cases.case != "station"],
        "case observation next_check category hypothesis",
    )
    register = rows(
        read("anomaly_register", "quality"),
        "asset signal rule start end duration_minutes treatment severity",
    )
    pol = read("polarity_evidence", "electrical")
    polarity = []
    for unit, f in pol.groupby("enclosure_id"):
        pairs = f[f.sibling_a.abs().ge(50) & f.normalized_a.notna()]
        polarity.append(
            [
                unit,
                len(pairs),
                pairs.normalized_a.corr(pairs.sibling_a),
                pairs.raw_current_a.corr(pairs.sibling_a),
            ]
        )
    alt = read("energy_sensitivity", "electrical")
    sensitivity = []
    for unit, f in alt[alt.pcs.isin(m[m.review_voltage].pcs_id)].groupby(
        ["pcs", "bus"]
    ):
        z = f.groupby("scenario")[["minutes", "charge_mwh", "discharge_mwh"]].sum(
            min_count=1
        )
        if "alternate_voltage" in z.index:
            sensitivity.append(
                [
                    *unit,
                    *z.loc["primary"].tolist(),
                    *z.loc["alternate_voltage"].tolist()[1:],
                ]
            )
    cycles = read("cycle_sensitivity")
    extension = int((options or {}).get("extension_minutes", 265))
    cycles = cycles[cycles.matched & cycles.extra_minutes.isin([0, extension])]
    events = read("anomaly_register", "quality")
    rules = read("rule_summary", "quality").set_index("rule").readings
    scales = read("meter_screen")
    checks = read("validation_overall_summary", "tables").iloc[0]
    weakest = (
        read("inverter_power_validation", "tables").nsmallest(1, "correlation").iloc[0]
    )
    extra = {
        "meters": read("meter_windows").to_dict("records"),
        "warning": CAUTION,
        "channel_states": read("channel_states").to_dict("records")
        if (root / "gold/channel_states.csv").exists()
        else [],
        "exposure": exp.to_dict("records"),
        "directions": read("dispatch_period").to_dict("records"),
        "capability": pc[
            ["zero_minutes", "partial_minutes", "unknown_minutes", "deficit_pp_hours"]
        ]
        .sum()
        .to_dict(),
        "reverse": rows(
            dispatch.reset_index(), "operating_day opposite opposite_within_1mw"
        ),
        "electrical": checks.to_dict(),
        "weakest": weakest.to_dict(),
        "polarity": polarity,
        "sensitivity": sensitivity,
        "profile": [
            q.cells,
            q.missing,
            q.duplicate_pct,
            events[events.rule == "missing_run"].groupby(["asset", "signal"]).ngroups,
            len(read("constant_signals", "quality")),
            rules.get("cell_order", 0),
        ],
        "cycles": rows(
            cycles,
            "start end start_soc end_soc charge_mwh discharge_mwh observed_ratio_pct extra_minutes",
        ),
        "cap": read("fleet_capability")
        .set_index(DAY)
        .reindex(days)
        .minute_weighted_pct.tolist(),
        "dispatch": rows(dispatch, "delivery_pct mae_kw shortfall_mwh"),
        "watch": rows(watch.head(4), "asset_id conditional_p95_mv conditional_minutes"),
        "imbalance": rows(
            read("input_1_minus_2"), "asset_id operating_day net_kwh_each"
        ),
        "runs": rows(read("restrictions"), "asset_id start end minutes recovered"),
        "checks": "Reconciled enclosure minutes and energy",
        "scales": scales.groupby("boundary").scale_review.sum().to_dict(),
    }
    data = clean(
        {
            "version": __version__,
            "records": records,
            "days": days,
            "fleet": fleet,
            "activity": activity,
            "insights": insights,
            "register": register,
            "extra": extra,
        }
    )
    for folder, names in {
        "tables": ["daily_enclosure_energy"],
        "investigations": [
            "matched_power",
            "full_capability_daily",
            "full_capability_minutes",
        ],
    }.items():
        (target / folder).mkdir(exist_ok=True)
        for name in names:
            shutil.copyfile(
                root / folder / (name + ".csv"), target / folder / (name + ".csv")
            )
    raw = json.dumps([data, traces], separators=(",", ":"), allow_nan=False).encode()
    (target / "snapshot.json.gz").write_bytes(
        gzip.compress(raw, compresslevel=5, mtime=0)
    )
    return data
