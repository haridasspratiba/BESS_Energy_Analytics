"""Descriptive signal profiles. No engineering corrections or imputation."""

from pathlib import Path

import numpy as np
import pandas as pd

from .timing import POWER, REQUEST


def classify(power, idle_kw):
    if not np.isfinite(idle_kw) or idle_kw < 0:
        raise ValueError("Use a finite, nonnegative station idle threshold")
    return np.select(
        [~np.isfinite(power), power < -idle_kw, power > idle_kw],
        ["unknown", "charge", "discharge"],
        default="idle",
    )


def describe(x):
    v = x[np.isfinite(x)]
    n = v.size
    missing = int(np.isnan(x).sum())
    result = {
        "expected": len(x),
        "valid": n,
        "missing": missing,
        "missing_pct": 100 * missing / len(x),
        "infinite": len(x) - n - missing,
        "nonfinite_pct": 100 * (len(x) - n) / len(x),
    }
    if not n:
        return dict(**result, distinct=0, constant=False)
    unique, counts = np.unique(v, return_counts=True)
    q = np.percentile(v, [1, 5, 25, 50, 75, 95, 99])
    mean = v.mean()
    sd = v.std(ddof=1) if n > 1 else np.nan
    skew = np.nan
    if n > 2 and len(unique) > 1 and sd > 0:
        skew = n / ((n - 1) * (n - 2)) * np.sum(((v - mean) / sd) ** 3)
    return dict(
        **result,
        distinct=len(unique),
        constant=len(unique) == 1,
        min=unique[0],
        max=unique[-1],
        mean=mean,
        median=q[3],
        std=sd,
        variance=sd**2,
        p1=q[0],
        p5=q[1],
        p25=q[2],
        p75=q[4],
        p95=q[5],
        p99=q[6],
        iqr=q[4] - q[2],
        skewness=skew,
        zero_pct=100 * np.mean(v == 0),
        negative_pct=100 * np.mean(v < 0),
        modal_value_pct=100 * counts.max() / n,
    )


def dynamics(x, adjacent):
    finite = np.isfinite(x)
    pairs = adjacent & finite[1:] & finite[:-1]
    delta = x[1:][pairs] - x[:-1][pairs]
    same = pairs & (x[1:] == x[:-1])
    edges = np.r_[0, np.flatnonzero(~same) + 1, len(x)]
    lengths = np.diff(edges)
    longest = int(lengths.max()) if finite.any() else 0
    start = int(edges[np.argmax(np.where(finite[edges[:-1]], lengths, 0))])
    stats = {
        "longest_run_index": start if longest else None,
        "adjacent_pairs": len(delta),
        "repeated_runs": int((lengths > 1).sum()),
        "longest_equal_minutes": longest,
        "unchanged_pct": 100 * same.sum() / len(delta) if len(delta) else np.nan,
    }
    if not len(delta):
        return stats, np.array([], dtype=int)
    absolute = np.abs(delta)
    threshold = 3 * np.percentile(absolute, 99)
    hits = np.flatnonzero(pairs)[absolute > threshold] + 1
    stats.update(
        mean_delta=delta.mean(),
        mean_abs_delta=absolute.mean(),
        min_delta=delta.min(),
        max_delta=delta.max(),
        peak_abs_change_per_minute=absolute.max(),
        jump_threshold=threshold,
        abrupt_changes=len(hits),
    )
    return stats, hits


def precision(v):
    v = v[np.isfinite(v)]
    if not len(v):
        return {}
    gaps = np.diff(np.unique(v))
    return {
        "min_distinct_step": gaps.min() if gaps.size else np.nan,
        "integer_pct": 100 * np.mean(v == np.rint(v)),
        "rounded_2dp_pct": 100 * np.mean(np.abs(v - v.round(2)) <= 1e-6),
        "count_65535": int((v == 65535).sum()),
        "count_65_535": int(np.isclose(v, 65.535, rtol=0, atol=1e-5).sum()),
        "count_minus_9999": int((v == -9999).sum()),
        "p95_abs": np.percentile(np.abs(v), 95),
    }


def compare_pairs(raw, mapping):
    def score(a, b, label, asset):
        valid = np.isfinite(a) & np.isfinite(b)
        x, y = a[valid], b[valid]
        corr = np.corrcoef(x, y)[0, 1] if len(x) > 1 and x.std() and y.std() else np.nan
        return {
            "asset_id": asset,
            "comparison": label,
            "pairs": len(x),
            "correlation": corr,
            "mean_abs_error_kw": np.abs(x - y).mean() if len(x) else np.nan,
        }

    station = raw[POWER].to_numpy(float)
    yield score(station, raw[REQUEST].to_numpy(float), "station_vs_request", "BESS")
    ac = raw.filter(like="Power Inverter AC (kW) [").to_numpy(float)
    yield score(station, ac.sum(axis=1), "station_vs_all_pcs_ac", "BESS")
    for pcs in mapping.pcs_id.unique():
        suffix = f" [Battery Inverter {pcs}]"
        for i in (1, 2):
            voltage = raw[f"DC voltage of the BESS{i} (Vdc)" + suffix].to_numpy(float)
            current = raw[f"DC Current bus {i} (A)" + suffix].to_numpy(float)
            power = raw[f"BESS{i} DC Input Power (kW)" + suffix].to_numpy(float)
            yield score(
                power, voltage * current / 1000, "logged_dc_vs_bus_vi", f"{pcs}-BESS{i}"
            )


def summarize(frame, keys):
    counts = frame.groupby(keys)[["expected", "valid", "missing", "infinite"]].sum()
    counts["finite_pct"] = 100 * counts.valid / counts.expected
    return counts.reset_index()


def profile_signals(raw, catalog, output, idle_kw=1000):
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    tags = catalog["signal_dictionary"].copy()
    mapping = catalog["equipment_mapping"]
    clock = raw.Timestamp
    days = (clock - pd.Timedelta(minutes=1)).dt.strftime("%Y-%m-%d")
    adjacent = clock.diff().dt.total_seconds().eq(60).to_numpy()[1:]
    power = raw[POWER].to_numpy(float)
    modes = classify(power, idle_kw)
    sensitivity = []
    for limit in sorted({idle_kw / 2, idle_kw, idle_kw * 2}):
        sensitivity.append(
            dict(
                idle_kw=limit,
                selected=limit == idle_kw,
                **pd.Series(classify(power, limit)).value_counts().to_dict(),
            )
        )
    pd.DataFrame(sensitivity).fillna(0).to_csv(
        out / "mode_sensitivity.csv", index=False
    )
    pd.DataFrame(
        {"timestamp": clock, "operating_day": days, "station_kw": power, "mode": modes}
    ).to_csv(out / "station_modes.csv", index=False)
    groups = {
        "day": days.to_numpy(),
        "mode": modes,
        "file": raw._source_file.to_numpy(),
    }
    masks = {
        key: [(g, np.flatnonzero(vals == g)) for g in np.unique(vals)]
        for key, vals in groups.items()
    }
    profiles, slices, jumps = [], {key: [] for key in groups}, []
    for row in tags.itertuples(index=False):
        x = raw[row.original_tag].to_numpy(float)
        stats, hits = dynamics(x, adjacent)
        first = stats.pop("longest_run_index")
        if first is not None:
            stats.update(
                longest_run_start=clock.iloc[first],
                longest_run_end=clock.iloc[first + stats["longest_equal_minutes"] - 1],
                longest_run_value=x[first],
            )
        profiles.append({**describe(x), **precision(x), **stats})
        for i in hits:
            jumps.append(
                (
                    row.asset_id,
                    row.signal,
                    clock.iloc[i],
                    x[i - 1],
                    x[i],
                    x[i] - x[i - 1],
                )
            )
        for key, parts in masks.items():
            for label, indices in parts:
                subset = x[indices]
                info = describe(subset)
                if key == "file":
                    info.update(precision(subset))
                slices[key].append(
                    dict(
                        asset_id=row.asset_id, signal=row.signal, **{key: label}, **info
                    )
                )
    pd.DataFrame(
        jumps,
        columns=[
            "asset_id",
            "signal",
            "timestamp",
            "before",
            "after",
            "change_per_minute",
        ],
    ).to_csv(out / "abrupt_changes.csv", index=False)
    signals = pd.concat([tags.reset_index(drop=True), pd.DataFrame(profiles)], axis=1)
    sizes = mapping.groupby("pcs_id").size()
    signals["pcs_id"] = signals.asset_path.str.split(" / ").str[2]
    signals["pcs_size"] = signals.pcs_id.map(sizes).fillna(0).astype(int)
    peers = signals.groupby(["signal", "pcs_size"])
    signals["peer_median_p95_abs"] = peers.p95_abs.transform("median")
    signals["scale_ratio"] = signals.p95_abs / signals.peer_median_p95_abs.replace(
        0, np.nan
    )
    signals["peer_median_mean"] = peers["mean"].transform("median")
    signals["mean_minus_peer"] = signals["mean"] - signals.peer_median_mean
    signals["scale_review"] = (signals.scale_ratio < 0.5) | (signals.scale_ratio > 2)
    signals.to_csv(out / "signal_profile.csv", index=False)
    for key, records in slices.items():
        frame = pd.DataFrame(records)
        expected = signals.set_index(["asset_id", "signal"])[
            ["expected", "valid", "missing", "infinite"]
        ]
        totals = frame.groupby(["asset_id", "signal"])[list(expected)].sum()
        if not expected.sort_index().equals(totals.sort_index()):
            raise ValueError(f"Signal counts do not reconcile by {key}")
        frame.to_csv(out / f"{key}_signal_profile.csv", index=False)
        summarize(frame, key).to_csv(out / f"{key}_completeness.csv", index=False)
    assets = summarize(signals, ["level", "asset_id"])
    # The three direct measurements for each DC input are also recorded under its PCS.
    dc = signals[signals.signal.str.match(r"^(?:bus|dc_input)_[12]_")].copy()
    dc["asset_id"] = dc.pcs_id + "-BESS" + dc.signal.str.extract(r"([12])")[0]
    dc["level"] = "dc_input"
    dc["parent_id"] = dc.pcs_id
    dc["asset_path"] = dc.asset_path + " / " + dc.asset_id
    dc.to_csv(out / "dc_input_signal_profile.csv", index=False)
    pd.concat([assets, summarize(dc, ["level", "asset_id"])]).to_csv(
        out / "asset_profile.csv", index=False
    )
    pd.DataFrame(compare_pairs(raw, mapping)).to_csv(
        out / "paired_signals.csv", index=False
    )
    plot_distributions(raw, tags, modes, out / "distributions.pdf", idle_kw)


def plot_distributions(raw, tags, modes, path, idle_kw):
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    colors = {"charge": "#13776e", "idle": "#64748b", "discharge": "#c05621"}
    with PdfPages(path) as pdf:
        for page, (signal, group) in enumerate(tags.groupby("signal"), 1):
            data = raw[group.original_tag].to_numpy(float)
            finite = data[np.isfinite(data)]
            fig, (hist, box) = plt.subplots(2, 1, figsize=(10, 7.5))
            fig.subplots_adjust(
                left=0.15, right=0.94, bottom=0.18, top=0.82, hspace=0.7
            )
            fig.text(
                0.06,
                0.94,
                f"STATION OPERATING MODES     /     {page:02d}",
                color="#13776e",
                weight="bold",
            )
            fig.text(
                0.06,
                0.875,
                signal.replace("_", " ").capitalize() + f"   ({group.unit.iloc[0]})",
                fontsize=20,
                color="#162c43",
            )
            if finite.size:
                lo, hi = np.percentile(finite, [0.5, 99.5])
                if hi == lo:
                    lo, hi = lo - 1, hi + 1
                bins = np.linspace(lo, hi, 51)
                for pos, (mode, color) in enumerate(colors.items(), 1):
                    v = data[modes == mode]
                    v = v[np.isfinite(v)]
                    if not len(v):
                        continue
                    counts, _ = np.histogram(v, bins=bins)
                    hist.stairs(
                        100 * counts / len(v),
                        bins,
                        color=color,
                        linewidth=1.8,
                        label=f"{mode.title()}   {len(v):,}",
                    )
                    q = np.percentile(v, [0, 25, 50, 75, 100])
                    box.bxp(
                        [dict(zip(["whislo", "q1", "med", "q3", "whishi"], q))],
                        positions=[pos],
                        vert=False,
                        showfliers=False,
                        patch_artist=True,
                        boxprops={"facecolor": color, "alpha": 0.65},
                        manage_ticks=False,
                        medianprops={"color": "#162c43", "linewidth": 2},
                    )
                if hist.get_legend_handles_labels()[0]:
                    hist.legend(frameon=False, ncol=3, fontsize=9)
            box.set_yticks([1, 2, 3], ["Charge", "Idle", "Discharge"])
            hist.set_ylabel("Readings per bin (%)")
            hist.set_xlabel(
                "Central 99% of readings   /   legend shows finite sample counts"
            )
            box.set_xlabel(
                "Full range   /   box spans the middle 50%, line marks the median"
            )
            for ax in (box, hist):
                ax.spines[["top", "right"]].set_visible(False)
                ax.grid(axis="x", alpha=0.15)
            fig.text(
                0.06,
                0.055,
                f"{len(group)} tags pooled   •   Idle within ±{idle_kw:g} kW of station power"
                "   •   Unknown mode excluded",
                color="#435468",
            )
            pdf.savefig(fig)
            plt.close(fig)
