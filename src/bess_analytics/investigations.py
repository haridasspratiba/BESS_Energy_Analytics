"""Case-level observations from the screened features and analytical tables."""

import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import yaml
from matplotlib.backends.backend_pdf import PdfPages

from .peer_comparisons import daily_matches, inverter_matches

T, D, A = "timestamp", "operating_day", "asset_id"


def windows(frame, mask):
    """A single asset per frame. Break at exclusions, missing dates and day boundaries."""
    selected = frame.loc[mask].sort_index()
    if selected.index.has_duplicates:
        raise ValueError("Duplicate event timestamps")
    change = selected.index.to_series().diff().ne(pd.Timedelta("1min")) | selected[
        D
    ].ne(selected[D].shift())
    for _, part in selected.groupby(change.cumsum()):
        yield part


def rank_checks(period, target):
    rows = []
    for name, values in {
        "measured_mwh": period.charge_mwh,
        "per_valid_minute": period.charge_mwh / period.valid.replace(0, np.nan),
        "complete_only": period.charge_mwh.where(period.coverage_pct.eq(100)),
    }.items():
        ordered = values.dropna().sort_index().sort_values(kind="stable")
        rows.append(
            {
                "method": name,
                "eligible": len(ordered),
                "rank": ordered.index.get_loc(target) + 1
                if target in ordered.index
                else None,
            }
        )
    return pd.DataFrame(rows)


def peers(p, sizes, target):
    """Same-size inverters at the same minute, within five command points."""
    cohort = sizes.index[(sizes == sizes[target]) & (sizes.index != target)]
    cmd = p.pivot(index=T, columns=A, values="pcs_ac_setpoint")
    kw = p.pivot(index=T, columns=A, values="pcs_ac_power")
    compare = kw[cohort].where(cmd[cohort].sub(cmd[target], axis=0).abs().le(5))
    return pd.DataFrame(
        {
            "command_pct": cmd[target],
            "actual_kw": kw[target],
            "peers": compare.count(axis=1),
            "peer_kw": compare.median(axis=1),
        }
    )


def investigate(root="outputs", config="config/investigations.private.yaml"):
    root = Path(root)
    cfg = yaml.safe_load(Path(config).read_text())
    out = root / "investigations"
    out.mkdir(parents=True, exist_ok=True)

    def save(name, table):
        table.to_csv(out / (name + ".csv"), index=False)

    def gold(name):
        return pd.read_csv(root / "gold" / (name + ".csv"))

    def read(name, cols):
        frame = pd.read_parquet(
            root / "features" / (name + "_features.parquet"), columns=[T, D, A] + cols
        )
        frame[D] = frame[D].astype(str)
        if frame.duplicated([A, T]).any():
            raise ValueError("Duplicate asset readings")
        return frame

    snap = (root / "layers/LATEST").read_text().strip()
    if (
        json.loads((root / "features/feature_audit.json").read_text())["snapshot"]
        != snap
        or set(gold("heatmap").snapshot) != {snap}
        or json.loads((root / "gold/execution.jsonl").read_text().splitlines()[-1])[
            "status"
        ]
        != "passed"
    ):
        raise ValueError("Rebuild features and gold for the current snapshot")
    mapping = pd.read_csv(root / "layers" / snap / "equipment_mapping.csv").set_index(
        "enclosure_id"
    )
    hashes = pd.read_csv(root / "layers" / snap / "source_file_manifest.csv").sha256
    for folder in ["quality", "electrical"]:
        if not hashes.equals(
            pd.read_csv(root / folder / "source_file_manifest.csv").sha256
        ):
            raise ValueError("Rerun " + folder + " for matching inputs")
    p = read(
        "pcs",
        [
            "pcs_soc",
            "pcs_ac_power",
            "pcs_ac_setpoint",
            "pcs_capability",
            "raw_bus_1_current",
            "raw_dc_input_2_power",
            "dc_input_2_power_flag",
            "raw_module_2_charge_limit",
            "module_1_discharge_limit",
            "module_2_discharge_limit",
        ],
    )
    b = read("bcpc", ["closed_strings", "nominal_strings"])
    daily = gold("enclosure_daily")
    period = gold("enclosure_period").set_index(A)
    sharing = gold("sharing")
    cases, evidence, profiles = [], [], []

    def asset(frame, key):
        x = frame[frame[A] == key].set_index(T).sort_index()
        if x.empty:
            raise ValueError("Missing asset " + key)
        return x

    def case(
        key, affected, category, severity, observation, hypothesis, confidence, action
    ):
        cases.append(
            {
                "case": key,
                "affected": affected,
                "category": category,
                "severity": severity,
                "observation": observation,
                "hypothesis": hypothesis,
                "confidence": confidence,
                "next_check": action,
            }
        )

    def event(key, f, kind, impact, **values):
        evidence.append(
            dict(
                case=key,
                event=kind,
                start=f.index.min(),
                end=f.index.max(),
                minutes=len(f),
                observed_impact=impact,
                **values,
            )
        )

    def children(pcs):
        return mapping.index[mapping.pcs_id == pcs].tolist()

    def connection(key, controller, count):
        u = asset(b, controller)
        ids = mapping.index[mapping.bcpc_id == controller]
        pcs = mapping.loc[ids[0], "pcs_id"]
        u["cap"] = asset(p, pcs).pcs_capability
        sub = sharing[sharing[A].isin(ids) & sharing.closed.eq(count)].copy()
        sub["weighted"] = sub.mean_share * sub.minutes
        g = sub.groupby(A)
        shares = 100 * g.weighted.sum() / g.minutes.sum()
        for name in ids:
            sample = daily[daily[A] == name]
            profiles.append(
                {
                    "case": key,
                    "controller": controller,
                    "enclosure": name,
                    "closed": count,
                    "nominal": u.nominal_strings.iloc[0],
                    "loaded_minutes": g.minutes.sum().get(name, 0),
                    "share_pct": shares.get(name, np.nan),
                    "equal_pct": 100 / len(ids),
                    "median_daily_swing_pp": sample.soc_swing_pp.median(),
                    "coverage_pct": period.loc[name, "coverage_pct"],
                    "throughput_mwh": period.loc[name, "throughput_mwh"],
                    "kwh_per_valid": period.loc[name, "kwh_per_valid_minute"],
                }
            )
        for f in windows(u, u.closed_strings.eq(count)):
            event(
                key,
                f,
                "reported strings",
                f"{count} of {int(f.nominal_strings.iloc[0])} on {controller}",
                controller=controller,
                closed=count,
                mean_capability_pct=f.cap.mean(),
                restricted_minutes=f.cap.lt(100).sum(),
            )
        return shares, u

    power = cfg["power"]
    pcs = asset(p, power)
    sizes = mapping.groupby("pcs_id").size()
    strict = inverter_matches(p, sizes, power)
    daily_peer = daily_matches(strict, pcs[D])
    save("full_capability_minutes", strict.reset_index())
    save("full_capability_daily", daily_peer.assign(asset_id=power))
    findings = []
    for row in daily_peer[daily_peer.matched_minutes > 0].itertuples():
        gap = (
            f" ({row.below_median_pct:.1f}% below)" if row.below_median_pct > 0 else ""
        )
        findings.append(
            f"{row.operating_day} at full reported capability and similar SOC and command, "
            f"below the peer median in {row.below_peer_minutes} of {row.matched_minutes} minutes. "
            f"Median output {row.actual_median_kw:,.0f} vs {row.peer_median_kw:,.0f} kW{gap}."
        )
    comparison = (
        " ".join(findings) or "No minutes qualified for full-capability comparison."
    )
    for f in windows(strict, strict.below_peer):
        event(
            power,
            f,
            "below full-capability peers",
            "Below median at similar command and SOC",
            actual_kw=f.actual_kw.median(),
            peer_kw=f.peer_kw.median(),
            min_peers=f.peers.min(),
        )
    comp = peers(p, sizes, power).join(pcs[[D, "pcs_capability"]])
    scale = gold("pcs_scale").set_index(A).inferred_kw_per_pp.drop(power).median()
    comp["inferred_kw"] = comp.command_pct * scale
    use = (
        comp[D].isin(cfg["power_days"])
        & comp.inferred_kw.between(1800, 2200)
        & comp.actual_kw.notna()
        & comp.peers.ge(3)
    )
    requested = comp[
        comp[D].isin(cfg["power_days"])
        & comp.inferred_kw.between(1800, 2200)
        & comp.actual_kw.notna()
    ]
    save("request_band", requested.reset_index())
    selected = comp[use]
    save("matched_power", selected.reset_index())
    context_note = (
        f"Reported capability averaged {selected.pcs_capability.mean():.0f}%. "
        if selected.pcs_capability.notna().any()
        else ""
    )
    for f in windows(comp, use):
        event(
            power,
            f,
            "command comparison only",
            f"Median {f.actual_kw.median():.0f} kW vs {f.peer_kw.median():.0f} kW",
            inferred_kw=f.inferred_kw.median(),
            actual_kw=f.actual_kw.median(),
            peer_kw=f.peer_kw.median(),
            mean_capability_pct=f.pcs_capability.mean(),
        )
    for f in windows(pcs, pcs.pcs_capability.eq(0)):
        event(
            power,
            f,
            "zero capability",
            "Reported zero",
            actual_kw=f.pcs_ac_power.mean(),
        )
    units = children(power)
    case(
        power,
        ", ".join(units),
        "operation",
        "high",
        f"{pcs.pcs_capability.eq(0).groupby(pcs[D]).sum().max()} zero-capability minutes on the worst day. "
        f"{comparison} Separate command-only screen on the configured dates found "
        f"{len(selected)} minutes without matching capability or SOC. {context_note}"
        f"Connected enclosures discharged {period.loc[units, 'discharge_mwh'].sum():.2f} MWh combined.",
        "A common inverter restriction may explain the low child totals.",
        "moderate",
        "Check inverter operating states, derate history and command scaling.",
    )

    for controller, count in cfg["strings"].items():
        key = controller.split("-")[0]
        shares, u = connection(key, controller, count)
        nominal = int(u.nominal_strings.iloc[0])
        impact = (
            f"{count}/{nominal} for {u.closed_strings.eq(count).sum()} minutes. "
            + ", ".join(f"{i} {v:.2f}%" for i, v in shares.items())
        )
        test, n = cfg["share_test"]
        if test in shares:
            impact += f". Compare {test} with hypothetical {n}/{count} = {100 * n / count:.2f}%."
        later = u.index[u.closed_strings.eq(count)].max()
        restored = u[u.index > later]
        restored = restored[restored[D] > u.loc[later, D]]
        for f in windows(restored, restored.closed_strings.eq(nominal)):
            event(
                key,
                f,
                "later nominal reading",
                "Timing of change unknown",
                closed=nominal,
                controller=controller,
            )
        if restored.closed_strings.eq(nominal).any():
            impact += " Later samples reach nominal."
        unequal = shares.sub(100 / len(shares)).abs().max() > 3
        case(
            key,
            controller + " / " + ", ".join(shares.index),
            "operation",
            "high" if unequal else "review",
            impact,
            "Uneven branch participation is plausible."
            if unequal
            else "A shared restriction could preserve balanced shares.",
            "moderate",
            "Verify design count, string status history and branch currents against the controller map.",
        )

    target = cfg["coverage"]
    key = mapping.loc[target, "pcs_id"]
    ctrl = mapping.loc[target, "bcpc_id"]
    x = asset(p, key)
    x["closed"] = asset(b, ctrl).closed_strings
    first = daily[daily[A] == target].sort_values(D).iloc[0]
    for f in windows(x, x.pcs_capability.eq(0)):
        event(
            key,
            f,
            "zero capability",
            "No reported capability",
            median_strings=f.closed.median(),
        )
    ranks = rank_checks(period, target)
    save("rank_sensitivity", ranks)
    case(
        key,
        target,
        "coverage",
        "high",
        f"{period.loc[target, 'coverage_pct']:.2f}% coverage. First day "
        f"{first.valid} usable energy minutes, first SOC {first.first_measured_soc:.0f}%, "
        f"{x.loc[x[D] == first[D], 'pcs_capability'].eq(0).sum()} zero-capability minutes, "
        f"median {x.loc[x[D] == first[D], 'closed'].median():.0f} reported strings. Charge rank "
        f"{ranks.iloc[0]['rank']:.0f} vs {ranks.iloc[1]['rank']:.0f} per usable minute.",
        "High initial SOC, missing readings and restrictions can depress observed charge.",
        "moderate",
        "Review voltage telemetry, SOC headroom and controller status before ranking equipment.",
    )

    logger = cfg["logger"]
    x = asset(p, logger)
    stopped = x.dc_input_2_power_flag.eq("stopped_dc")
    suspect = x[stopped]
    for f in windows(x, stopped):
        event(
            logger,
            f,
            "stopped DC",
            f"{f.raw_dc_input_2_power.sum() / 60000:.3f} apparent MWh",
            median_bus1_a=f.raw_bus_1_current.median(),
            median_dc2_kw=f.raw_dc_input_2_power.median(),
            actual_kw=f.pcs_ac_power.median(),
            sentinel_minutes=f.raw_module_2_charge_limit.eq(65535).sum(),
        )
    for f in windows(x, x.raw_module_2_charge_limit.eq(65535)):
        event(logger, f, "charge limit code", "65535 A excluded from limit analysis")
    case(
        logger,
        "Bus 1 current, DC 2 power, module 2 charge limit",
        "data quality",
        "high",
        f"{len(suspect)} stopped minutes, {suspect.raw_dc_input_2_power.sum() / 60000:.3f} apparent MWh. "
        f"Median AC {suspect.pcs_ac_power.median():.1f} kW, {suspect.raw_module_2_charge_limit.eq(65535).sum()} sentinel minutes.",
        "Stale values or decoding artifacts may inflate the raw DC register.",
        "high for inconsistent telemetry",
        "Check register types, update times and quality bits. Preserve quarantined readings.",
    )

    sign = cfg["polarity"]
    voltage = cfg["voltage"]

    def electrical(name):
        return pd.read_csv(root / "electrical" / (name + ".csv"))

    alt = electrical("energy_sensitivity")
    alt = alt[alt.enclosure_id.eq(sign) | alt.pcs.eq(voltage)]
    save("energy_sensitivity", alt)
    pol = electrical("polarity_validation").set_index("enclosure_id").loc[sign]
    pair = alt[alt.enclosure_id == sign].set_index("scenario")
    case(
        sign,
        pol.pcs,
        "data quality",
        "review",
        f"Raw sign opposed SOC in {pol.raw_reversal}/{pol.pairs} comparisons and siblings in "
        f"{pol.raw_opposite_siblings}/{pol.sibling_pairs}. Raw to corrected discharge "
        f"{pair.loc['raw_sign', 'discharge_mwh']:.3f} to {pair.loc['primary', 'discharge_mwh']:.3f} MWh.",
        "Reversed current sign is strongly supported.",
        "high",
        "Confirm meter polarity and retain the audited multiplier.",
    )
    v = pd.read_csv(root / "quality/voltage_comparison.csv")
    v = v[v.pcs == voltage]
    save("voltage_evidence", v)
    case(
        voltage,
        ", ".join(children(voltage)),
        "data quality",
        "review",
        "Own vs swapped power MAE in kW by input: "
        + ", ".join(
            f"{r.own_mae_kw:.1f} vs {r.swapped_mae_kw:.1f}" for r in v.itertuples()
        ),
        "Swapping improves cell correlation but power evidence is mixed.",
        "low for label swap",
        "Retain recorded labels pending independent meter and wiring checks.",
    )
    cell = cfg["cell"]
    e = read(
        "enclosure",
        [
            "enclosure_current",
            "cell_spread_v",
            "enclosure_soc",
            "voltage_v",
            "power_kw",
        ],
    )
    for name in [sign] + children(voltage):
        x = asset(e, name)
        k = sign if name == sign else voltage
        if k == sign:
            x["alternative"] = -x.power_kw
        else:
            j = int(mapping.loc[name, "candidate_input"])
            other = next(
                i for i in children(voltage) if mapping.loc[i, "candidate_input"] != j
            )
            x["alternative"] = asset(e, other).voltage_v * x.enclosure_current / 1000
        for f in windows(x, x.power_kw.notna() & x.alternative.notna()):
            delta = (
                f.alternative.clip(lower=0) - f.power_kw.clip(lower=0)
            ).sum() / 60000
            event(
                k,
                f,
                "measurement sensitivity",
                f"{name} alternative minus primary discharge {delta:+.4f} MWh",
                enclosure=name,
                delta_discharge_mwh=delta,
            )
    ctrl = mapping.loc[cell, "bcpc_id"]
    nominal = int(mapping.loc[cell, "inferred_strings_bcpc"])
    shares, u = connection(cell, ctrl, nominal)
    x = asset(e, cell)
    x["mv"] = x.cell_spread_v * 1000
    x["closed"] = u.closed_strings
    selected_cell = x.enclosure_current.abs().gt(100) & x.enclosure_soc.between(20, 80)
    for f in windows(x, selected_cell & x.mv.gt(40) & x.closed.eq(nominal)):
        event(
            cell,
            f,
            "high spread under load",
            "Full reported string count",
            max_mv=f.mv.max(),
            closed=nominal,
        )
    spread = gold("cell_watchlist").set_index(A).conditional_p95_mv
    case(
        cell,
        ctrl,
        "condition",
        "high",
        f"Conditional P95 {spread[cell]:.1f} mV vs fleet median {spread.median():.1f} mV. "
        f"Full-count mean share {shares[cell]:.2f}% vs {100 / len(shares):.2f}% equal.",
        "Sensing or branch imbalance warrants review despite full reported count.",
        "moderate",
        "Compare individual cell channels, temperature and branch data under similar loading.",
    )

    s = gold("station_tracking_minutes")
    s[T] = pd.to_datetime(s[T])
    s = s[s[D] == cfg["dispatch_day"]].set_index(T)
    limits = p[["module_1_discharge_limit", "module_2_discharge_limit"]]
    s["zero_discharge"] = limits.eq(0).any(axis=1).groupby(p[T]).sum()
    s["unknown_discharge"] = limits.isna().any(axis=1).groupby(p[T]).sum()
    s["shortfall_mwh"] = (s.command.abs() - s.actual * np.sign(s.command)).clip(
        lower=0
    ) / 60000
    mismatch = s.command.abs().gt(20000) & (s.actual - s.command).abs().gt(5000)
    sustained = [f for f in windows(s, mismatch) if len(f) >= 5]
    for f in sustained:
        event(
            "station",
            f,
            "dispatch mismatch",
            f"{f.shortfall_mwh.sum():.3f} MWh directional shortfall",
            shortfall_mwh=f.shortfall_mwh.sum(),
            mean_command_kw=f.command.mean(),
            actual_kw=f.actual.mean(),
            soc_start=f.station_soc.iloc[0],
            soc_end=f.station_soc.iloc[-1],
            mean_capability_pct=f.cap.mean(),
            mean_zero_discharge_pcs=f.zero_discharge.mean(),
            mean_unknown_discharge_pcs=f.unknown_discharge.mean(),
        )
    case(
        "station",
        "Station and reporting PCS",
        "dispatch",
        "high",
        f"{len(sustained)} sustained mismatches totaling {sum(map(len, sustained))} minutes and "
        f"{sum(f.shortfall_mwh.sum() for f in sustained):.2f} MWh positive shortfall.",
        "Low SOC or controls may constrain delivery. Causality is unresolved.",
        "moderate",
        "Compare dispatch acknowledgements, minimum SOC settings, limit definitions and control logs.",
    )
    summary = pd.DataFrame(cases)
    events = pd.DataFrame(evidence).merge(
        summary.drop(columns="observation"), on="case", validate="m:1"
    )
    events = events.sort_values(["start", "case"])
    events.insert(0, "event_id", range(1, len(events) + 1))
    if set(events.case) != set(summary.case):
        raise ValueError("Missing supporting events")
    save("event_evidence", events)
    save("investigation_summary", summary.assign(snapshot=snap))
    watch = summary[
        ["case", "affected", "severity", "category", "confidence", "next_check"]
    ].copy()
    watch["review_team"] = watch.category.map(
        {
            "operation": "Asset operations",
            "coverage": "Telemetry",
            "dispatch": "Plant controls",
            "condition": "Battery engineering",
            "data quality": "Metering",
        }
    )
    watch["evidence_rows"] = watch.case.map(events.groupby("case").size())
    watch = watch.sort_values(["severity", "category", "case"])
    save("maintenance_watchlist", watch)
    profile = pd.DataFrame(profiles)
    save("controller_comparison", profile)
    ids = mapping.index[
        mapping.pcs_id.isin(summary.case) | mapping.index.isin(summary.case)
    ]
    context = daily[daily[A].isin(ids)].copy()
    context["parent"] = context[A].map(mapping.pcs_id)
    context["controller"] = context[A].map(mapping.bcpc_id)
    for frame, group in [
        (gold("pcs_capability_daily"), "parent"),
        (gold("strings_daily"), "controller"),
    ]:
        frame = frame.rename(
            columns={k: group + "_" + k for k in frame if k not in [A, D]}
        )
        context = context.merge(
            frame.rename(columns={A: group}), on=[group, D], validate="m:1", how="left"
        )
    save("daily_context", context)
    plot(out, selected, profile, s, sustained, logger, suspect, spread, power)
    report(out, summary, events, watch)
    return out


def plot(out, selected, profile, s, sustained, logger, suspect, spread, power):
    blue, orange = "#175079", "#ba4b23"
    with PdfPages(out / "rca_plots.pdf") as pdf:

        def finish(fig):
            for ax in fig.axes:
                ax.spines[["top", "right"]].set_visible(False)
                ax.grid(axis="y", alpha=0.15)
            pdf.savefig(fig, bbox_inches="tight")
            plt.close(fig)

        fig, axes = plt.subplots(2, 1, figsize=(11, 7), layout="constrained")
        for ax, (day, f) in zip(axes, selected.groupby(D)):
            ax.scatter(f.index, f.peer_kw, s=8, label="Peer median", color=blue)
            ax.scatter(f.index, f.actual_kw, s=8, label=power, color=orange)
            ax.scatter(
                f.index, f.inferred_kw, s=8, label="Inferred request", color="#49836b"
            )
            ax.set(
                title=f"{day}   |   Command only · capability and SOC may differ",
                ylabel="AC power (kW)",
                ylim=(0, 2600),
            )
            ax.legend(ncol=3, loc="lower left")
        finish(fig)
        fig, ax = plt.subplots(figsize=(11, 6), layout="constrained")
        labels = [
            f"{r.enclosure}    {r.closed}/{r.nominal}" for r in profile.itertuples()
        ]
        ax.barh(range(len(labels)), profile.share_pct, color=blue)
        ax.set_yticks(range(len(labels)), labels)
        ax.scatter(
            profile.equal_pct,
            range(len(labels)),
            marker="|",
            s=240,
            color=orange,
            label="Equal share",
            zorder=3,
        )
        ax.set(
            title="Current sharing during direction-consistent loading",
            xlabel="Mean share of input current (%)",
        )
        ax.legend()
        finish(fig)
        fig, axes = plt.subplots(
            3, 1, figsize=(11, 8), sharex=True, layout="constrained"
        )
        for ax, cols, y in zip(
            axes,
            [
                ["command", "actual"],
                ["station_soc", "cap"],
                ["zero_discharge", "unknown_discharge"],
            ],
            ["MW", "Percent", "PCS count"],
        ):
            for col, color in zip(cols, [blue, orange]):
                ax.plot(
                    s.index,
                    s[col] / (1000 if y == "MW" else 1),
                    label=col.replace("_", " "),
                    color=color,
                )
            for f in sustained:
                ax.axvspan(f.index.min(), f.index.max(), alpha=0.15, color=orange)
            ax.set_ylabel(y)
            ax.legend(loc="upper right", ncol=2)
        axes[0].set_title(f"{s[D].iloc[0]}   |   Sustained mismatches shaded")
        finish(fig)
        fig, axes = plt.subplots(2, 1, figsize=(11, 7), layout="constrained")
        axes[0].scatter(
            suspect.index,
            suspect.raw_dc_input_2_power,
            s=5,
            color=orange,
            label="Raw DC input 2",
        )
        axes[0].scatter(
            suspect.index, suspect.pcs_ac_power, s=5, color=blue, label="AC"
        )
        axes[0].set(title=logger + "   |   Suspect stopped readings", ylabel="kW")
        axes[0].legend()
        top = spread.nlargest(8)
        axes[1].bar(range(len(top)), top, color=blue)
        axes[1].set_xticks(range(len(top)), top.index)
        axes[1].axhline(spread.median(), color=orange, label="Fleet median")
        axes[1].set(
            title="Cell spread at 20–80% SOC and absolute current above 100 A",
            ylabel="95th percentile (mV)",
        )
        axes[1].legend()
        finish(fig)


def report(out, summary, events, watch):
    from html import escape

    html = [
        """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Equipment investigations</title><style>
body{font:16px/1.5 system-ui;color:#193349;background:#f3f6f9;margin:3% auto;width:92%;max-width:1100px}
a{color:#145e78}h1{margin-bottom:0}section{padding:16px 24px;background:white;margin:16px 0;border-left:5px solid #247583}
section.high{border-color:#c2642b}h2{font-size:20px;margin:0}small{color:#476174}
input,select{font:inherit;padding:9px;max-width:95%}summary{cursor:pointer;color:#145e78}
div{overflow:auto}table{font-size:14px;border-collapse:collapse}th,td{padding:8px;text-align:left;border-bottom:1px solid #ddd;white-space:nowrap}
</style><h1>Equipment investigations</h1>
<p>Review priorities reflect the evidence available during five observed days. Confidence applies to the interpretation.
Events can overlap and include reference windows. Do not add their durations or energy across cases.</p>
<p><a href="rca_plots.pdf">Review charts</a> · <a href="maintenance_watchlist.csv">Maintenance watchlist</a> ·
<a href="full_capability_daily.csv">Full capability by day</a> ·
<a href="full_capability_minutes.csv">Matched minutes</a> · <a href="event_evidence.csv">All evidence</a> · <a href="daily_context.csv">Daily measurements</a></p>
<p>Discharge comparisons require a target command of at least 50% and five or more other same-size
inverters at the same minute. All report 100% capability. Command and state of charge each match
within five percentage points. The separate command-only screen provides operating context.
These observations do not establish a cause or lost energy.</p>
<input type="search" placeholder="Find equipment" aria-label="Find equipment">
<select aria-label="Priority"><option value="">All priorities</option><option>high</option><option>review</option></select>"""
    ]
    for key in watch.case:
        r = summary[summary.case == key].iloc[0]
        part = (
            events[events.case == key]
            .drop(columns=summary.columns.intersection(events.columns))
            .dropna(axis=1, how="all")
        )
        html.append(f'''<section class="{escape(r.severity)}"><h2>{escape(key)} · {escape(r.category)}</h2>
<small>{escape(r.affected)} · Priority {r.severity}</small><p>{escape(r.observation)}</p>
<p>{escape(r.hypothesis)} Confidence {escape(r.confidence)}.</p><p><b>Next check</b> {escape(r.next_check)}</p>
<details><summary>View {len(part)} evidence records</summary><div>
{part.to_html(index=False, na_rep="—", border=0, float_format=lambda x: f"{x:,.3f}")}</div></details></section>''')
    html.append("""<script>
const q=document.querySelector('input'),p=document.querySelector('select');
function filterCases(){document.querySelectorAll('section').forEach(el=>{
el.hidden=!el.textContent.toLowerCase().includes(q.value.toLowerCase().trim())||
(p.value!==''&&!el.classList.contains(p.value));});}
q.oninput=p.onchange=filterCases;</script>""")
    (out / "index.html").write_text("".join(html), encoding="utf-8")
