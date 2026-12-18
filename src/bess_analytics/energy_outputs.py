"""Aggregate only the enclosure grain, with explicit coverage and matched totals."""

import numpy as np

from .energy_calculations import status
from .peer_comparisons import EnergyPeers
from .rankings import ranked

ENERGY = ["charged_energy_kwh", "discharged_energy_kwh", "throughput_kwh"]
MINUTES = ["expected_minutes", "valid_minutes", "invalid_minutes", "unknown_minutes"]


def totals(frame, keys):
    result = frame.groupby(keys, as_index=False)[ENERGY + MINUTES].sum(min_count=1)
    result["coverage_pct"] = 100 * result.valid_minutes / result.expected_minutes
    result["quality_status"] = status(result)
    return result


def publish_energy(daily, minutes, mapping, folder, n):
    identities = mapping.set_index("enclosure_id", verify_integrity=True)
    for key in ["block_id", "dc_input_id"]:
        daily[key] = daily.enclosure_id.map(identities[key])
    if daily.block_id.isna().any() or len(daily) != len(mapping) * daily.date.nunique():
        raise ValueError("Incomplete enclosure and date grid")
    sizes = mapping.groupby("pcs_id").size()
    daily["enclosures_per_pcs"] = daily.inverter_id.map(sizes)
    period = totals(
        daily,
        [
            "enclosure_id",
            "inverter_id",
            "dc_input",
            "dc_input_id",
            "block_id",
            "enclosures_per_pcs",
        ],
    )
    overview = totals(daily, ["date"])
    rolled = {"daily_energy_overview": overview, "enclosure_period_summary": period}
    for name, key in [
        ("block", "block_id"),
        ("pcs", "inverter_id"),
        ("dc_input", "dc_input_id"),
    ]:
        rolled[f"daily_{name}_energy"] = totals(daily, ["date", key])
        rolled[f"period_{name}_energy"] = totals(daily, [key])
    rolled["period_energy"] = totals(daily.assign(period="observed"), ["period"])
    if not daily[MINUTES[1:]].sum(axis=1).eq(daily.expected_minutes).all():
        raise ValueError("Minute counts disagree")
    baseline = minutes.groupby("date")[
        ["charged_kwh", "discharged_kwh", "throughput_kwh"]
    ].sum(min_count=1)
    np.testing.assert_allclose(overview[ENERGY], baseline, rtol=1e-10, atol=1e-8)
    for name, data in rolled.items():
        np.testing.assert_allclose(
            data[ENERGY].sum(min_count=1),
            baseline.sum(min_count=1),
            rtol=1e-10,
            atol=1e-8,
        )
        data.to_csv(folder / f"{name}.csv", index=False)
    minutes.to_parquet(
        folder / "enclosure_minute_energy.parquet", index=False, compression="zstd"
    )
    peers = EnergyPeers(minutes, period)
    rankings = {}
    for label, metric in zip(["lowest_charged", "lowest_discharged"], ENERGY):
        rankings[label] = ranked(period, metric, n, peers)
        ranked(period, metric, n, peers, qualified=True).to_csv(
            folder / f"{label}_complete.csv", index=False
        )
        ranked(daily, metric, n, peers, daily=True).to_csv(
            folder / f"{label}_daily.csv", index=False
        )
    return rankings
