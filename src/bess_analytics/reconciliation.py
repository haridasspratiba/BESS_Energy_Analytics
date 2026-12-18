"""Same-window meter comparisons and candidate cycles."""

import numpy as np
import pandas as pd

from .kpi_common import DAY, ID, KEY, MIN, T, modes, runs, save


def cycle(f):
    """SOC at t0 already reflects the interval ending there. Use (t0, t1]."""
    if f.empty:
        raise ValueError("Empty SOC window")
    a, soc = f.station_active_power.iloc[1:], f.station_soc
    complete = bool(
        len(a)
        and f[T].is_unique
        and f[T].diff().iloc[1:].eq(MIN).all()
        and np.isfinite(a).all()
        and soc.between(0, 100).all()
        and all(
            f[k].notna().all() and f[k].nunique() == 1
            for k in (ID, "boundary", "station_id")
            if k in f
        )
    )
    charged, discharged = (
        -a.clip(upper=0).sum(min_count=1) / 60000,
        a.clip(lower=0).sum(min_count=1) / 60000,
    )
    if not complete:
        charged = discharged = np.nan
    delta = soc.iloc[-1] - soc.iloc[0]
    swing = soc.max() - soc.iloc[0]
    eligible = (
        complete and abs(delta) <= 1 and swing >= 50 and charged > 0 and discharged > 0
    )
    return {
        "start": f[T].iloc[0],
        "end": f[T].iloc[-1],
        "minutes": len(a),
        "complete": complete,
        "start_soc": soc.iloc[0],
        "end_soc": soc.iloc[-1],
        "peak_soc": soc.max(),
        "swing_pp": swing,
        "delta_pp": delta,
        "charge_mwh": charged,
        "discharge_mwh": discharged,
        "mean_abs_mw": a.abs().mean() / 1000 if complete else np.nan,
        "matched": eligible,
        "observed_ratio_pct": 100 * discharged / charged if eligible else np.nan,
    }


def cycles(out, s, current):
    a = s.station_active_power
    state = pd.Series(modes(a, 20000), index=s.index)
    episodes = (
        s.assign(state=state)
        .groupby(runs(s, state))
        .agg(
            start=(T, "first"),
            end=(T, "last"),
            minutes=(T, "size"),
            mode=("state", "first"),
            mean_kw=("station_active_power", "mean"),
            first_soc=("station_soc", "first"),
            last_soc=("station_soc", "last"),
        )
    )
    save(out, "episodes", episodes)
    candidates = []
    for _, window in s.groupby(s[T].diff().ne(MIN).cumsum()):
        starts = episodes[
            (episodes["mode"] == "charge")
            & episodes.minutes.ge(120)
            & episodes.start.between(window[T].min(), window[T].max())
        ].start.tolist()
        for start, stop in zip(starts, starts[1:] + [window[T].max() + MIN]):
            # Rejoin earlier charge bursts interrupted by up to three quiet minutes.
            prior = episodes[
                (episodes.start >= window[T].min()) & (episodes.end < start)
            ]
            for row in prior.iloc[::-1].itertuples():
                if row.mode == "idle" and row.minutes <= 3:
                    continue
                if row.mode != "charge":
                    break
                start = row.start
            f = window[window[T].ge(start) & window[T].lt(stop)]
            discharge = f[f.station_active_power.gt(20000)]
            if discharge.empty:
                continue
            end = discharge[T].max()
            for extra in range(0, 361, 5):
                if end + extra * MIN < stop:
                    candidates.append(
                        dict(
                            window_type="extended" if extra else "candidate",
                            extra_minutes=extra,
                            **cycle(f[f[T] <= end + extra * MIN]),
                        )
                    )
    table = pd.DataFrame(candidates)
    save(out, "cycle_sensitivity", table)
    if not table.empty:
        save(out, "cycles", table[table.extra_minutes.eq(0)])
    idle = []
    for band in [100, 500, 1000, 5000]:
        f = s[a.abs().le(band)]
        idle.append(
            {
                "band_kw": band,
                "minutes": len(f),
                "mean_kw": f.station_active_power.mean(),
                "net_mwh": f.station_active_power.sum(min_count=1) / 60000,
                "median_abs_enclosure_a": current.reindex(f[T]).median(),
            }
        )
    save(out, "standby", pd.DataFrame(idle))


def residual(f, left, right, boundary, unit="kw", floor=100):
    x = f[[ID, T, DAY]].copy()
    x["mode"] = modes(right, floor)
    diff = left - right
    ratio = (left / right.where(right.abs() > floor)).where(diff.notna())
    x["delta"], x["absolute"], x["ratio"] = diff, diff.abs(), ratio
    x["relative_pct"] = (ratio - 1).abs() * 100
    x["large"] = x.relative_pct.gt(10)
    seq = runs(x, x["mode"] + x.large.astype(str))
    x["duration"] = x.groupby(seq)[T].transform("size").where(x.large, 0)
    g = x.groupby(KEY + ["mode"])
    r = g.agg(
        minutes=(T, "size"),
        pairs=("delta", "count"),
        mae=("absolute", "mean"),
        median_ratio=("ratio", "median"),
        median_abs_pct=("relative_pct", "median"),
        large_minutes=("large", "sum"),
        longest_run=("duration", "max"),
    )
    r["ratio_iqr"] = g.ratio.quantile(0.75) - g.ratio.quantile(0.25)
    r["signed_mwh"] = g.delta.sum(min_count=1) / 60000 if unit == "kw" else np.nan
    r["coverage_pct"] = 100 * r.pairs / r.minutes
    return r.reset_index().assign(boundary=boundary, unit=unit)


def meters(out, p, s, inputs, m):
    rows, frozen, sides = [], [], []
    n = m.groupby("pcs_id").size() / 2
    for j in (1, 2):
        key = f"dc_input_{j}_power"
        v, bus, logged = p[f"dc_input_{j}_voltage"], p[f"bus_{j}_current"], p[key]
        f = p[[ID, T, DAY]].copy()
        f[ID] += f"-BESS{j}"
        amps = pd.Series(
            inputs.reindex(pd.MultiIndex.from_frame(f[[ID, T]])).to_numpy(),
            index=p.index,
        )
        rows.extend(
            [
                residual(f, amps, bus, "enclosure_minus_bus", "A", 50),
                residual(
                    f, amps * v / 1000, bus * v / 1000, "enclosure_vi_minus_bus_vi"
                ),
                residual(f, bus * v / 1000, logged, "bus_vi_minus_logged_dc"),
            ]
        )
        suspect = p[key + "_flag"].eq("stopped_dc")
        raw = p["raw_" + key]
        seq = runs(f, raw)
        freeze = suspect | (
            raw.abs().gt(100) & raw.groupby(seq).transform("size").ge(15)
        )
        frozen.append(
            f[freeze].assign(
                raw_kw=raw[freeze],
                raw_mwh=raw[freeze] / 60000,
                stopped=suspect[freeze],
                ac_kw=p.pcs_ac_power[freeze],
            )
        )
        sides.append(
            pd.DataFrame(
                {
                    "voltage_v": v,
                    "amps_each": bus / p[ID].map(n),
                    "logged_kw_each": logged / p[ID].map(n),
                }
            )
        )
    delta = sides[0] - sides[1]
    delta["net_kwh_each"] = delta.logged_kw_each / 60
    g = delta.groupby([p[ID], p[DAY]])
    side = g.mean()
    side["net_kwh_each"] = g.net_kwh_each.sum(min_count=1)
    side["power_pairs"] = g.logged_kw_each.count()
    save(out, "input_1_minus_2", side.reset_index())
    rows.append(
        residual(
            p,
            p.pcs_ac_power,
            p.dc_input_1_power + p.dc_input_2_power,
            "pcs_ac_minus_dc",
        )
    )
    total = p.groupby(T).pcs_ac_power.sum(min_count=len(n))
    rows.append(
        residual(
            s,
            s[T].map(total),
            s.station_active_power,
            "sum_ac_minus_station",
            floor=1000,
        )
    )
    residuals = pd.concat(rows)
    save(out, "meter_residuals", residuals)
    review = residuals[residuals.pairs.ge(30) & residuals.median_ratio.notna()].copy()
    review["scale_review"] = (review.median_ratio - 1).abs().gt(
        0.02
    ) & review.ratio_iqr.lt(0.01)
    review["variable_review"] = review.ratio_iqr.ge(0.05) | review.large_minutes.gt(0)
    save(out, "meter_screen", review)
    save(out, "frozen_review", pd.concat(frozen))
