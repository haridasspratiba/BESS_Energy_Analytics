"""Missing telemetry and minute eligibility. Never impute energy or operating status."""

from pathlib import Path

import numpy as np
import pandas as pd

from .profiling import classify
from .timing import POWER


def gap_runs(missing, adjacent):
    """Inclusive positions of null runs within contiguous one-minute windows."""
    linked = missing[1:] & missing[:-1] & adjacent
    starts = np.flatnonzero(missing & ~np.r_[False, linked])
    ends = np.flatnonzero(missing & ~np.r_[linked, False])
    return list(zip(starts, ends))


def eligibility(current, voltage):
    bad_i = ~np.isfinite(current)
    bad_v = ~np.isfinite(voltage)
    nonpositive = np.isfinite(voltage) & (voltage <= 0)
    return {
        "current_unavailable": bad_i,
        "voltage_unavailable": bad_v,
        "voltage_nonpositive": nonpositive,
        "overlap": bad_i & (bad_v | nonpositive),
        "excluded": bad_i | bad_v | nonpositive,
    }


def coverage_rows(mapping, reasons, labels, key):
    frames = []
    for value in np.unique(labels):
        mask = labels == value
        rows = mapping[["enclosure_id", "pcs_id", "dc_input_id", "bcpc_id"]].copy()
        rows[key] = value
        rows["observed_minutes"] = int(mask.sum())
        for reason, flags in reasons.items():
            rows[reason] = flags[mask].sum(axis=0)
        rows["usable_minutes"] = rows.observed_minutes - rows.excluded
        rows["coverage_pct"] = 100 * rows.usable_minutes / rows.observed_minutes
        rows["status"] = np.select(
            [rows.usable_minutes == 0, rows.excluded == 0],
            ["unknown", "complete"],
            default="partial",
        )
        frames.append(rows)
    return pd.concat(frames, ignore_index=True)


def raw_summary(expected, missing):
    return {
        "expected": int(expected),
        "missing": int(missing),
        "completeness_pct": 100 * (1 - missing / expected),
    }


def coabsence(values, mapping):
    rows = []
    for asset in mapping.enclosure_id:
        i, soc = (
            np.isnan(values[asset, s]) for s in ("enclosure_current", "enclosure_soc")
        )
        rows.append(
            {
                "enclosure_id": asset,
                "current_only": (i & ~soc).sum(),
                "soc_only": (soc & ~i).sum(),
                "both": (i & soc).sum(),
                "neither": (~i & ~soc).sum(),
            }
        )
    yield "current_soc_gaps", pd.DataFrame(rows)
    rows = []
    for pcs in mapping.pcs_id.unique():
        for bus in (1, 2):
            keys = [
                f"dc_input_{bus}_voltage",
                f"bus_{bus}_current",
                f"dc_input_{bus}_power",
            ]
            code = sum(np.isnan(values[pcs, k]) * 2**j for j, k in enumerate(keys))
            counts = np.bincount(code, minlength=8)
            names = [
                "none",
                "voltage",
                "current",
                "voltage_current",
                "power",
                "voltage_power",
                "current_power",
                "all_three",
            ]
            rows.append(
                dict(dc_input_id=f"{pcs}-BESS{bus}", **dict(zip(names, counts)))
            )
    yield "input_gap_patterns", pd.DataFrame(rows)


def run_coverage(raw, catalog, output, idle_kw=1000):
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    tags = catalog["signal_dictionary"].reset_index(drop=True)
    mapping = catalog["equipment_mapping"].reset_index(drop=True)
    clock = raw.Timestamp
    days = (clock - pd.Timedelta(minutes=1)).dt.strftime("%Y-%m-%d").to_numpy()
    modes = classify(raw[POWER].to_numpy(float), idle_kw)
    adjacent = clock.diff().dt.total_seconds().to_numpy()[1:] == 60
    values = {
        (r.asset_id, r.signal): raw[r.original_tag].to_numpy(float)
        for r in tags.itertuples()
    }
    nulls = raw[tags.original_tag].isna().to_numpy()
    totals = nulls.sum(axis=0)
    profile = tags[["asset_id", "level", "signal", "original_tag"]].copy()
    profile["expected"] = len(raw)
    profile["missing"] = totals
    profile["completeness_pct"] = 100 * (1 - totals / len(raw))
    profile["status"] = np.select(
        [totals == 0, totals == len(raw)],
        ["complete", "entirely_missing"],
        default="partial",
    )
    events, summary = [], []
    for j, tag in enumerate(tags.itertuples()):
        runs = gap_runs(nulls[:, j], adjacent)
        lengths = [end - start + 1 for start, end in runs]
        summary.append((len(runs), lengths.count(1), max(lengths, default=0)))
        for start, end in runs:
            events.append(
                (
                    tag.asset_id,
                    tag.signal,
                    clock.iloc[start],
                    clock.iloc[end],
                    end - start + 1,
                    raw._source_file.iloc[start],
                    raw._source_file.iloc[end],
                )
            )
    profile[["gap_count", "isolated_minutes", "longest_gap_minutes"]] = summary
    profile.to_csv(out / "missing_value_profile.csv", index=False)
    pd.DataFrame(
        events,
        columns=[
            "asset_id",
            "signal",
            "first_end",
            "last_end",
            "minutes",
            "first_file",
            "last_file",
        ],
    ).to_csv(out / "gap_events.csv", index=False)
    inventory = pd.read_csv(out / "raw_data_inventory.csv")
    inventory[inventory.role == "excluded_empty"].to_csv(
        out / "structural_empty.csv", index=False
    )
    assets = profile.groupby(["level", "asset_id"], as_index=False)[
        ["expected", "missing"]
    ].sum()
    assets["completeness_pct"] = 100 * (1 - assets.missing / assets.expected)
    assets.sort_values(
        ["level", "missing", "asset_id"], ascending=[True, False, True], inplace=True
    )
    assets["rank_in_level"] = assets.groupby("level").cumcount() + 1
    assets.to_csv(out / "asset_missing_rank.csv", index=False)

    for name, table in coabsence(values, mapping):
        table.to_csv(out / f"{name}.csv", index=False)
    currents = np.column_stack(
        [values[b, "enclosure_current"] for b in mapping.enclosure_id]
    )
    voltage = np.column_stack(
        [
            values[r.pcs_id, f"dc_input_{r.candidate_input}_voltage"]
            for r in mapping.itertuples()
        ]
    )
    reasons = eligibility(currents, voltage)
    daily = coverage_rows(mapping, reasons, days, "day")
    daily.to_csv(out / "enclosure_coverage.csv", index=False)
    coverage_rows(mapping, reasons, modes, "mode").to_csv(
        out / "enclosure_mode.csv", index=False
    )
    period = coverage_rows(mapping, reasons, np.zeros(len(raw)), "period").drop(
        columns="period"
    )
    for col, name in [
        ("excluded", "coverage_rank"),
        ("current_unavailable", "current_gap_rank"),
    ]:
        period = period.sort_values([col, "enclosure_id"], ascending=[False, True])
        period[name] = np.arange(1, len(period) + 1)
    period.sort_values("coverage_rank").to_csv(out / "enclosure_rank.csv", index=False)
    timeline = pd.DataFrame(
        {
            "timestamp": clock,
            "day": days,
            "mode": modes,
            "missing_signals": nulls.sum(1),
            "excluded_enclosures": reasons["excluded"].sum(1),
        }
    )
    # Count distinct affected equipment, then group affected siblings by their shared PCS.
    affected = {}
    for asset, ix in tags.groupby("asset_id").indices.items():
        affected[asset] = nulls[:, ix].any(axis=1)
    timeline["affected_assets"] = np.sum(list(affected.values()), axis=0)
    parent_rows = []
    for pcs, group in mapping.groupby("pcs_id"):
        children = np.sum([affected[b] for b in group.enclosure_id], axis=0)
        controllers = np.sum([affected[c] for c in group.bcpc_id.unique()], axis=0)
        parent_rows.append(
            {
                "pcs_id": pcs,
                "enclosures": len(group),
                "minutes_multiple_enclosures": int((children >= 2).sum()),
                "minutes_all_enclosures": int((children == len(group)).sum()),
                "minutes_pcs_and_enclosure": int(
                    (affected[pcs] & (children > 0)).sum()
                ),
                "minutes_controller_and_enclosure": int(
                    ((controllers > 0) & (children > 0)).sum()
                ),
            }
        )
    pd.DataFrame(parent_rows).to_csv(out / "shared_parent_gaps.csv", index=False)
    timeline.to_csv(out / "coverage_timeline.csv", index=False)
    rows = []
    for key, labels in [
        ("overall", np.repeat("all", len(raw))),
        ("day", days),
        ("file", raw._source_file.to_numpy()),
        ("mode", modes),
    ]:
        for label in np.unique(labels):
            mask = labels == label
            lost = int(reasons["excluded"][mask].sum())
            expected = int(mask.sum() * len(mapping))
            rows.append(
                dict(
                    group=key,
                    value=label,
                    idle_kw=idle_kw,
                    **raw_summary(mask.sum() * len(tags), nulls[mask].sum()),
                    enclosure_minutes=expected,
                    excluded=lost,
                    usable=expected - lost,
                    usable_pct=100 * (1 - lost / expected),
                )
            )
    pd.DataFrame(rows).to_csv(out / "coverage_summary.csv", index=False)
    if (
        sum(e[4] for e in events) != totals.sum()
        or daily.excluded.sum() != period.excluded.sum()
    ):
        raise ValueError("Gap or coverage reconciliation failed")
    plot_coverage(out, tags, nulls, daily, timeline)


def plot_coverage(out, tags, nulls, daily, timeline):
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.colors import PowerNorm

    dates = sorted(timeline.day.unique())
    labels = [pd.Timestamp(d).strftime("%b %d") for d in dates]
    matrix = pd.DataFrame(
        {d: nulls[timeline.day == d].mean(axis=0) * 100 for d in dates}
    )
    by_signal = matrix.groupby(tags.signal).mean()
    by_asset = daily.pivot(index="enclosure_id", columns="day", values="coverage_pct")
    loss = 100 - by_asset
    worst = loss.loc[
        loss.sum(axis=1).sort_values(ascending=False, kind="stable").head(20).index
    ]
    with PdfPages(out / "coverage_charts.pdf") as pdf:
        for index, (data, title, subtitle) in enumerate(
            [
                (
                    by_signal,
                    "Missing readings by signal type",
                    "Percent missing across all tags of each type",
                ),
                (
                    worst,
                    "Enclosures with the largest gaps",
                    "Percent of observed minutes excluded from energy estimation",
                ),
            ]
        ):
            fig, ax = plt.subplots(figsize=(10, 10))
            fig.subplots_adjust(left=0.34, bottom=0.09, top=0.86, right=0.96)
            fig.text(0.06, 0.94, title, fontsize=20, weight="bold", color="#163448")
            fig.text(0.06, 0.90, subtitle + "   •   observed days only", fontsize=11)
            ax.imshow(
                data,
                aspect="auto",
                cmap="YlOrRd",
                norm=PowerNorm(0.45, vmin=0, vmax=100),
            )
            ax.set_xticks(range(len(labels)), labels)
            ax.set_yticks(range(len(data)), [s.replace("_", " ") for s in data.index])
            ax.tick_params(length=0, pad=7)
            for (i, j), v in np.ndenumerate(data.to_numpy()):
                text = "0" if v == 0 else ("<0.01" if v < 0.01 else f"{v:.2f}")
                ax.text(
                    j,
                    i,
                    text,
                    ha="center",
                    va="center",
                    color="white" if v > 32 else "#233448",
                    fontsize=9,
                )
            fig.text(
                0.06,
                0.025,
                "Darker red indicates greater loss. Missing telemetry alone cannot establish downtime.",
            )
            pdf.savefig(fig)
            fig.savefig(
                out
                / ("missingness_heatmap.png" if index == 0 else "asset_heatmap.png"),
                dpi=145,
            )
            plt.close(fig)
        fig, axes = plt.subplots(
            len(dates), 1, figsize=(11, 9), sharex=True, squeeze=False
        )
        fig.subplots_adjust(left=0.13, top=0.85, bottom=0.11, hspace=0.45)
        fig.text(
            0.06,
            0.94,
            "Where coverage breaks down",
            fontsize=21,
            weight="bold",
            color="#163448",
        )
        fig.text(
            0.06,
            0.895,
            "Teal shows missing signals (%)    /    Orange shows excluded enclosures (%)",
        )
        ymax = max(
            1,
            100 * timeline.missing_signals.max() / len(tags),
            100 * timeline.excluded_enclosures.max() / len(by_asset),
        )
        for ax, day, label in zip(axes[:, 0], dates, labels):
            data = timeline[timeline.day == day]
            minute = (data.timestamp - pd.Timestamp(day)).dt.total_seconds() / 60 - 1
            for values, total, color in [
                (data.missing_signals, len(tags), "#03766f"),
                (data.excluded_enclosures, len(by_asset), "#d15e22"),
            ]:
                ax.vlines(
                    minute / 60,
                    0,
                    100 * values / total,
                    color=color,
                    alpha=0.7,
                    linewidth=0.8,
                )
            ax.set(xlim=(0, 24), ylim=(0, 1.05 * ymax), xticks=range(0, 25, 3))
            ax.set_ylabel(label, rotation=0, labelpad=30)
            ax.grid(axis="y", alpha=0.2)
            ax.spines[["top", "right"]].set_visible(False)
        axes[-1, 0].set_xlabel("Hour of operating day   •   timezone unknown")
        pdf.savefig(fig)
        plt.close(fig)
