"""Observed rankings and peer comparisons."""

import pandas as pd


def ranked(frame, metric, n, peers, daily=False, qualified=False):
    """Rank measured totals first. Benchmark on the target's usable minutes only."""
    if qualified:
        frame = frame[frame.quality_status == "complete"]
    rows = frame.dropna(subset=[metric]).copy()
    rows["total_energy_kwh"] = rows[metric]
    rows = rows.sort_values([metric, "enclosure_id"])
    if daily:
        rows["rank"] = rows.groupby("date").cumcount() + 1
        rows = rows[rows["rank"] <= n].sort_values(["date", "rank"])
    else:
        rows = rows.head(n).copy()
        rows["rank"] = range(1, len(rows) + 1)
    sign = {"charged_energy_kwh": -1, "discharged_energy_kwh": 1}[metric]
    matched = [peers.compare(row, sign, qualified) for row in rows.itertuples()]
    rows[["peer_count", "peer_median_kwh"]] = pd.DataFrame(
        matched, index=rows.index, columns=["peer_count", "peer_median_kwh"]
    )
    rows["difference_from_peer_kwh"] = rows.total_energy_kwh - rows.peer_median_kwh
    rows["difference_from_peer_pct"] = (
        100
        * rows.difference_from_peer_kwh
        / rows.peer_median_kwh.where(rows.peer_median_kwh > 0)
    )
    columns = (["date"] if daily else []) + [
        "rank",
        "enclosure_id",
        "inverter_id",
        "dc_input",
        "total_energy_kwh",
        "coverage_pct",
        "quality_status",
        "valid_minutes",
        "invalid_minutes",
        "unknown_minutes",
        "expected_minutes",
        "enclosures_per_pcs",
        "peer_median_kwh",
        "difference_from_peer_kwh",
        "peer_count",
        "difference_from_peer_pct",
    ]
    return rows[columns]
