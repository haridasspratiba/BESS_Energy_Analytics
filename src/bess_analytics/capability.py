"""Reported inverter capability and contiguous restrictions."""

import numpy as np

from .kpi_common import DAY, ID, KEY, T, events, save


def capability(out, p, mapping) -> None:
    """Summarize valid capability and observed recovery by PCS."""
    cap = p.pcs_capability
    p["zero"] = cap.eq(0)
    p["partial"] = cap.gt(0) & cap.lt(100)
    p["restriction"] = cap.lt(100)
    p["partial_pp"] = (100 - cap).where(p.partial)
    p["zero_or_partial_hours_pp"] = (100 - cap) / 60
    p["affected"] = p[ID].map(mapping.groupby("pcs_id").size()) * p.restriction
    p["affected"] = p.affected.where(cap.notna())
    for keys, label in [(KEY, "daily"), ([ID], "period")]:
        g = p.groupby(keys)
        r = g.agg(
            observed=(T, "size"),
            valid=("pcs_capability", "count"),
            mean_pct=("pcs_capability", "mean"),
            zero_minutes=("zero", "sum"),
            partial_minutes=("partial", "sum"),
            partial_mean_deficit_pp=("partial_pp", "mean"),
            restricted_minutes=("restriction", "sum"),
        )
        r["unknown_minutes"] = r.observed - r.valid
        r["deficit_pp_hours"] = g.zero_or_partial_hours_pp.sum(min_count=1)
        r["downstream_enclosure_minutes"] = g.affected.sum(min_count=1)
        r.loc[
            r.valid.eq(0), ["zero_minutes", "partial_minutes", "restricted_minutes"]
        ] = np.nan
        save(out, "pcs_capability_" + label, r.reset_index())
        if label == "daily":
            fleet = r.groupby(level=DAY).mean_pct.agg(["mean", "count"]).reset_index()
            fleet["minute_weighted_pct"] = fleet[DAY].map(
                p.groupby(DAY).pcs_capability.mean()
            )
            save(out, "fleet_capability", fleet)
    ev = events(p, p.restriction, cap.eq(100))
    ev["enclosures"] = ev.asset_id.map(mapping.groupby("pcs_id").size())
    ev["persistent_60m"] = ev.minutes.ge(60)
    save(out, "restrictions", ev)
    rec = ev.groupby(ID).agg(
        events=("start", "size"),
        minutes=("minutes", "sum"),
        longest=("minutes", "max"),
        recoveries=("recovered", "sum"),
        persistent=("persistent_60m", "sum"),
    )
    rec["observed_restricted_days"] = p[p.restriction].groupby(ID)[DAY].nunique()
    save(out, "restriction_recurrence", rec.reset_index())
