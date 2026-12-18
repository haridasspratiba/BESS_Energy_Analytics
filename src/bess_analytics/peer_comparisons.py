"""Comparisons over simultaneous readings. No interpolation or energy adjustments."""

import numpy as np
import pandas as pd


class EnergyPeers:
    """Index screened power once, then evaluate only selected ranking rows."""

    def __init__(self, minutes, period):
        table = minutes.pivot(
            index="timestamp", columns="enclosure_id", values="power_kw"
        )
        self.days = (table.index - np.timedelta64(60, "s")).normalize()
        self.power = table.to_numpy(dtype=float).T
        self.ids = table.columns
        meta = period.set_index("enclosure_id", verify_integrity=True).loc[self.ids]
        self.parents = meta.inverter_id.to_numpy()
        self.sizes = meta.enclosures_per_pcs.to_numpy()
        self.complete = meta.quality_status.eq("complete").to_numpy()

    def compare(self, row, sign, qualified):
        i = self.ids.get_loc(row.enclosure_id)
        use = np.isfinite(self.power[i])
        if hasattr(row, "date"):
            use &= self.days == pd.Timestamp(row.date)
        if use.sum() != row.valid_minutes or not use.any():
            raise ValueError("Ranking and usable minute counts disagree")
        cohort = (self.parents != self.parents[i]) & (self.sizes == self.sizes[i])
        if qualified:
            cohort &= self.complete
        # A valid zero or an opposite-direction minute still requires a reading.
        samples = self.power[np.ix_(cohort, use)]
        samples = samples[np.isfinite(samples).all(axis=1)]
        if not len(samples):
            return 0, np.nan
        totals = np.maximum(sign * samples, 0).sum(axis=1) / 60
        return len(samples), float(np.median(totals))


def inverter_matches(frame, sizes, target):
    """Return matched discharge minutes for a single PCS, across all recorded days."""
    names = sizes.index[(sizes == sizes[target]) & (sizes.index != target)]

    def wide(key):
        return frame.pivot(index="timestamp", columns="asset_id", values=key)

    kw = wide("pcs_ac_power")
    cmd = wide("pcs_ac_setpoint")
    soc = wide("pcs_soc")
    cap = wide("pcs_capability")
    valid = cap.eq(100) & np.isfinite(kw) & np.isfinite(cmd) & soc.ge(0) & soc.le(100)
    similar = (
        valid[names]
        & cmd[names].sub(cmd[target], axis=0).abs().le(5)
        & soc[names].sub(soc[target], axis=0).abs().le(5)
    )
    count = similar.sum(axis=1)
    eligible = valid[target] & cmd[target].ge(50) & count.ge(5)
    result = (
        pd.DataFrame(
            {
                "operating_day": wide("operating_day")[target],
                "asset_id": target,
                "command_pct": cmd[target],
                "soc_pct": soc[target],
                "pcs_capability": cap[target],
                "actual_kw": kw[target],
                "peers": count,
            }
        )
        .loc[eligible]
        .copy()
    )
    result["peer_kw"] = (
        kw.loc[eligible, names].where(similar.loc[eligible]).median(axis=1)
    )
    result["below_peer"] = result.actual_kw < result.peer_kw
    return result


def daily_matches(matches, days):
    """Keep days with no qualifying observations visible, with undefined medians."""
    daily = matches.groupby("operating_day").agg(
        matched_minutes=("actual_kw", "size"),
        below_peer_minutes=("below_peer", "sum"),
        actual_median_kw=("actual_kw", "median"),
        peer_median_kw=("peer_kw", "median"),
    )
    daily = daily.reindex(sorted(set(days)))
    daily["matched_minutes"] = daily.matched_minutes.fillna(0).astype(int)
    daily["below_peer_minutes"] = daily.below_peer_minutes.astype("Int64")
    daily["below_median_pct"] = 100 * (
        1
        - daily.actual_median_kw / daily.peer_median_kw.where(daily.peer_median_kw > 0)
    )
    return daily.reset_index()
