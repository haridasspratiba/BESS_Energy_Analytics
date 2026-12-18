"""State of charge, conditional voltage spread and current sharing."""

import numpy as np
import pandas as pd

from .kpi_common import DAY, ID, KEY, MIN, T, energy, events, modes, runs, save


def utilization(out, e, p, s, b, m, features):
    e["block"] = e[ID].map(m.set_index("enclosure_id").block_id)
    for key in ("dc_input_id", "pcs_id", "block"):
        sums = (
            e.groupby([key, DAY])[["charge_kwh", "discharge_kwh"]].sum(min_count=1)
            / 1000
        )
        sums.columns = ["charge_mwh", "discharge_mwh"]
        sums["valid"] = e.groupby([key, DAY]).power_kw.count()
        sums["expected"] = e.groupby([key, DAY]).size()
        for label, r in [
            ("daily", sums),
            ("period", sums.groupby(level=0).sum(min_count=1)),
        ]:
            r = r.copy()
            r["net_mwh"] = r.discharge_mwh - r.charge_mwh
            r["throughput_mwh"] = r.discharge_mwh + r.charge_mwh
            save(out, key + "_" + label, r.reset_index())
    for label, keys in [("daily", KEY), ("period", [ID])]:
        save(out, "station_" + label, energy(s, s.station_active_power, keys, 1000))
        r = energy(e, e.power_kw, keys, 5)
        r["pcs_size"] = r[ID].map(
            m.groupby("pcs_id").enclosure_id.transform("size").set_axis(m.enclosure_id)
        )
        g = r.groupby(["pcs_size"] + keys[1:]).kwh_per_valid_minute
        r["peer_median"] = g.transform("median")
        r["peer_percentile"] = g.rank(pct=True) * 100
        r["vs_peer_pct"] = (
            100 * r.kwh_per_valid_minute / r.peer_median.replace(0, np.nan)
        )
        if label == "daily":
            soc = pd.read_csv(features / "daily_soc.csv", parse_dates=[DAY])
            r = r.merge(soc.drop(columns="observed_minutes"), on=KEY, validate="1:1")
            r["mwh_per_swing_pp"] = r.throughput_mwh / r.soc_swing_pp.replace(0, np.nan)
        save(out, "enclosure_" + label, r)
    soc = e.enclosure_soc
    delta = e.soc_change_pp
    e["soc_gap"] = soc - e.groupby(["dc_input_id", T]).enclosure_soc.transform("median")
    x = e[KEY].assign(
        soc=soc,
        gap=e.soc_gap.abs(),
        jump=delta.abs().gt(5),
        opposite=(delta * e.enclosure_current > 0) & e.enclosure_current.abs().gt(100),
        idle_drop=(-delta).where(
            e.power_kw.abs().le(5) & e.power_kw.shift().abs().le(5)
        ),
        low_headroom=(soc.ge(90) & e.power_kw.lt(-5)),
        low_remaining=(soc.le(10) & e.power_kw.gt(5)),
        loaded_flat=delta.eq(0) & e.enclosure_current.abs().gt(100),
        aligned_ah=(e.enclosure_current / 60).where(delta.notna()),
    )
    g = x.groupby(KEY)
    r = g.agg(
        median=("soc", "median"),
        std=("soc", "std"),
        mean_abs_peer_gap=("gap", "mean"),
        largest_peer_gap=("gap", "max"),
        jumps=("jump", "sum"),
        opposite_minutes=("opposite", "sum"),
        high_charge_minutes=("low_headroom", "sum"),
        low_discharge_minutes=("low_remaining", "sum"),
        flat_loaded_minutes=("loaded_flat", "sum"),
        idle_pairs=("idle_drop", "count"),
    )
    r["idle_net_drop_pp"] = g.idle_drop.sum(min_count=1)
    r["signed_ah"] = g.aligned_ah.sum(min_count=1)
    r["p05"], r["p95"] = g.soc.quantile(0.05), g.soc.quantile(0.95)
    r["soc_change_pp"] = g.soc.last() - g.soc.first()
    r["net_mwh"] = e.groupby(KEY).power_kw.sum(min_count=1) / 60000
    r["direction_conflict"] = (
        r.net_mwh * r.soc_change_pp > 0
    ) & r.soc_change_pp.abs().gt(5)
    r["drift_review"] = (r.mean_abs_peer_gap > 10) | r.direction_conflict
    save(out, "soc_screen", r.reset_index())
    active = e["mode"].isin(["charge", "discharge"])
    seq = runs(e, e["mode"])
    swings = (
        e[active]
        .groupby(seq[active])
        .agg(
            asset_id=(ID, "first"),
            start=(T, "first"),
            end=(T, "last"),
            direction=("mode", "first"),
            minutes=(T, "size"),
            soc_minutes=("enclosure_soc", "count"),
            first=("enclosure_soc", "first"),
            last=("enclosure_soc", "last"),
            net_kwh=("power_kw", "sum"),
        )
    )
    swings["net_kwh"] /= 60
    swings["excursion"] = (swings["last"] - swings["first"]).abs().ge(
        10
    ) & swings.minutes.eq(swings.soc_minutes)
    save(out, "soc_episodes", swings)
    save(
        out,
        "soc_excursions",
        swings.groupby([ID, "direction"]).excursion.sum().reset_index(),
    )
    hierarchy = pd.DataFrame({"station": s.set_index(T).station_soc})
    for name, frame in [("pcs", p), ("bcpc", b), ("enclosure", e)]:
        g = frame.groupby(T)[name + "_soc"]
        hierarchy[name] = g.mean()
        hierarchy[name + "_count"] = g.count()
        hierarchy[name + "_std"] = g.std()
        hierarchy[name + "_minus_station"] = hierarchy[name] - hierarchy.station
    save(out, "soc_hierarchy", hierarchy.reset_index())


def cells(out, e):
    mv = e.cell_spread_v * 1000
    suitable = e.enclosure_current.abs().gt(100) & e.enclosure_soc.between(20, 80)
    stats = pd.DataFrame(
        {ID: e[ID], "mv": mv, "filtered": mv.where(suitable), DAY: e[DAY]}
    )
    stats["direction"] = modes(e.enclosure_current, 0)
    by_direction = stats.groupby([ID, "direction"])
    save(
        out,
        "spread_by_direction",
        pd.DataFrame(
            {
                "conditional_minutes": by_direction.filtered.count(),
                "conditional_p95_mv": by_direction.filtered.quantile(0.95),
                "p95_mv": by_direction.mv.quantile(0.95),
            }
        ).reset_index(),
    )
    g = stats.groupby(ID)
    r = g.agg(
        minutes=("mv", "count"),
        median_mv=("mv", "median"),
        max_mv=("mv", "max"),
        conditional_minutes=("filtered", "count"),
    )
    r["p95_mv"] = g.mv.quantile(0.95)
    r["conditional_p95_mv"] = g.filtered.quantile(0.95)
    for key in ["p95_mv", "conditional_p95_mv"]:
        r[key + "_rank"] = r[key].rank(ascending=False, method="min")
    r["over_40mv_minutes"] = mv.gt(40).groupby(e[ID]).sum()
    r["longest_over_40mv"] = (
        events(e, mv.gt(40), mv.le(40))
        .groupby(ID)
        .minutes.max()
        .reindex(r.index, fill_value=0)
    )
    high = stats[stats.filtered.gt(40)].groupby(ID)
    r["conditional_high_days"] = high[DAY].nunique().reindex(r.index, fill_value=0)
    keys = [ID, "mode", "soc_band", "current_band"]
    bands = e[keys].assign(mv=mv).groupby(keys, observed=True).mv
    summary = bands.agg(["count", "median"])
    summary["p95_mv"] = bands.quantile(0.95)
    save(out, "spread_conditions", summary.reset_index())
    z = e.loc[
        suitable,
        [ID, "mode", "enclosures_per_pcs", "enclosure_soc", "enclosure_current"],
    ].copy()
    z["soc_bin"] = z.enclosure_soc // 10
    z["amps_bin"] = z.enclosure_current.abs() // 50
    z["mv"] = mv[suitable]
    cohort = ["mode", "enclosures_per_pcs", "soc_bin", "amps_bin"]
    asset = z.groupby(cohort + [ID], observed=True).mv.median().reset_index()
    asset["reference"] = asset.mv.where(asset[ID].map(r.conditional_p95_mv).le(40))
    peers = asset.groupby(cohort, observed=True).reference
    asset["peer_median"] = peers.transform("median")
    asset["peer_count"] = peers.transform("count")
    asset["dev"] = (asset.reference - asset.peer_median).abs()
    asset["mad"] = asset.groupby(cohort, observed=True).dev.transform("median")
    asset["watch"] = (asset.peer_count >= 5) & (
        asset.mv > asset.peer_median + np.maximum(5, 4 * asset.mad)
    )
    r["watch_bins"] = asset.groupby(ID).watch.sum()
    save(out, "cell_peers", asset)
    save(
        out,
        "cell_watchlist",
        r.sort_values("conditional_p95_mv", ascending=False).reset_index(),
    )


def sharing(out, e, b, p, m):
    keys = ["dc_input_id", T]
    g = e.groupby(keys)
    total = g.enclosure_current.transform("sum")
    consistent = (
        ((total * e.enclosure_current >= 0) & e.enclosure_current.notna())
        .groupby([e[k] for k in keys])
        .transform("all")
    )
    valid = consistent & e.share_eligible
    inputs = g.enclosure_current.sum(min_count=1).where(
        g.enclosure_current.count().eq(g.size())
    )
    inv = m.drop_duplicates("bcpc_id").set_index("bcpc_id").dc_input_id
    b["dc_input_id"] = b[ID].map(inv)
    b["amps"] = inputs.reindex(pd.MultiIndex.from_frame(b[keys])).to_numpy()
    b["loaded"] = b.amps.abs().ge(50) & b.strings_eligible
    b["deficit_load"] = b.loaded & b.string_deficit.gt(0)
    b["transition"] = (
        b.closed_strings.diff().abs().gt(0)
        & b[ID].eq(b[ID].shift())
        & b[T].diff().eq(MIN)
    )
    r = b.groupby(KEY).agg(
        nominal=("nominal_strings", "first"),
        max_closed=("closed_strings", "max"),
        mean_closed=("closed_strings", "mean"),
        fraction=("fraction_connected", "mean"),
        loaded=("loaded", "sum"),
        deficit_under_load=("deficit_load", "sum"),
        transitions=("transition", "sum"),
    )
    r["observed_nominal"] = r.max_closed.eq(r.nominal)
    r["connected_pct"] = 100 * r.fraction
    save(out, "strings_daily", r.reset_index())
    ev = events(b, b.string_deficit.gt(0), b.string_deficit.eq(0))
    ev["events_per_controller"] = ev.groupby(ID).minutes.transform("size")
    save(out, "string_events", ev)
    x = e.loc[
        valid,
        [
            ID,
            DAY,
            T,
            "pcs_id",
            "bcpc_id",
            "dc_input_id",
            "current_share",
            "equal_peer_share",
            "share_deviation",
            "soc_gap",
            "cell_spread_v",
        ],
    ].copy()
    x["direction"] = modes(total[valid], 0)
    x["closed"] = (
        b.set_index([ID, T])
        .closed_strings.reindex(pd.MultiIndex.from_frame(x[["bcpc_id", T]]))
        .to_numpy()
    )
    x["cap"] = (
        p.set_index([ID, T])
        .pcs_capability.reindex(pd.MultiIndex.from_frame(x[["pcs_id", T]]))
        .to_numpy()
    )
    x["parent"] = np.select(
        [x.cap.isna(), x.cap.lt(100)], ["unknown", "restricted"], "full"
    )
    x["large"] = x.share_deviation.abs().gt(0.1)
    x["full_strings"] = x.closed.eq(
        x.bcpc_id.map(m.groupby("bcpc_id").inferred_strings_bcpc.first())
    )
    x["deviation_pp"] = 100 * x.share_deviation
    x["participation"] = np.select(
        [
            x.closed.isna(),
            x.full_strings,
            x.closed.lt(
                x.bcpc_id.map(m.groupby("bcpc_id").inferred_strings_bcpc.first())
            ),
        ],
        ["unknown", "full", "reduced"],
        "above inferred",
    )
    save(
        out,
        "sharing_by_strings",
        x.groupby([ID, "bcpc_id", "direction", "participation", "closed"], dropna=False)
        .deviation_pp.agg(["count", "mean", "median"])
        .reset_index()
        .rename(
            columns={
                "count": "minutes",
                "mean": "mean_deviation_pp",
                "median": "median_deviation_pp",
            }
        ),
    )
    x["expected_string_share"] = x.equal_peer_share.where(x.full_strings)
    x["episode"] = runs(x, x.direction + x.large.astype(str))
    x["duration"] = x.groupby("episode")[T].transform("size").where(x.large, 0)
    save(
        out,
        "sharing",
        x.groupby(KEY + ["direction", "parent", "closed"], dropna=False)
        .agg(
            minutes=(T, "size"),
            mean_share=("current_share", "mean"),
            equal=("equal_peer_share", "first"),
            string_reference=("expected_string_share", "mean"),
            mean_deviation=("share_deviation", "mean"),
            mean_deviation_pp=("deviation_pp", "mean"),
            large_minutes=("large", "sum"),
            longest=("duration", "max"),
            mean_gap_pp=("soc_gap", "mean"),
            mean_spread_v=("cell_spread_v", "mean"),
        )
        .reset_index(),
    )
    return inputs
