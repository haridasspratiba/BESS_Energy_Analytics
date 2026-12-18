"""Engineering screening only. Input arrays are read-only by convention."""

from pathlib import Path

import numpy as np
import pandas as pd

from .coverage import gap_runs
from .profiling import classify
from .timing import POWER, lag_scan


def cell_flags(lo, hi):
    pair = np.isfinite(lo) & np.isfinite(hi)
    return {
        "cell_order": pair & (lo > hi),
        "cell_zero": pair & (((lo == 0) & (hi > 0)) | ((hi == 0) & (lo > 0))),
        "cell_code": np.isclose(lo, 65.535, atol=0.00001, rtol=0)
        | np.isclose(hi, 65.535, atol=0.00001, rtol=0),
    }


def direction(i, soc, adjacent):
    valid = (
        np.isfinite(i) & np.isfinite(soc) & (abs(i) >= 100) & (soc >= 0) & (soc <= 100)
    )
    eligible = adjacent & valid[1:] & valid[:-1] & (np.sign(i[1:]) == np.sign(i[:-1]))
    change = np.diff(soc)
    eligible &= abs(change) >= 0.05
    return np.r_[False, eligible], np.r_[False, eligible & (change * i[1:] > 0)]


def deadband(i, v, width):
    good = np.isfinite(i) & np.isfinite(v) & (v > 0)
    p = np.where(good, np.where(abs(i) <= width, 0, i) * v / 1000, np.nan)
    return p


def audit(raw, tables, output, idle_kw=1000):
    out = Path(output)
    out.mkdir(exist_ok=True, parents=True)
    mapping = tables["equipment_mapping"]
    tags = tables["signal_dictionary"]
    x = {
        (r.asset_id, r.signal): raw[r.original_tag].to_numpy(float)
        for r in tags.itertuples()
    }
    clock = raw.Timestamp
    adjacent = clock.diff().dt.total_seconds().to_numpy()[1:] == 60
    mode = classify(raw[POWER].to_numpy(float), idle_kw)
    events, summary, points = [], {}, []
    directions, scales, limits, contexts, alternatives = [], [], [], [], []

    def flag(
        asset,
        key,
        rule,
        mask,
        severity,
        evidence,
        impact,
        action,
        treatment="review",
        confidence="screen",
        related=None,
    ):
        val = x[asset, key]
        if related is None:
            related = {}
        hits = np.flatnonzero(mask)
        counts = summary.setdefault(rule, [0, 0, set()])
        if not len(hits):
            return
        counts[0] += len(hits)
        counts[2].add(asset)
        ids = np.zeros(len(mask), int)
        for start, end in gap_runs(mask, adjacent):
            counts[1] += 1
            eid = len(events) + 1
            ids[start : end + 1] = eid
            window = val[start : end + 1]
            events.append(
                {
                    "event_id": eid,
                    "asset": asset,
                    "signal": key,
                    "rule": rule,
                    "severity": severity,
                    "start": clock.iloc[start],
                    "end": clock.iloc[end],
                    "duration_minutes": len(window),
                    "count": len(window),
                    "original_value": val[start],
                    "minimum": window.min(),
                    "maximum": window.max(),
                    "evidence": evidence,
                    "treatment": treatment,
                    "kpi_impact": impact,
                    "confidence": confidence,
                    "recommended_check": action,
                }
            )
        detail = pd.DataFrame(
            {
                "event_id": ids[hits],
                "timestamp": clock.iloc[hits].to_numpy(),
                "original_value": val[hits],
                "station_mode": mode[hits],
                "source_file": raw._source_file.to_numpy()[hits],
                "source_row": raw._source_row.to_numpy()[hits],
            }
        )
        for name, values in related.items():
            detail[name] = values[hits]
        points.append(detail)

    constants = []
    idle_evidence = []
    for (asset, key), val in x.items():
        finite = np.isfinite(val)
        if finite.any() and np.ptp(val[finite]) == 0:
            constants.append(
                {
                    "asset": asset,
                    "signal": key,
                    "observed": finite.sum(),
                    "value": val[finite][0],
                    "kind": "status or limit"
                    if key == "closed_strings" or key.endswith("_limit")
                    else "review",
                }
            )
        flag(
            asset,
            key,
            "infinite",
            np.isinf(val),
            "high",
            "Infinite numeric value",
            "Dependent calculations",
            "Check parser and register type",
            "exclude affected value",
            "direct",
        )
        if key.endswith("_soc") or key == "pcs_capability":
            flag(
                asset,
                key,
                "percent_bounds",
                finite & ((val < 0) | (val > 100)),
                "high",
                "Outside 0 to 100 percent",
                "Utilization or availability",
                "Verify signal scaling",
                "exclude affected value",
                "direct",
            )
        if key.startswith("cell_voltage"):
            flag(
                asset,
                key,
                "cell_range",
                finite & (val != 0) & ((val < 1.5) | (val > 4.5)),
                "review",
                "Outside provisional 1.5 to 4.5 V screen",
                "Cell spread",
                "Check cell chemistry and OEM range",
            )
        if key.startswith("module_"):
            flag(
                asset,
                key,
                "current_limit",
                finite & ((val < 0) | (val > 2500)),
                "review",
                "Outside provisional 0 to 2500 A",
                "Restriction analysis",
                "Check module limits",
            )
            flag(
                asset,
                key,
                "limit_code",
                val == 65535,
                "high",
                "Possible unsigned 0xFFFF code",
                "Charge or discharge limit",
                "Verify register decoding and quality bits",
                "hold limit from capacity estimates",
            )
        if key.startswith("available_"):
            v = val[finite]
            bounded = bool(len(v) and v.min() >= 0 and v.max() <= 100)
            limits.append(
                {
                    "asset": asset,
                    "signal": key,
                    "samples": len(v),
                    "minimum": v.min() if len(v) else None,
                    "maximum": v.max() if len(v) else None,
                    "bounded_0_100": bounded,
                }
            )
            flag(
                asset,
                key,
                "negative_available",
                finite & (val < 0),
                "review",
                "Negative reported availability",
                "Availability",
                "Verify units and direction",
            )
        if key == "pcs_ac_setpoint":
            flag(
                asset,
                key,
                "setpoint_scale",
                finite & (abs(val) > 100),
                "review",
                "Absolute local setpoint exceeds 100%",
                "Dispatch tracking",
                "Verify reference rating and controller scaling",
                "retain without clipping",
                "direct",
            )
        if key == "closed_strings":
            nominal = mapping.loc[
                mapping.bcpc_id == asset, "inferred_strings_bcpc"
            ].iloc[0]
            flag(
                asset,
                key,
                "string_domain",
                finite & ((val < 0) | (val != np.rint(val))),
                "high",
                "Negative or fractional strings",
                "Connected capacity",
                "Verify register type",
            )
            flag(
                asset,
                key,
                "strings_above",
                finite & (val > nominal),
                "review",
                f"Above inferred {nominal} strings",
                "Connected capacity",
                "Confirm installed count",
            )
            flag(
                asset,
                key,
                "strings_below",
                finite & (val < nominal),
                "context",
                f"Below inferred {nominal} strings",
                "Connected capacity",
                "Review contactor history",
                "retain possible restriction",
            )
        if key.startswith(("dc_input_", "bus_")) or key in (
            "enclosure_current",
            "pcs_ac_power",
        ):
            equal = adjacent & finite[1:] & finite[:-1] & (val[1:] == val[:-1])
            stable = np.zeros(len(val), bool)
            boundaries = np.r_[0, np.flatnonzero(~equal) + 1, len(val)]
            for a in np.flatnonzero(np.diff(boundaries) >= 60):
                stable[boundaries[a] : boundaries[a + 1]] = True
            stable &= finite & (val != 0)
            flag(
                asset,
                key,
                "flat_dynamic",
                stable,
                "review",
                "Nonzero exact repeat for >=60 minutes",
                "Power or current reliability",
                "Compare with load and adjacent sensors",
            )
            delta = np.abs(val[1:] - val[:-1])
            pairs = adjacent & finite[1:] & finite[:-1]
            if pairs.any():
                threshold = 3 * np.percentile(delta[pairs], 99)
                flag(
                    asset,
                    key,
                    "step_change",
                    np.r_[False, pairs & (delta > threshold)],
                    "context",
                    f"Absolute one-minute change exceeds {threshold:.6g} (3 x P99)",
                    "Trend interpretation",
                    "Compare switching, setpoint and logger history",
                    "retain transition",
                    related={"previous_value": np.r_[np.nan, val[:-1]]},
                )
        if (~finite).any():
            flag(
                asset,
                key,
                "missing_run",
                ~finite,
                "context",
                "Missing or nonfinite reading",
                "Coverage",
                "Check collection status before and after gap",
                "leave unknown",
                "direct",
                {
                    "previous_value": np.r_[
                        np.nan, np.where(adjacent, val[:-1], np.nan)
                    ],
                    "next_value": np.r_[np.where(adjacent, val[1:], np.nan), np.nan],
                },
            )

    for bat in mapping.enclosure_id:
        lo, hi = x[bat, "cell_voltage_min"], x[bat, "cell_voltage_max"]
        for rule, mask in cell_flags(lo, hi).items():
            message = {
                "cell_order": "Minimum exceeds maximum",
                "cell_zero": "One zero with positive peer",
                "cell_code": "Possible scaled 0xFFFF value near 65.535 V",
            }[rule]
            if rule in ("cell_zero", "cell_code"):
                high_flag = (
                    (hi == 0)
                    if rule == "cell_zero"
                    else np.isclose(hi, 65.535, atol=0.00001, rtol=0)
                )
                flag(
                    bat,
                    "cell_voltage_max",
                    rule,
                    mask & high_flag,
                    "high",
                    message,
                    "Cell imbalance",
                    "Compare paired extrema and raw register codes",
                    "hold pair from spread",
                    "screen" if rule == "cell_code" else "direct",
                    {"cell_min_v": lo},
                )
                mask &= ~high_flag
            flag(
                bat,
                "cell_voltage_min",
                rule,
                mask,
                "high",
                message,
                "Cell imbalance",
                "Compare paired extrema and raw register codes",
                "hold pair from spread",
                "screen" if rule == "cell_code" else "direct",
                {"cell_max_v": hi},
            )
        i, soc = x[bat, "enclosure_current"], x[bat, "enclosure_soc"]
        ok, wrong = direction(i, soc, adjacent)
        directions.append(
            {
                "asset": bat,
                "paired": ok.sum(),
                "contrary": wrong.sum(),
                "contrary_pct": 100 * wrong.sum() / ok.sum() if ok.any() else np.nan,
            }
        )
        flag(
            bat,
            "enclosure_current",
            "soc_direction",
            wrong,
            "review",
            "Sustained current and SOC change have same sign",
            "Charge/discharge direction",
            "Compare sibling currents and sensor orientation",
            "retain raw sign",
            related={"soc_pct": soc, "previous_soc_pct": np.r_[np.nan, soc[:-1]]},
        )

    for pcs, group in mapping.groupby("pcs_id"):
        ac, cap = x[pcs, "pcs_ac_power"], x[pcs, "pcs_capability"]
        stopped = (abs(ac) <= 5) & (cap == 0)
        loaded = abs(ac) >= 100
        for j in (1, 2):
            key = f"dc_input_{j}_power"
            p, v, i = (
                x[pcs, key],
                x[pcs, f"dc_input_{j}_voltage"],
                x[pcs, f"bus_{j}_current"],
            )
            alt = x[pcs, f"dc_input_{3 - j}_voltage"]
            vi = v * i / 1000
            context = {
                "voltage_v": v,
                "bus_current_a": i,
                "ac_kw": ac,
                "capability_pct": cap,
                "vi_kw": vi,
            }
            for rule, mask in [("negative_voltage", v < 0), ("zero_voltage", v == 0)]:
                flag(
                    pcs,
                    f"dc_input_{j}_voltage",
                    rule,
                    mask,
                    "review",
                    "Nonpositive voltage in raw export",
                    "Enclosure energy",
                    "Check shutdown state and voltage measurement",
                    "exclude from energy only",
                    "direct",
                    context,
                )
            flag(
                pcs,
                key,
                "stopped_dc",
                stopped & (v >= 0) & (v < 100) & (abs(p) > 100),
                "high",
                "Large logged DC power despite low voltage, near-zero AC and zero capability",
                "Logged DC energy",
                "Compare event logs and register refresh times",
                "hold logged DC from reconciliation",
                related=context,
            )
            flag(
                pcs,
                f"bus_{j}_current",
                "stopped_current",
                stopped & (v >= 0) & (v < 100) & (abs(i) > 100),
                "high",
                "Large bus current with low voltage and zero capability",
                "Bus power",
                "Check current sensor and register refresh",
                related=context,
            )
            flag(
                pcs,
                key,
                "vi_residual",
                np.isfinite(p + vi) & (abs(p - vi) > np.maximum(100, 0.1 * abs(p))),
                "review",
                "DC mismatch exceeds both 100 kW and 10% of logged magnitude",
                "Meter reconciliation",
                "Verify timing, scaling and voltage labels",
                related=context,
            )
            flag(
                pcs,
                key,
                "dc_sign",
                (abs(p) >= 100) & (abs(vi) >= 100) & (p * vi < 0),
                "review",
                "Opposite DC power directions under load",
                "Meter reconciliation",
                "Check input association and polarity",
                related=context,
            )
            contexts.append(
                {
                    "pcs": pcs,
                    "bus": j,
                    "loaded_minutes": loaded.sum(),
                    "stopped_proxy_minutes": stopped.sum(),
                    "loaded_nonpositive_voltage": (loaded & (v <= 0)).sum(),
                    "stopped_nonpositive_voltage": (stopped & (v <= 0)).sum(),
                    "zero_current_loaded": (loaded & (abs(i) <= 1)).sum(),
                    "small_positive_voltage": ((v > 0) & (v < 100)).sum(),
                }
            )
            bats = group.loc[group.candidate_input == j, "enclosure_id"]
            current = sum(x[b, "enclosure_current"] for b in bats)
            estimated = current * v / 1000
            idle = (mode == "idle") & np.isfinite(current + i + v) & (v > 0)
            for state, which in [
                ("near_zero_bus", abs(i) <= 1),
                ("other_bus", abs(i) > 1),
            ]:
                keep = idle & which
                idle_evidence.append(
                    {
                        "pcs": pcs,
                        "bus": j,
                        "state": state,
                        "minutes": keep.sum(),
                        "median_per_battery_a": np.median(current[keep] / len(bats))
                        if keep.any()
                        else np.nan,
                        "median_bus_a": np.median(i[keep]) if keep.any() else np.nan,
                        "median_residual_a": np.median(
                            (current[keep] - i[keep]) / len(bats)
                        )
                        if keep.any()
                        else np.nan,
                    }
                )
            mismatch = (
                np.isfinite(estimated + p)
                & (v > 0)
                & (abs(p) >= 100)
                & (abs(estimated) >= 100)
            )
            flag(
                pcs,
                key,
                "enclosure_residual",
                mismatch & (abs(estimated - p) > 0.1 * abs(p)),
                "review",
                "Enclosure sum differs from logged power by more than 10% under load",
                "Enclosure energy",
                "Check polarity, voltage assignment and meter boundaries",
                related={"derived_kw": estimated},
            )
            for boundary, calc in [("bus_vi", vi), ("enclosure_vi", estimated)]:
                ok = (
                    np.isfinite(calc + p)
                    & (v > 0)
                    & (abs(p) >= 100)
                    & (abs(calc) >= 100)
                )
                ratio = calc[ok] / p[ok]
                scales.append(
                    {
                        "pcs": pcs,
                        "bus": j,
                        "boundary": boundary,
                        "pairs": ok.sum(),
                        "median_ratio": np.median(ratio) if ok.any() else np.nan,
                        "mae_kw": np.mean(abs(calc[ok] - p[ok]))
                        if ok.any()
                        else np.nan,
                        "outside_10pct": (abs(ratio - 1) > 0.1).sum(),
                    }
                )
            mid = np.mean(
                [x[b, f"cell_voltage_{side}"] for b in bats for side in ("min", "max")],
                axis=0,
            )
            ok = (v > 500) & (alt > 500) & (mid > 2) & (mid < 4) & np.isfinite(current)
            use = ok & (abs(i) >= 100) & np.isfinite(p)
            alternatives.append(
                {
                    "pcs": pcs,
                    "bus": j,
                    "paired": ok.sum(),
                    "loaded_pairs": use.sum(),
                    "own_cell_r": correlation(v[ok], mid[ok]),
                    "swapped_cell_r": correlation(alt[ok], mid[ok]),
                    "own_mae_kw": mean_abs((p - vi)[use]),
                    "swapped_mae_kw": mean_abs((p - i * alt / 1000)[use]),
                    "matched_minutes": ok.sum(),
                    "own_throughput_mwh": abs(estimated[ok]).sum() / 60000,
                    "swapped_throughput_mwh": abs(current[ok] * alt[ok]).sum() / 6e7,
                }
            )
            if (
                alternatives[-1]["swapped_cell_r"] - alternatives[-1]["own_cell_r"]
                > 0.05
            ):
                flag(
                    pcs,
                    f"dc_input_{j}_voltage",
                    "voltage_label",
                    ok,
                    "review",
                    "Other input tracks group cell midpoint better by >0.05 correlation across window",
                    "Enclosure energy",
                    "Verify label map and electrical drawings",
                    "retain labels",
                    related={"other_voltage_v": alt, "cell_midpoint_v": mid},
                )
    tables_out = {
        "constant_signals": constants,
        "idle_current": idle_evidence,
        "direction_check": directions,
        "meter_scaling": scales,
        "available_power_scale": limits,
        "operating_context": contexts,
        "voltage_comparison": alternatives,
    }
    for name, rows in tables_out.items():
        pd.DataFrame(rows).to_csv(out / f"{name}.csv", index=False)
    register = pd.DataFrame(events)
    register = register.merge(
        tags[["asset_id", "signal", "original_tag", "unit"]].rename(
            columns={"asset_id": "asset"}
        ),
        on=["asset", "signal"],
        how="left",
        validate="many_to_one",
    )
    if register.original_tag.isna().any():
        raise ValueError("Event signal missing from source dictionary")
    detail = pd.concat(points, ignore_index=True)
    if len(detail) != register["count"].sum():
        raise ValueError("Event and sample counts disagree")
    register.to_csv(out / "anomaly_register.csv", index=False)
    detail.to_parquet(out / "data_quality_events.parquet", index=False)
    pd.DataFrame(
        [(k, n, runs, len(a)) for k, (n, runs, a) in summary.items()],
        columns=["rule", "readings", "events", "assets"],
    ).to_csv(out / "rule_summary.csv", index=False)
    sensitivity(x, mode, mapping, out)
    lag_check(raw, x, mapping, adjacent, out)
    plots(x, clock, out, set(mapping.loc[mapping.review_voltage, "pcs_id"]))


def mean_abs(x):
    return np.mean(abs(x)) if len(x) else np.nan


def correlation(x, y):
    return np.corrcoef(x, y)[0, 1] if len(x) > 1 and x.std() and y.std() else np.nan


def sensitivity(x, mode, mapping, out):
    i = np.column_stack([x[b, "enclosure_current"] for b in mapping.enclosure_id])
    v = np.column_stack(
        [
            x[r.pcs_id, f"dc_input_{r.candidate_input}_voltage"]
            for r in mapping.itertuples()
        ]
    )
    rows = []
    for width in (0, 2, 4.5, 5, 10):
        p = deadband(i, v, width)
        for name, mask in [
            ("all", np.ones(len(mode), bool)),
            ("idle", mode == "idle"),
            ("active", np.isin(mode, ["charge", "discharge"])),
        ]:
            good = mask[:, None] & np.isfinite(p)
            values = p[good]
            rows.append(
                {
                    "mode": name,
                    "deadband_a": width,
                    "usable": len(values),
                    "raw_median_current_a": np.median(i[good])
                    if good.any()
                    else np.nan,
                    "suppressed_nonzero": (
                        (abs(i[good]) <= width) & (i[good] != 0)
                    ).sum(),
                    "throughput_mwh": abs(values).sum() / 60000
                    if good.any()
                    else np.nan,
                }
            )
    pd.DataFrame(rows).to_csv(out / "deadband_sensitivity.csv", index=False)


def lag_check(raw, x, mapping, adjacent, out):
    pcs = mapping.pcs_id.unique()
    ac = sum(x[a, "pcs_ac_power"] for a in pcs)
    dc = sum(x[a, f"dc_input_{j}_power"] for a in pcs for j in (1, 2))
    windows = np.cumsum(np.r_[True, ~adjacent])
    rows = []
    for name, a, b in [
        ("station_to_ac", raw[POWER].to_numpy(), ac),
        ("ac_to_dc", ac, dc),
    ]:
        for win in np.unique(windows):
            mask = windows == win
            for lag, n, r in lag_scan(pd.Series(a[mask]), pd.Series(b[mask])):
                rows.append((name, win, lag, n, r))
    pd.DataFrame(
        rows, columns=["pair", "window", "lag_minutes", "pairs", "correlation"]
    ).to_csv(out / "meter_lag.csv", index=False)


def plots(x, clock, out, review=()):
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    teal, orange = "#086b69", "#c54a21"

    def page(title, subtitle):
        fig, axes = plt.subplots(2, 1, figsize=(10, 8))
        fig.subplots_adjust(left=0.13, right=0.94, top=0.82, bottom=0.12, hspace=0.51)
        fig.text(0.07, 0.93, title, color="#18334a", fontsize=19, weight="bold")
        fig.text(0.07, 0.88, subtitle, fontsize=11)
        for ax in axes:
            ax.spines[["top", "right"]].set_visible(False)
            ax.grid(axis="y", alpha=0.2)
        return fig, axes

    def finish(fig, caption):
        fig.text(0.07, 0.035, caption, fontsize=10, color="#395568")
        pdf.savefig(fig)
        plt.close(fig)

    with PdfPages(out / "investigation_evidence.pdf") as pdf:
        limits = pd.read_csv(out / "anomaly_register.csv")
        codes = limits[limits.rule == "limit_code"]
        if len(codes):
            row = codes.iloc[0]
            t = pd.Timestamp(row.start)
            select = (clock >= t - pd.Timedelta(hours=2)) & (
                clock <= pd.Timestamp(row.end)
            )
            hours = (clock[select] - t).dt.total_seconds() / 3600
            fig, (top, bottom) = page(
                f"{row.asset}  |  DC readings during zero AC output",
                f"Hours relative to the first 65,535 A reading on {row.start}. Times are as recorded.",
            )
            for key, name, color in [
                ("dc_input_2_power", "Logged DC input 2", orange),
                ("pcs_ac_power", "AC output", teal),
            ]:
                top.plot(hours, x[row.asset, key][select], color=color, label=name)
            top.set_ylabel("Power (kW)")
            top.legend(frameon=False)
            bottom.plot(hours, x[row.asset, row.signal][select], color=orange)
            bottom.set_ylabel("Charge limit (A)")
            bottom.set_xlabel("Hours from first code")
            finish(
                fig,
                "A possible register code warrants a decoding check. No sensor values were replaced.",
            )
        fig, (top, bottom) = page(
            "Cell measurements and current direction",
            "A contradiction can affect multiple rules. Each view counts one rule only.",
        )
        counts = limits[limits.rule == "cell_order"].groupby("asset")["count"].sum()
        top.bar(np.arange(len(counts)), counts, color=orange)
        top.set_xticks(np.arange(len(counts)), counts.index)
        top.set_ylabel("Min above max (minutes)")
        d = pd.read_csv(out / "direction_check.csv").nlargest(6, "contrary_pct")
        bottom.bar(np.arange(len(d)), d.contrary_pct, color=teal)
        bottom.set_xticks(np.arange(len(d)), d.asset)
        bottom.set_ylabel("Opposite to expected (%)")
        bottom.set_title(
            "Highest disagreement with state-of-charge movement", loc="left"
        )
        finish(
            fig,
            "Direction checks require sustained current magnitude of at least 100 A and a measurable SOC change.",
        )
        fig, (top, bottom) = page(
            "Meter agreement and small currents",
            "Raw polarity and the inferred bus assignment are retained throughout.",
        )
        d = pd.read_csv(out / "meter_scaling.csv")
        for name, g in d.groupby("boundary"):
            top.scatter(
                range(len(g)), g.median_ratio, s=11, label=name.replace("_vi", " V × I")
            )
        top.axhline(1, color=teal, lw=0.7)
        top.legend(frameon=False)
        top.set(
            xlabel="DC input in equipment order", ylabel="Calculated / logged power"
        )
        d = pd.read_csv(out / "deadband_sensitivity.csv")
        for name, color in [("idle", teal), ("active", orange)]:
            g = d[d["mode"] == name]
            bottom.plot(
                g.deadband_a,
                g.throughput_mwh.iloc[0] - g.throughput_mwh,
                "o-",
                color=color,
                label=name,
            )
        bottom.legend(frameon=False)
        bottom.set(
            xlabel="Current magnitude treated as zero (A)",
            ylabel="Throughput removed (MWh)",
        )
        finish(
            fig,
            "The deadband is a sensitivity test only. Active and idle refer to station power.",
        )
        d = pd.read_csv(out / "voltage_comparison.csv")
        fig, (top, bottom) = page(
            "Checking voltage labels",
            "Each point compares the same minutes using both voltage assignments.",
        )
        for ax, metric, unit in [
            (top, "cell_r", "Cell midpoint correlation"),
            (bottom, "mae_kw", "Mean absolute error (kW)"),
        ]:
            for focus, g in d.groupby(d.pcs.isin(review)):
                ax.scatter(
                    g["own_" + metric],
                    g["swapped_" + metric],
                    s=35 if focus else 12,
                    color=orange if focus else teal,
                    label="Under review" if focus else "Other inputs",
                )
            lo, hi = ax.get_xlim()
            ax.plot([lo, hi], [lo, hi], ls="--", color="gray")
            ax.set(xlabel=unit + "  /  original", ylabel="Swapped")
            ax.legend(frameon=False)
        finish(
            fig,
            "Higher correlation and lower error favor an assignment. A label swap still needs independent confirmation.",
        )
