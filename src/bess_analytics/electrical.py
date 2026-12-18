"""Independent matched-minute checks for site wiring and polarity."""

from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from .preprocessing import prepare_bess_wide_measurements
from .quality import correlation


def sign_check(current, soc, siblings, adjacent):
    change = np.r_[np.nan, np.diff(soc)]
    valid = np.isfinite(current) & (np.abs(current) > 100)
    bounded = (soc >= 0) & (soc <= 100)
    paired = valid & np.r_[False, adjacent & bounded[1:] & bounded[:-1]] & (change != 0)
    peers = valid & np.isfinite(siblings) & (np.abs(siblings) > 100)
    return (
        paired,
        paired & (current * change > 0),
        peers,
        peers & (current * siblings < 0),
    )


def wiring_scores(currents, bus, valid):
    """Test every balanced partition. Score both buses on identical complete minutes."""
    names = sorted(currents)
    valid = valid & np.isfinite([*currents.values(), *bus]).all(axis=0)
    asymmetric = valid & (abs(bus[0] - bus[1]) >= 50)
    for group in combinations(names, len(names) // 2):
        other = [a for a in names if a not in group]
        residual = (
            abs(sum(currents[a] for a in group) - bus[0])
            + abs(sum(currents[a] for a in other) - bus[1])
        ) / 2
        yield {
            "input1": "|".join(group),
            "input2": "|".join(other),
            "paired": int(valid.sum()),
            "mae_a": residual[valid].mean() if valid.any() else np.nan,
            "asymmetric_pairs": int(asymmetric.sum()),
            "asymmetric_mae_a": residual[asymmetric].mean()
            if asymmetric.any()
            else np.nan,
        }


def energy(i, v):
    ok = np.isfinite(i) & np.isfinite(v) & (v > 0)
    p = i[ok] * v[ok] / 1000
    return {
        "minutes": len(p),
        "charge_mwh": np.maximum(-p, 0).sum() / 60000 if len(p) else np.nan,
        "discharge_mwh": np.maximum(p, 0).sum() / 60000 if len(p) else np.nan,
    }


def validate_site(raw, tables, output, site_file):
    out = Path(output)
    site = yaml.safe_load(Path(site_file).read_text(encoding="utf-8"))
    tags = tables["signal_dictionary"]
    mapping = tables["equipment_mapping"]
    x = {
        (r.asset_id, r.signal): raw[r.original_tag].to_numpy(float)
        for r in tags.itertuples()
    }
    normalized = prepare_bess_wide_measurements(
        raw, mapping=mapping, current_multipliers=site["current_multipliers"]
    )
    normalized.to_parquet(out / "normalized_measurements.parquet", index=False)
    adjacent = raw.Timestamp.diff().dt.total_seconds().to_numpy()[1:] == 60
    signs = normalized.groupby("enclosure_id").current_multiplier.first().to_dict()
    polar, wiring, scenarios, options, detail, volts, scale = [], [], [], [], [], [], []
    for pcs, group in mapping.groupby("pcs_id"):
        current = {b: x[b, "enclosure_current"] * signs[b] for b in group.enclosure_id}
        bus = [x[pcs, f"bus_{j}_current"] for j in (1, 2)]
        v = {j: x[pcs, f"dc_input_{j}_voltage"] for j in (1, 2)}
        active = (v[1] > 500) & (v[2] > 500) & np.isfinite(v[1] + v[2])
        partitions = pd.DataFrame(wiring_scores(current, bus, active))
        partitions["pcs"] = pcs
        chosen = "|".join(sorted(group.loc[group.candidate_input == 1, "enclosure_id"]))
        candidate = partitions[partitions.input1 == chosen].iloc[0]
        reverse = partitions[partitions.input1 == candidate.input2].iloc[0]
        best = partitions.sort_values("mae_a").iloc[0]
        asymmetric_best = partitions.sort_values("asymmetric_mae_a").iloc[0]
        options.append(partitions)
        row = {
            "pcs": pcs,
            "input1": chosen,
            "input2": candidate.input2,
            "paired": candidate.paired,
            "chosen_mae_a": candidate.mae_a,
            "reversed_mae_a": reverse.mae_a,
            "best_input1": best.input1,
            "best_mae_a": best.mae_a,
            "asymmetric_pairs": candidate.asymmetric_pairs,
            "asymmetric_mae_a": candidate.asymmetric_mae_a,
            "reversed_asymmetric_mae_a": reverse.asymmetric_mae_a,
            "best_asymmetric_input1": asymmetric_best.input1
            if candidate.asymmetric_pairs
            else None,
        }
        reasons = []
        if not candidate.paired or best.input1 != chosen:
            reasons.append("overall partition")
        if not candidate.asymmetric_pairs or asymmetric_best.input1 != chosen:
            reasons.append("asymmetric partition")
        command = x[pcs, "pcs_ac_setpoint"]
        ac = x[pcs, "pcs_ac_power"]
        use = np.isfinite(command + ac) & (abs(command) >= 10) & (abs(ac) >= 100)
        scale.append(
            {
                "pcs": pcs,
                "samples": use.sum(),
                "inferred_kw_per_percentage_point": np.median(ac[use] / command[use])
                if use.any()
                else np.nan,
            }
        )
        for j in (1, 2):
            members = group[group.candidate_input == j]
            cells = np.array(
                [
                    x[b, f"cell_voltage_{k}"]
                    for b in members.enclosure_id
                    for k in ("min", "max")
                ]
            )
            ok = active & ((cells > 1.5) & (cells < 4.5)).all(axis=0)
            mid = cells.mean(axis=0)
            own = correlation(mid[ok], v[j][ok])
            swapped = correlation(mid[ok], v[3 - j][ok])
            volts.append(
                {
                    "pcs": pcs,
                    "bus": j,
                    "paired": ok.sum(),
                    "own_r": own,
                    "swapped_r": swapped,
                }
            )
            if swapped > own + 0.05 or not np.isfinite(own):
                reasons.append(f"voltage {j}")
            for r in members.itertuples():
                b = r.enclosure_id
                orig, soc = x[b, "enclosure_current"], x[b, "enclosure_soc"]
                peers = np.mean(
                    [current[a] for a in members.enclosure_id if a != b], axis=0
                )
                paired, opposite, sibling, mismatch = sign_check(
                    orig, soc, peers, adjacent
                )
                polar.append(
                    {
                        "enclosure_id": b,
                        "pcs": pcs,
                        "multiplier": signs[b],
                        "pairs": paired.sum(),
                        "raw_reversal": opposite.sum(),
                        "sibling_pairs": sibling.sum(),
                        "raw_opposite_siblings": mismatch.sum(),
                        "normalized_soc_agreement": (
                            paired & (opposite == (signs[b] == -1))
                        ).sum(),
                        "normalized_sibling_agreement": (
                            sibling & (mismatch == (signs[b] == -1))
                        ).sum(),
                    }
                )
                if signs[b] == -1:
                    detail.append(
                        pd.DataFrame(
                            {
                                "timestamp": raw.Timestamp,
                                "enclosure_id": b,
                                "raw_current_a": orig,
                                "normalized_a": current[b],
                                "soc_pct": soc,
                                "change_pct_points": np.r_[np.nan, np.diff(soc)],
                                "sibling_a": peers,
                                "selected": paired,
                                "reversal": opposite,
                            }
                        )
                    )
                for name, i, voltage in [
                    ("primary", current[b], v[j]),
                    ("raw_sign", orig, v[j]),
                    ("alternate_voltage", current[b], v[3 - j]),
                ]:
                    scenarios.append(
                        dict(
                            pcs=pcs,
                            enclosure_id=b,
                            bus=j,
                            scenario=name,
                            **energy(i, voltage),
                        )
                    )
        row["review"] = ", ".join(reasons) or "none"
        wiring.append(row)
    w = pd.DataFrame(wiring).merge(
        tables["mapping_evidence"],
        left_on="pcs",
        right_on="pcs_id",
        validate="one_to_one",
    )
    w["soc_supports_lower_bcpc01"] = w.soc_pct_lower_to_1_mae < w.soc_pct_lower_to_2_mae
    results = {
        "wiring_validation": w,
        "polarity_validation": pd.DataFrame(polar),
        "mapping_alternatives": pd.concat(options),
        "energy_sensitivity": pd.DataFrame(scenarios),
        "voltage_validation": pd.DataFrame(volts),
        "setpoint_scaling": pd.DataFrame(scale),
    }
    if detail:
        results["polarity_evidence"] = pd.concat(detail)
    for name, frame in results.items():
        frame.to_csv(out / f"{name}.csv", index=False)
    boundaries(raw, x, mapping, normalized, out)
    assumptions = {
        "inferred": site["inferred"],
        "current_multipliers": site["current_multipliers"],
        "manufacturer_parameters": site["oem"],
        "voltage_swap_applied": False,
        "review_voltage": site["review"]["voltage_assignment"],
        "direction": "Positive normalized current discharges, negative charges",
        "eligibility": "Finite current and finite strictly positive mapped voltage",
        "energy_scenarios": "One minute per observed timestamp. Unknown energy stays null.",
        "setpoint": "Median measured AC kW per command percentage point under load. Response proxy only.",
        "asymmetric": "Both voltages above 500 V and absolute bus current difference >=50 A",
        "polarity": "Current magnitude >100 A at interval end and nonzero SOC change over one minute",
        "sibling": "Both subject and mean sibling current exceed 100 A in magnitude",
    }
    (out / "engineering_assumptions.yaml").write_text(
        yaml.safe_dump(assumptions), encoding="utf-8"
    )


def boundaries(raw, x, mapping, normalized, out):
    pcs = mapping.pcs_id.unique()
    ac = sum(x[p, "pcs_ac_power"] for p in pcs)
    dc = sum(x[p, f"dc_input_{j}_power"] for p in pcs for j in (1, 2))
    rows = []

    def compare(left, right, a, b, asset, interpretation):
        valid = np.isfinite(a) & np.isfinite(b)
        diff = a[valid] - b[valid]
        rows.append(
            {
                "asset": asset,
                "left": left,
                "right": right,
                "complete_pairs": len(diff),
                "mae_kw": abs(diff).mean() if len(diff) else np.nan,
                "bias_kw": diff.mean() if len(diff) else np.nan,
                "correlation": correlation(a[valid], b[valid]),
                "interpretation": interpretation,
            }
        )

    compare(
        "station_AC",
        "sum_PCS_AC",
        raw["BESS active power (kW) [BESS]"].to_numpy(),
        ac,
        "station",
        "Check tracking on matched timestamps. Meter placement and auxiliaries unknown.",
    )
    compare(
        "sum_PCS_AC",
        "sum_logged_DC",
        ac,
        dc,
        "station",
        "Different conversion boundaries. Do not infer efficiency from the difference.",
    )
    powers = normalized.pivot(
        index="timestamp", columns="enclosure_id", values="power_kw"
    ).reindex(raw.Timestamp)
    for (p, j), group in mapping.groupby(["pcs_id", "candidate_input"]):
        logged = x[p, f"dc_input_{j}_power"]
        v = x[p, f"dc_input_{j}_voltage"]
        bus = np.where(v > 0, v * x[p, f"bus_{j}_current"] / 1000, np.nan)
        batteries = powers[group.enclosure_id].to_numpy().sum(axis=1)
        for name, series in [("bus_VI", bus), ("sum_enclosure_VI", batteries)]:
            compare(
                name,
                "logged_DC",
                series,
                logged,
                group.dc_input_id.iloc[0],
                "Same input consistency check. Includes suspect logged values for diagnosis.",
            )
    pd.DataFrame(rows).to_csv(out / "boundary_dictionary.csv", index=False)
    units = []
    for name, unit, sample, criterion in [
        ("current", "A", normalized.current_a, "signed, configured polarity"),
        ("voltage", "V", normalized.voltage_v, "positive for energy"),
        ("power", "kW", normalized.power_kw, "A x V / 1000"),
        ("power", "MW", normalized.power_kw / 1000, "kW / 1000"),
        ("minute_energy", "kWh", normalized.power_kw / 60, "kW / 60"),
        ("minute_energy", "MWh", normalized.power_kw / 60000, "kWh / 1000"),
    ]:
        units.append(
            {
                "quantity": name,
                "unit": unit,
                "finite": np.isfinite(sample).sum(),
                "minimum": sample.min(),
                "maximum": sample.max(),
                "criterion": criterion,
                "violations": int((sample <= 0).sum()) if unit == "V" else None,
            }
        )
    for k in (
        "station_soc",
        "pcs_soc",
        "bcpc_soc",
        "enclosure_soc",
        "pcs_capability",
        "closed_strings",
        "pcs_ac_setpoint",
    ):
        samples = np.concatenate([v for (_, s), v in x.items() if s == k])
        samples = samples[np.isfinite(samples)]
        counts = k == "closed_strings"
        command = k == "pcs_ac_setpoint"
        bad = (
            ((samples < 0) | (samples != np.floor(samples)))
            if counts
            else (abs(samples) > 100 if command else (samples < 0) | (samples > 100))
        )
        units.append(
            {
                "quantity": k,
                "unit": "count" if counts else "%",
                "finite": len(samples),
                "minimum": samples.min(),
                "maximum": samples.max(),
                "violations": int(bad.sum()),
                "criterion": "nonnegative integer"
                if counts
                else "review magnitude >100 without clipping"
                if command
                else "0 to 100",
            }
        )
    pd.DataFrame(units).to_csv(out / "unit_validation.csv", index=False)
