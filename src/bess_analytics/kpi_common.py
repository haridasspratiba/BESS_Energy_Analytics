"""Shared time, continuity and energy conventions for Gold tables."""

import numpy as np
import pandas as pd

DAY = "operating_day"
ID = "asset_id"
T = "timestamp"
KEY = [ID, DAY]
MIN = pd.Timedelta(minutes=1)


def save(out, name, frame):
    frame.to_csv(out / (name + ".csv"), index=False)


def runs(f, state):
    """Sorted by asset and time. Never join non-adjacent minutes."""
    return (
        f[ID].ne(f[ID].shift()) | f[T].diff().ne(MIN) | state.ne(state.shift())
    ).cumsum()


def events(f, state, recovery):
    ids = runs(f, state)
    end = f[T].shift(-1).sub(f[T]).eq(MIN) & f[ID].eq(f[ID].shift(-1))
    x = f[[ID, T, DAY]].assign(recovered=end & recovery.shift(-1, fill_value=False))
    return (
        x[state]
        .groupby(ids[state])
        .agg(
            asset_id=(ID, "first"),
            start=(T, "first"),
            end=(T, "last"),
            minutes=(T, "size"),
            days=(DAY, "nunique"),
            recovered=("recovered", "last"),
        )
    )


def modes(a, band):
    return np.select(
        [a.isna(), a < -band, a > band], ["unknown", "charge", "discharge"], "idle"
    )


def energy(f, power, keys, band):
    x = f[keys].copy()
    mode = modes(power, band)
    x["valid"] = power.notna()
    for label in ("charge", "discharge", "idle", "unknown"):
        x[label + "_minutes"] = mode == label
    for label, sign in (("charge", -1), ("discharge", 1)):
        x[label + "_mwh"] = (power * sign).clip(lower=0) / 60000
    group = x.groupby(keys, observed=True)
    result = group.sum(min_count=1)
    result["observed_minutes"] = group.size()
    result["coverage_pct"] = 100 * result.valid / result.observed_minutes
    result["throughput_mwh"] = result.charge_mwh + result.discharge_mwh
    result["net_mwh"] = result.discharge_mwh - result.charge_mwh
    result["kwh_per_valid_minute"] = (
        result.throughput_mwh * 1000 / result.valid.replace(0, np.nan)
    )
    for label, sign in (("charge", -1), ("discharge", 1)):
        g = (
            (power * sign)
            .where(mode == label)
            .groupby([x[k] for k in keys], observed=True)
        )
        result[label + "_mean_kw"] = g.mean()
        result[label + "_peak_kw"] = g.max()
    return result.reset_index()
