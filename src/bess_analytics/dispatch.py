"""Command tracking and time-lag sensitivity."""

import numpy as np
import pandas as pd

from .kpi_common import DAY, ID, KEY, MIN, T, events, modes, save


def tracking(f, keys, threshold):
    c, a = f.command, f.actual
    ok = c.abs().gt(threshold) & a.notna()
    d = a * np.sign(c)
    err = (a - c).abs()
    x = f.loc[ok, keys].copy()
    x["err"] = err[ok]
    x["sq"] = err[ok] ** 2
    x["directed"] = d[ok]
    x["requested"] = c.abs()[ok]
    x["short"] = (c.abs() - d)[ok].clip(lower=0) / 60000
    x["reverse"] = d[ok] < 0
    x["small_reverse"] = (d[ok] < 0) & (a[ok].abs() <= 1000)
    g = x.groupby(keys, observed=True)
    r = g.agg(
        minutes=("err", "size"),
        mae_kw=("err", "mean"),
        median_abs_kw=("err", "median"),
        mse=("sq", "mean"),
        shortfall_mwh=("short", "sum"),
        opposite=("reverse", "sum"),
        opposite_within_1mw=("small_reverse", "sum"),
    )
    r["rmse_kw"] = np.sqrt(r.pop("mse"))
    r["delivery_pct"] = 100 * g.directed.sum() / g.requested.sum()
    r["mae_mw"] = r.mae_kw / 1000
    r["request_mwh"] = g.requested.sum() / 60000
    r["directed_mwh"] = g.directed.sum() / 60000
    return r.reset_index()


def dispatch(out, p, s) -> None:
    """Compare matched station and inverter commands."""
    s["actual"], s["command"] = s.station_active_power, s.external_setpoint
    s["direction"] = modes(s.command, 0)
    s["soc"] = np.select(
        [s.station_soc.isna(), s.station_soc.le(10), s.station_soc.ge(90)],
        ["unknown", "low", "high"],
        "middle",
    )
    s["cap"] = s[T].map(p.groupby(T).pcs_capability.mean())
    s["cap_band"] = pd.cut(s.cap, [0, 85, 95, 100], include_lowest=True)
    limits = [k for k in p if k.startswith("module_") and k.endswith("_limit")]
    s["zero_limit_pcs"] = s[T].map(p[limits].eq(0).any(axis=1).groupby(p[T]).sum())
    s["unknown_limit_pcs"] = s[T].map(p[limits].isna().any(axis=1).groupby(p[T]).sum())
    s["ramp"] = s.request_ramp_kw_per_min.abs().gt(10000)
    s["abs_error_kw"] = s.tracking_error_kw.abs()
    s["reverse"] = (s.actual * s.command < 0) & s.command.abs().gt(20000)
    s["near_zero"] = s.actual.abs().le(1000) & s.command.abs().gt(20000)
    s["deficit"] = (s.command.abs() - s.actual * np.sign(s.command)).gt(
        5000
    ) & s.command.abs().gt(20000)
    s["mismatch"] = s.abs_error_kw.gt(5000) & s.command.abs().gt(20000)
    save(out, "station_tracking_minutes", s)
    save(out, "dispatch_period", tracking(s, ["direction"], 20000))
    save(out, "station_all_matched", tracking(s, [DAY], -1))
    for keys, name in [
        ([DAY], "daily"),
        ([DAY, "direction"], "direction"),
        (
            [
                "direction",
                "soc",
                "cap_band",
                "zero_limit_pcs",
                "unknown_limit_pcs",
                "ramp",
            ],
            "conditions",
        ),
    ]:
        save(out, "dispatch_" + name, tracking(s, keys, 20000))
    for name in ["deficit", "mismatch", "reverse", "near_zero"]:
        e = events(s, s[name], ~s[name] & s.tracking_eligible)
        e["sustained"] = e.minutes.ge(5)
        save(out, "dispatch_" + name, e)
    lagged = []
    for lag in range(-3, 4):
        actual = s.set_index(T).actual.reindex(s[T] + lag * MIN).to_numpy()
        lagged.append(
            tracking(s.assign(actual=actual), [DAY], 20000).assign(actual_lag_min=lag)
        )
    save(out, "dispatch_lag", pd.concat(lagged))
    save(
        out,
        "dispatch_ramp_sensitivity",
        pd.concat(
            [
                tracking(
                    s[
                        s.request_ramp_kw_per_min.abs().rolling(k + 1).max().le(10000)
                        & s[T].diff(k + 1).eq((k + 1) * MIN)
                    ],
                    [DAY],
                    20000,
                ).assign(grace_minutes=k)
                for k in range(3)
            ]
        ),
    )
    c, a = p.pcs_ac_setpoint, p.pcs_ac_power
    ratio = (a / c.where(c.abs().ge(10))).where(a.abs().ge(100))
    scale = ratio.groupby(p[ID]).median()
    save(out, "pcs_scale", scale.rename("inferred_kw_per_pp").reset_index())
    local = p[KEY].assign(actual=a, command=c * p[ID].map(scale), direction=modes(c, 0))
    save(out, "local_tracking", tracking(local, KEY + ["direction"], 0))
    save(
        out,
        "local_lag",
        pd.concat(
            [
                tracking(
                    local.assign(
                        actual=a.shift(-k).where(
                            p[T].shift(-k).sub(p[T]).eq(k * MIN)
                            & p[ID].eq(p[ID].shift(-k))
                        )
                    ),
                    [ID],
                    0,
                ).assign(actual_lag_min=k)
                for k in range(-2, 3)
            ]
        ),
    )
