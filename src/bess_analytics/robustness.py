"""Sensitivity, conditional peer comparisons and explainable review priorities."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

A, T, D = "asset_id", "timestamp", "operating_day"
BANDS = {"sensitive": (30, 3, 3), "reference": (40, 4, 5), "strict": (50, 5, 10)}


def ranks(values):
    """Ascending ranks. Stable identifier tie break, no rank for missing values."""
    return values.sort_index().rank(method="first").reindex(values.index)


def energy(frame, power):
    by = frame[A]
    return pd.DataFrame(
        {
            "charge": -power.clip(upper=0).groupby(by).sum(min_count=1) / 60000,
            "discharge": power.clip(lower=0).groupby(by).sum(min_count=1) / 60000,
            "minutes": power.groupby(by).count(),
            "expected": power.groupby(by).size(),
        }
    )


def scenarios(e, p, site):
    base = energy(e, e.power_kw)
    yield "measured", base, "MWh"
    yield "raw_sign", energy(e, e.power_kw * e.current_multiplier), "MWh"
    alt = p.set_index([A, T])
    other = e.dc_input_id.str.endswith("1")
    index = pd.MultiIndex.from_frame(e[["pcs_id", T]])
    volts = pd.Series(
        np.where(
            other,
            alt.dc_input_2_voltage.reindex(index),
            alt.dc_input_1_voltage.reindex(index),
        ),
        index=e.index,
    )
    swapped = e.enclosure_current * volts.where(volts.gt(0)) / 1000
    yield "swap_all", energy(e, swapped), "MWh"
    changed = e.pcs_id.isin(site["review"]["voltage_assignment"])
    yield "swap_review_only", energy(e, e.power_kw.where(~changed, swapped)), "MWh"
    for kw in [1, 5, 10]:
        yield (
            f"ignore_within_{kw}kw",
            energy(e, e.power_kw.mask(e.power_kw.abs().le(kw), 0)),
            "MWh",
        )
    yield "complete_only", base.where(base.minutes.eq(base.expected)), "MWh"
    rate = base.copy()
    cols = ["charge", "discharge"]
    rate[cols] = base[cols].div(base.minutes.replace(0, np.nan), axis=0) * 1000
    yield "per_usable_minute", rate, "kWh/min"
    relative = rate.copy()
    size = e.groupby(A).enclosures_per_pcs.first()
    med = rate[cols].groupby(size).transform("median")
    relative[cols] = rate[cols].div(med.where(med.gt(0))) * 100
    yield "peer_relative", relative, "% of same-size median rate"
    for day in sorted(e[D].unique()):
        keep = e[D].ne(day)
        yield "omit_" + str(day), energy(e.loc[keep, [A]], e.power_kw[keep]), "MWh"


def sensitivity(e, p, site, period):
    rows = []
    for name, table, unit in scenarios(e, p, site):
        for direction in ("charge", "discharge"):
            value = table[direction]
            baseline = period[direction + "_mwh"]
            if name == "measured":
                np.testing.assert_allclose(
                    value, baseline.reindex(value.index), rtol=0, atol=1e-9
                )
            r = pd.DataFrame(
                {
                    "value": value,
                    "baseline_rank": ranks(baseline),
                    "position": ranks(value),
                    "samples": table.minutes,
                    "expected": table.expected,
                }
            )
            if name == "complete_only":
                r["samples"], r["expected"] = period.valid, period.observed_minutes
            r["coverage_pct"] = 100 * r.samples / r.expected
            r["change"] = r.position - r.baseline_rank
            r["eligible"] = r.position.notna()
            r["lowest_five"] = r.position.le(5)
            r["retained"] = r.lowest_five & r.baseline_rank.le(5)
            rows.append(
                r.reset_index().assign(scenario=name, direction=direction, unit=unit)
            )
    matrix = pd.concat(rows, ignore_index=True)
    g = matrix.groupby(["direction", "scenario"])
    summary = g.agg(
        eligible=("eligible", "sum"), retained_lowest_five=("retained", "sum")
    )
    summary["changed_positions"] = (
        matrix.change.abs().gt(0).groupby([matrix.direction, matrix.scenario]).sum()
    )
    summary["largest_move"] = g.change.agg(lambda x: x.abs().max())
    summary["lowest_five"] = (
        matrix[matrix.lowest_five]
        .sort_values("position")
        .groupby(["direction", "scenario"])[A]
        .agg(", ".join)
    )
    return matrix, summary.reset_index()


def baselines(x, keys):
    """Equal weight per peer PCS. Exclude the subject inverter and sparse peers."""
    per = (
        x.groupby(keys + ["pcs_id"], observed=True)
        .mv.agg(["median", "count"])
        .reset_index()
    )
    per["reference"] = per["median"].where(per["count"].ge(10))
    records = {}
    for _, group in per.groupby(keys, observed=True):
        group = group.copy()
        v = group.reference.dropna()
        for idx, parent in group.pcs_id.items():
            peers = v[group.loc[v.index, "pcs_id"].ne(parent)].to_numpy()
            n = len(peers)
            if n < 5:
                records[idx] = (n, np.nan, np.nan, np.nan)
            else:
                median = np.median(peers)
                records[idx] = (
                    n,
                    median,
                    np.median(abs(peers - median)),
                    np.percentile(peers, 95),
                )
    per[["peer_count", "peer_mv", "mad_mv", "p95_peer_mv"]] = [
        records[i] for i in per.index
    ]
    return per


def peer_screen(e):
    keys = [
        "enclosures_per_pcs",
        "mode",
        "soc_bin",
        "load_bin",
        "closed_strings",
        "cap_bin",
    ]
    ok = (
        e.enclosure_soc.between(20, 80)
        & e.enclosure_current.abs().gt(100)
        & e.cell_spread_v.notna()
        & e.power_kw.notna()
        & e.closed_strings.gt(0)
        & e.pcs_capability.notna()
    )
    x = e.loc[
        ok, [A, T, "pcs_id", "enclosures_per_pcs", "mode", "closed_strings"]
    ].copy()
    x["mv"] = e.loc[ok, "cell_spread_v"] * 1000
    x["soc_bin"] = e.loc[ok, "enclosure_soc"] // 20
    x["load_bin"] = e.loc[ok, "enclosure_current"].abs() // 100
    x["cap_bin"] = np.select(
        [e.loc[ok, "pcs_capability"].eq(100), e.loc[ok, "pcs_capability"].ge(80)],
        ["full", "80_to_100"],
        "below_80",
    )
    refs = baselines(x, keys)
    x = x.join(
        refs.set_index(keys + ["pcs_id"])[
            ["peer_count", "peer_mv", "mad_mv", "p95_peer_mv"]
        ],
        on=keys + ["pcs_id"],
        validate="m:1",
    )
    x["residual_mv"] = x.mv - x.peer_mv
    x["robust_z"] = x.residual_mv / (1.4826 * x.mad_mv).clip(lower=1)
    x["peer_count"] = x.peer_count.where(x.robust_z.notna())
    g = x.groupby(A)
    result = g.agg(
        condition_minutes=(T, "size"),
        samples=("robust_z", "count"),
        median_residual_mv=("residual_mv", "median"),
        median_peer_count=("peer_count", "median"),
    )
    result["p95_z"] = g.robust_z.quantile(0.95)
    result["p95_mv"] = g.mv.quantile(0.95)
    for label, (floor, z, length) in BANDS.items():
        hit = x.mv.gt(floor) & x.robust_z.gt(z) & x.mv.gt(x.p95_peer_mv)
        duration = run_lengths(x, hit)
        result[label + "_minutes"] = (
            duration.ge(length).groupby(x[A]).sum().where(result.samples.gt(0))
        )
        result[label + "_score"] = (
            100 * result[label + "_minutes"] / result.samples.replace(0, np.nan)
        )
        if label == "reference":
            x["flag"] = duration.ge(length)
            result["longest"] = duration.groupby(x[A]).max().where(result.samples.gt(0))
    return refs, result, x


def run_lengths(f, mask):
    cut = (
        f[A].ne(f[A].shift())
        | f[T].diff().ne(pd.Timedelta("1min"))
        | mask.ne(mask.shift())
    )
    return mask.groupby(cut.cumsum()).transform("sum")


def quality(n, expected):
    return np.select([n.eq(0), n.eq(expected)], ["unknown", "complete"], "partial")


def summarize(
    f,
    category,
    eligible,
    hit,
    impact,
    unit,
    severity,
    affected=1,
    minimum=5,
    corrected=None,
):
    """Observed exposure only. Preserve independent issue types on the same asset."""
    flag = eligible & hit
    lengths = run_lengths(f, flag)
    keep = lengths.ge(minimum)
    if not keep.any():
        return pd.DataFrame()
    data = f[[A, D, T]].assign(
        samples=eligible,
        flag=keep,
        longest=lengths,
        impact=impact.where(keep),
        affected=affected,
        corrected=0 if corrected is None else corrected.astype(int),
    )
    g = data.groupby(A)
    r = g.agg(
        expected=(T, "size"),
        samples=("samples", "sum"),
        minutes=("flag", "sum"),
        longest=("longest", "max"),
        affected=("affected", "max"),
        corrections=("corrected", "sum"),
    )
    r = r[r.minutes.gt(0)].copy()
    r["impact"] = g.impact.sum(min_count=1)
    active = data[keep].groupby(A)
    r["days"] = active[D].nunique()
    r["first_seen"], r["last_seen"] = active[T].min(), active[T].max()
    return r.reset_index().assign(category=category, unit=unit, severity=severity)


def classify(e, p, b, s, x, m):
    rows = []
    size = m.groupby("pcs_id").size()
    slots = m.groupby("bcpc_id").size()
    pcs = p.pcs_capability
    restriction = pcs.lt(100)
    parent = run_lengths(p, restriction).ge(5)
    rows.append(
        summarize(
            p,
            "PCS restriction",
            pcs.notna(),
            restriction,
            (100 - pcs) / 60,
            "percentage point hours",
            3,
            p[A].map(size),
        )
    )
    invalid = p.dc_input_2_power_flag.eq("stopped_dc") | p.dc_input_1_power_flag.eq(
        "stopped_dc"
    )
    rows.append(
        summarize(
            p,
            "telemetry issue",
            pd.Series(True, index=p.index),
            invalid,
            invalid.astype(float),
            "suspect DC minutes",
            3,
            p[A].map(size),
            1,
        )
    )
    parent_flags = pd.Series(
        parent.to_numpy(), index=pd.MultiIndex.from_frame(p[[A, T]])
    )

    def covered(f):
        return (
            parent_flags.reindex(pd.MultiIndex.from_frame(f[["pcs_id", T]]))
            .fillna(False)
            .to_numpy()
        )

    b_parent = covered(b)
    e_parent = covered(e)
    # Distinguish unknown child visibility from observed restriction.
    missing = e.power_kw.isna()
    corrected = e.enclosure_current_flag.eq("polarity")
    rows.append(
        summarize(
            e,
            "telemetry issue",
            pd.Series(True, index=e.index),
            missing,
            missing.astype(float),
            "unusable energy minutes",
            2,
            minimum=1,
            corrected=corrected,
        )
    )
    load = b.amps.abs().ge(50) & b.closed_strings.notna() & ~b_parent
    deficit = b.closed_strings.lt(b.nominal_strings)
    rows.append(
        summarize(
            b,
            "battery/string restriction",
            load,
            deficit,
            b.nominal_strings - b.closed_strings,
            "loaded string-minutes",
            2,
            b[A].map(slots),
        )
    )
    # Require weak response relative to loaded siblings, not just low or high SOC.
    group = e.groupby(["dc_input_id", T]).power_kw
    sibling = (
        (group.transform("sum") - e.power_kw) / (group.transform("size") - 1)
    ).where(group.transform("count").eq(group.transform("size")))
    soc_valid = sibling.abs().ge(50) & e.enclosure_soc.notna() & ~e_parent
    limit = (
        (
            (e.enclosure_soc.le(10) & sibling.gt(0))
            | (e.enclosure_soc.ge(90) & sibling.lt(0))
        )
        & (e.power_kw.abs() < 0.5 * sibling.abs())
        & sibling.abs().ge(50)
    )
    rows.append(
        summarize(
            e,
            "SOC limit",
            soc_valid,
            limit,
            e.power_kw.abs() / 60000,
            "MWh at SOC boundary",
            1,
            corrected=corrected,
        )
    )
    qualified = x.robust_z.notna().groupby(x[A]).transform("sum").ge(60)
    e["z"] = x.robust_z.where(qualified)
    rows.append(
        summarize(
            e,
            "voltage spread",
            e.z.notna(),
            x.flag.reindex(e.index, fill_value=False),
            e.cell_spread_v * 1000,
            "mV-minutes",
            3,
            corrected=corrected,
        )
    )
    valid = s.command.abs().gt(20000) & s.actual.notna()
    rows.append(
        summarize(
            s,
            "dispatch mismatch",
            valid,
            (s.command - s.actual).abs().gt(5000),
            (s.command.abs() - s.actual * np.sign(s.command)).clip(lower=0) / 60000,
            "positive shortfall MWh",
            3,
        )
    )
    logged = p.dc_input_1_power + p.dc_input_2_power
    bus = (
        p.bus_1_current * p.dc_input_1_voltage + p.bus_2_current * p.dc_input_2_voltage
    ) / 1000
    matched = logged.abs().gt(100) & bus.notna()
    rows.append(
        summarize(
            p,
            "reconciliation issue",
            matched,
            (logged - bus).abs().gt(0.1 * logged.abs()),
            (logged - bus).abs() / 60000,
            "absolute matched MWh difference",
            2,
            p[A].map(size),
        )
    )
    input_key = m.groupby("bcpc_id").dc_input_id.first()
    bus_current = pd.concat(
        [
            p.assign(controller=p[A] + "-BESS" + str(j)).set_index(["controller", T])[
                f"bus_{j}_current"
            ]
            for j in (1, 2)
        ]
    )
    reference = pd.Series(
        bus_current.reindex(
            pd.MultiIndex.from_arrays([b[A].map(input_key), b[T]])
        ).to_numpy(),
        index=b.index,
    )
    diff = (reference - b.amps).abs()
    rows.append(
        summarize(
            b,
            "reconciliation issue",
            reference.abs().gt(50) & b.amps.notna(),
            diff.gt(0.1 * reference.abs()),
            diff / 60,
            "absolute matched Ah difference",
            2,
            b[A].map(slots),
        )
    )
    # Counts describe overlap only, never added to the parent impact.
    overlap = (
        pd.DataFrame({"parent": e.pcs_id, "soc_overlap": e_parent & limit})
        .groupby("parent")
        .sum()
    )
    overlap["controller_overlap"] = (
        (b_parent & deficit & b.amps.abs().ge(50)).groupby(b.pcs_id).sum()
    )
    result = pd.concat(rows, ignore_index=True)
    result["opportunity_pct"] = 100 * result.samples / result.expected
    visible = result.samples.where(
        result.category.ne("telemetry issue"), result.expected - result.minutes
    )
    result["coverage_pct"] = 100 * visible / result.expected
    result["rate_pct"] = 100 * result.minutes / result.samples
    result["quality_status"] = quality(visible, result.expected)
    result["confidence"] = np.select(
        [result.samples.lt(60), result.samples.lt(300)], ["low", "moderate"], "higher"
    )
    # Scale impact within rule only because measurement units differ.
    result["impact_percentile"] = result.groupby(["category", "unit"]).impact.rank(
        pct=True
    )
    result["priority"] = (
        25 * result.severity / 3
        + 20 * result.longest.clip(upper=120) / 120
        + 10 * result.rate_pct / 100
        + 15 * result.affected.clip(upper=6) / 6
        + 20 * result.impact_percentile
        + 10 * result.samples.clip(upper=300) / 300
    )
    result["eligible"] = result.samples.ge(60)
    watch = (
        result[result.eligible & result.longest.ge(5)]
        .sort_values(["priority", A], ascending=[False, True])
        .copy()
    )
    watch.insert(0, "priority_rank", np.arange(1, len(watch) + 1))
    return result, watch, overlap.reset_index()


def build(root="outputs", site_path="config/site.private.yaml"):
    root = Path(root)
    out = root / "robustness"
    out.mkdir(exist_ok=True)
    snap = (root / "layers/LATEST").read_text().strip()
    folder = root / "layers" / snap
    site = yaml.safe_load(Path(site_path).read_text())
    audit = json.loads((folder / "transformation_audit.json").read_text())
    if (
        hashlib.sha256(Path(site_path).read_bytes()).hexdigest() != audit["site_sha256"]
        or json.loads((root / "features/feature_audit.json").read_text())["snapshot"]
        != snap
        or set(pd.read_csv(root / "gold/heatmap.csv").snapshot) != {snap}
        or json.loads((root / "gold/execution.jsonl").read_text().splitlines()[-1])[
            "status"
        ]
        != "passed"
    ):
        raise ValueError(
            "Rebuild layers, features and Gold with the same site settings"
        )
    mapping = folder / "equipment_mapping.csv"
    version = hashlib.sha256(mapping.read_bytes()).hexdigest()
    m = pd.read_csv(mapping)

    def save(name, data):
        data.assign(snapshot=snap, mapping_sha256=version).to_csv(
            out / (name + ".csv"), index=False
        )

    def read(name, fields):
        f = pd.read_parquet(
            root / "features" / (name + "_features.parquet"),
            columns=[A, T, D] + fields.split(),
        )
        if f.duplicated([A, T]).any() or len(f) != audit["tables"][name]["rows"]:
            raise ValueError("Unexpected grid for " + name)
        return f.sort_values([A, T], ignore_index=True)

    p = read(
        "pcs",
        "pcs_capability dc_input_1_power dc_input_2_power dc_input_1_voltage dc_input_2_voltage "
        "bus_1_current bus_2_current dc_input_1_power_flag dc_input_2_power_flag",
    )
    b = read("bcpc", "nominal_strings closed_strings")
    e = read(
        "enclosure",
        "pcs_id bcpc_id dc_input_id power_kw enclosure_current enclosure_soc cell_spread_v "
        "mode enclosures_per_pcs current_multiplier enclosure_current_flag source_file source_row",
    )
    s = read("station", "external_setpoint station_active_power").rename(
        columns={"external_setpoint": "command", "station_active_power": "actual"}
    )
    period = pd.read_csv(root / "gold/enclosure_period.csv").set_index(A)
    matrix, summary = sensitivity(e, p, site, period)
    matrix["quality_status"] = quality(matrix.samples, matrix.expected)
    matrix["confidence"] = np.select(
        [~matrix.eligible, matrix.coverage_pct.lt(90), matrix.coverage_pct.lt(100)],
        ["excluded", "low", "moderate"],
        "higher",
    )
    matrix["multiplier"] = matrix[A].map(e.groupby(A).current_multiplier.first())
    matrix.loc[matrix.scenario.eq("raw_sign"), "multiplier"] = 1
    save("robustness_matrix", matrix)
    save("sensitivity_summary", summary)
    print("Rank scenarios verified", flush=True)
    b["pcs_id"] = b[A].map(m.groupby("bcpc_id").pcs_id.first())
    grouped = e.groupby(["bcpc_id", T]).enclosure_current
    total = grouped.sum(min_count=1).where(grouped.count().eq(grouped.size()))
    b["amps"] = total.reindex(pd.MultiIndex.from_frame(b[[A, T]])).to_numpy()
    for f, key, col in [
        (p, "pcs_id", "pcs_capability"),
        (b, "bcpc_id", "closed_strings"),
    ]:
        e[col] = (
            f.set_index([A, T])[col]
            .reindex(pd.MultiIndex.from_frame(e[[key, T]]))
            .to_numpy()
        )
    refs, scores, x = peer_screen(e)
    save("peer_baselines", refs)
    scores = scores.reindex(period.index)
    scores[["samples", "condition_minutes"]] = (
        scores[["samples", "condition_minutes"]].fillna(0).astype(int)
    )
    scores["eligible"] = scores.samples.ge(60)
    scores["coverage_pct"] = (
        100 * scores.samples / scores.condition_minutes.replace(0, np.nan)
    )
    scores["energy_coverage_pct"] = period.coverage_pct
    scores["corrections"] = e.enclosure_current_flag.eq("polarity").groupby(e[A]).sum()
    scores["quality_status"] = quality(scores.samples, scores.condition_minutes)
    scores["confidence"] = np.select(
        [~scores.eligible, scores.samples.lt(300)], ["low", "moderate"], "higher"
    )
    capacity = site["oem"].get("enclosure_capacity_kwh")
    scores["throughput_per_capacity"] = (
        period.throughput_mwh * 1000 / capacity if capacity else np.nan
    )
    for label in BANDS:
        scores.loc[~scores.eligible, label + "_score"] = np.nan
    save("anomaly_scores", scores.reset_index())
    print("Peer comparison complete", flush=True)
    rules, watch, overlap = classify(e, p, b, s, x, m)
    unknown = (
        scores[~scores.eligible]
        .reset_index()
        .assign(category="unknown", reason="Insufficient comparable spread samples")
    )
    unknown["eligible"] = False
    unknown["expected"] = unknown.condition_minutes
    save(
        "rule_classifications",
        pd.concat(
            [
                rules,
                unknown[
                    [
                        "asset_id",
                        "eligible",
                        "category",
                        "samples",
                        "expected",
                        "confidence",
                        "quality_status",
                        "coverage_pct",
                        "corrections",
                        "reason",
                    ]
                ],
            ],
            ignore_index=True,
        ),
    )
    save("watchlist", watch.assign(eligible=True))
    save("consolidated_alerts", overlap)
    examples(e, b, save)
    save("exploratory_neighbors", neighbors(scores, period, m))
    replay(e, period, save)
    overview(out, matrix, summary, scores, watch)
    return out


def examples(e, b, save):
    cases = []

    def example(frame, mask, label, value, explanation):
        if mask.any():
            f = frame.loc[mask].iloc[0]
            cases.append(
                {
                    "example": label,
                    "asset_id": f[A],
                    "timestamp": f[T],
                    "value": f[value],
                    "field": value,
                    "occurrences": mask.sum(),
                    "interpretation": explanation,
                }
            )

    idle = e.power_kw.abs().le(5)
    example(
        e,
        idle & e.enclosure_current.abs().gt(1),
        "idle current",
        "enclosure_current",
        "Small current in the idle band does not establish a string fault.",
    )
    example(
        e,
        e.enclosure_soc.le(10) & e.power_kw.lt(-5),
        "low SOC",
        "enclosure_soc",
        "Charging at low SOC is compatible with normal operation.",
    )
    example(
        e,
        e.enclosure_current.isna() & e.power_kw.isna(),
        "missing telemetry",
        "enclosure_current",
        "Power remains unknown. A blank reading cannot establish zero output.",
    )
    g = b.groupby([A, D]).closed_strings
    example(
        b,
        b.closed_strings.eq(b.nominal_strings)
        & g.transform("min").eq(g.transform("max"))
        & g.transform("count").eq(g.transform("size")),
        "constant status",
        "closed_strings",
        "A steady full controller count is plausible. Check dynamic signals before alleging a freeze.",
    )
    save("false_positive_examples", pd.DataFrame(cases))


def replay(e, period, save):
    """Simulation only. Ingest one recorded hour at a time with deterministic arrival jitter."""
    batches = e[[A, "source_file", "source_row"]].copy()
    batches["batch"] = (batches.source_row - 1) // 60
    batches["charge"] = -e.power_kw.clip(upper=0) / 60000
    batches["discharge"] = e.power_kw.clip(lower=0) / 60000
    batches["valid"] = e.power_kw.notna().astype(int)
    sums = batches.groupby(["source_file", "batch", A])[
        ["charge", "discharge", "valid"]
    ].sum()
    ids = sums.index.droplevel(A).unique()
    arrivals = np.arange(len(ids)) * 60 + np.random.default_rng(14).integers(
        0, 100, len(ids)
    )
    state = pd.DataFrame(0.0, index=period.index, columns=sums.columns)
    checkpoints = []
    for i in np.argsort(arrivals, kind="stable"):
        file, batch = ids[i]
        state = state.add(sums.loc[(file, batch)], fill_value=0)
        checkpoints.append(
            {
                "simulation": True,
                "source_file": file,
                "batch": int(batch),
                "simulated_arrival_seconds": int(arrivals[i]),
                "checkpoint": len(checkpoints) + 1,
                "cumulative_charge_mwh": state.charge.sum(),
                "cumulative_discharge_mwh": state.discharge.sum(),
                "cumulative_valid_minutes": int(state.valid.sum()),
            }
        )
    for col in ("charge", "discharge"):
        np.testing.assert_allclose(
            state[col].where(state.valid.gt(0)),
            period[col + "_mwh"].reindex(state.index),
            atol=1e-9,
            rtol=0,
        )
    np.testing.assert_array_equal(state.valid, period.valid.reindex(state.index))
    save("simulated_replay_checkpoints", pd.DataFrame(checkpoints))


def neighbors(scores, period, m):
    """Exploratory distance to five nearest other-PCS units within each PCS size."""
    features = scores[["median_residual_mv", "p95_z"]].join(
        period[["kwh_per_valid_minute", "pcs_size"]]
    )
    features["parent"] = features.index.map(m.set_index("enclosure_id").pcs_id)
    features["distance"] = np.nan
    keep = scores.eligible & period.coverage_pct.ge(90)
    for _, group in (
        features[keep]
        .dropna(subset=["median_residual_mv", "p95_z", "kwh_per_valid_minute"])
        .groupby("pcs_size")
    ):
        values = group[["median_residual_mv", "p95_z", "kwh_per_valid_minute"]]
        scale = values.quantile(0.75) - values.quantile(0.25)
        z = (
            (values - values.median()) / scale.clip(lower=[1, 1, 0.01], axis=0)
        ).to_numpy()
        dist = np.sqrt(((z[:, None] - z[None, :]) ** 2).sum(axis=2))
        parent = group.parent.to_numpy()
        dist[parent[:, None] == parent[None, :]] = np.inf
        nearest = np.sort(dist, axis=1)[:, :5]
        if nearest.shape[1] == 5:
            features.loc[group.index, "distance"] = np.where(
                np.isfinite(nearest).all(axis=1), nearest.mean(axis=1), np.nan
            )
    features["percentile"] = features.groupby("pcs_size").distance.rank(pct=True) * 100
    return features.sort_values("distance", ascending=False).reset_index()


def overview(out, matrix, summary, scores, watch):
    """Offline review of observed rank changes and threshold sensitivity."""
    from html import escape

    table = matrix.pivot(index=A, columns=["direction", "scenario"], values="position")
    ids = sorted(table.index)
    choices = "".join(f"<option>{escape(str(i))}</option>" for i in ids)
    selected = table[("charge", "measured")].nsmallest(5).index[-1]
    data = {}
    for direction in ("charge", "discharge"):
        subset = table[direction].reindex(columns=matrix.scenario.unique())
        data[direction] = json.loads(subset.to_json(orient="index"))
    html = (
        """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>Ranking sensitivity</title>
<style>body{font:16px/1.5 system-ui;color:#16344a;background:#f1f5f6;margin:3% auto;max-width:1030px;width:94%}
h1,h2{line-height:1.15}section{padding:20px 24px;margin:20px 0;background:white;border-radius:10px;overflow:auto}
select{font:inherit;padding:6px;color:inherit;margin-right:18px}table{width:100%;border-collapse:collapse;font-size:14px}
td,th{padding:6px 10px;text-align:right;white-space:nowrap;border-bottom:1px solid #eee}
td:first-child,th:first-child{text-align:left}th{background:#dae8ed}a{color:#006b6b}
.low{color:#973811;font-weight:bold;background:#fff2e7}#caption{font-weight:600;color:#006b6b}</style>
<h1>How stable are the energy rankings?</h1>
<p>Rank 1 means the lowest value. Compare the same enclosure under different assumptions.
Orange marks a place in the lowest five. A blank rank means the enclosure was excluded.</p>
<section><label>Enclosure <select id="asset">"""
        + choices
        + """</select></label>
<label>Direction <select id="direction"><option>charge</option><option>discharge</option></select></label>
<p id="caption"></p><table><thead><tr><th>Scenario</th><th>Rank</th><th>Change from measured</th></tr></thead>
<tbody id="rows"></tbody></table><p>Complete-only ranks use a smaller pool. Per-minute rankings cannot recover
unobserved operation. Hypothetical exclusions of idle energy leave the measured totals unchanged in the source tables.</p></section>
<script>const data="""
        + json.dumps(data).replace("<", "\\u003c")
        + """;
const asset=document.querySelector('#asset'),direction=document.querySelector('#direction');
asset.value="""
        + json.dumps(str(selected))
        + """;
function refresh(){let items=data[direction.value][asset.value], base=items.measured, ranks=[];
const body=document.querySelector('#rows');body.replaceChildren();
for(const [key,n] of Object.entries(items)){
if(key.startsWith('omit_')&&n!==null) ranks.push(n);
let row=body.insertRow();if(n!==null&&n<=5) row.className='low';
row.insertCell().textContent=key.replaceAll('_',' ');
row.insertCell().textContent=n??'—';
row.insertCell().textContent=n===null||base===null?'—':(n>base?'+':'')+(n-base);}
document.querySelector('#caption').textContent='Measured rank '+(base??'—')+
(ranks.length?'  ·  Leaving out one day at a time gives ranks '+Math.min(...ranks)+' to '+Math.max(...ranks):'');}
asset.onchange=direction.onchange=refresh;refresh()</script>"""
    )

    def render(f):
        return f.to_html(
            index=False, border=0, na_rep="—", float_format=lambda x: f"{x:.2f}"
        )

    cols = [k + "_score" for k in BANDS]
    counts = scores[cols].gt(0).sum().tolist()
    html += f"""<section><h2>Cell spread under comparable loads</h2>
<p>Of {len(scores)} enclosures, {scores.eligible.sum()} had at least 60 comparable readings.
The three screens flagged {counts[0]}, {counts[1]} and {counts[2]} enclosures respectively.
Scores show the percentage of comparable minutes in sustained runs. They cannot predict failures.</p>"""
    html += render(
        scores[scores.reference_score.gt(0)]
        .sort_values("reference_score", ascending=False)
        .reset_index()[[A, "samples", *cols]]
    )
    html += """</section><section><h2>First review in each category</h2>
<p>Priority combines severity, duration, reach, measured exposure and sample size.
Impact units vary by category. Never add these values together.</p>"""
    html += render(
        watch.groupby("category").head(1)[
            ["category", A, "minutes", "impact", "unit", "priority"]
        ]
    )
    html += """</section><p><a href="watchlist.csv">Full watchlist</a> ·
<a href="sensitivity_summary.csv">Scenario totals</a> · <a href="robustness_matrix.csv">All ranks</a> ·
<a href="anomaly_scores.csv">All cell spread scores</a></p></html>"""
    (out / "index.html").write_text(html, encoding="utf-8")
