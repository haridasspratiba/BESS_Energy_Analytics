"""Directional measurement comparisons on matched equipment-minute keys."""

import numpy as np
import pandas as pd

from .kpi_common import ID, MIN, T, runs, save

BOUNDARIES = [
    "Enclosure DC to bus VI",
    "Bus VI to logged DC",
    "Logged DC to PCS AC",
    "PCS AC to measured station",
]
CAUTION = (
    "Unresolved: discharge-side AC energy exceeds corresponding logged DC energy. "
    "Check meter scaling, synchronization, measurement boundaries, signal processing and sensor calibration before interpreting conversion efficiency."
)


def percent(value, reference):
    return (
        100 * value / reference if np.isfinite(reference) and reference > 0 else np.nan
    )


def compare(
    left, right, boundary, sign, *, floor=None, screen="downstream", common=None
):
    """Project both powers onto the reference direction. Preserve reverse contributions."""
    if not left.index.equals(right.index) or not left.index.is_unique:
        raise ValueError("Misaligned or duplicate meter rows")
    x, y = left * sign, right * sign
    reference = np.isfinite(y) & y.gt(0)
    paired = reference & np.isfinite(x)
    use = paired.copy()
    if common is not None:
        use &= common
    if floor is not None:
        use &= x.gt(floor) & y.gt(floor)
    a, b = x[use], y[use]
    start, end = a.sum(min_count=1) / 60000, b.sum(min_count=1) / 60000
    delta = end - start
    possible = y[reference].sum(min_count=1) / 60000
    n = int(use.sum())
    return {
        "boundary": BOUNDARIES[boundary],
        "direction": "charge" if sign < 0 else "discharge",
        "screen": screen,
        "threshold_kw": floor,
        "from_mwh": start,
        "to_mwh": end,
        "from_magnitude_mwh": a.abs().sum(min_count=1) / 60000,
        "from_reverse_mwh": (-a.clip(upper=0)).sum(min_count=1) / 60000,
        "to_minus_from_mwh": delta,
        "absolute_net_mwh": abs(delta),
        "sum_interval_absolute_mwh": (b - a).abs().sum(min_count=1) / 60000,
        "difference_pct_of_to": percent(delta, end),
        "to_over_from_pct": percent(end, start),
        "included_minutes": n,
        "reference_minutes": int(reference.sum()),
        "excluded_minutes": int(reference.sum()) - n,
        "idle_from_minutes": int((paired & x.eq(0)).sum()),
        "opposite_minutes": int((paired & x.lt(0)).sum()),
        "missing_from_minutes": int((reference & ~paired).sum()),
        "reference_idle": int(y.eq(0).sum()),
        "reference_missing": int(y.isna().sum()),
        "coverage_pct": percent(n, reference.sum()),
        "reference_mwh": possible,
        "matched_reference_energy_pct": percent(end, possible),
        "warning": CAUTION if boundary == 2 and sign == 1 and end > start else "",
    }


def state_flags(frame, j, operating_fraction=0.2):
    """Low residual V alone is not a failure. Require corroborating evidence."""
    v = frame[f"raw_dc_input_{j}_voltage"]
    i = frame[f"raw_bus_{j}_current"]
    kw = frame[f"raw_dc_input_{j}_power"]
    vi = v * i / 1000
    operating = frame.raw_pcs_ac_power.abs().gt(100) & v.gt(0)
    typical = v.where(operating).groupby(frame[ID]).transform("median")
    stopped = frame.raw_pcs_capability.eq(0) & frame.raw_pcs_ac_power.eq(0)
    low = v.gt(0) & v.lt(typical * operating_fraction)
    conflict = (kw - vi).abs().gt(100) | i.abs().gt(100)
    flag = low & stopped & conflict
    return pd.DataFrame(
        {
            "raw_v": v,
            "raw_a": i,
            "logged_kw": kw,
            "vi_kw": vi,
            "discrepancy_kw": kw - vi,
            "operating_median_v": typical,
            "suspect": flag,
        }
    )


def review(out, p, s, inputs, m, b, e, options=None):
    opts = options or {}
    floor = float(opts.get("comparison_kw", 100))
    fraction = float(opts.get("low_voltage_fraction", 0.2))
    if not (0 < fraction < 1 and 0 < floor < np.inf):
        raise ValueError("Invalid diagnostic limits")
    if p.duplicated([ID, T]).any() or s[T].duplicated().any():
        raise ValueError("Duplicate meter minute")
    tables = []
    audits = []
    bad = pd.Series(False, index=p.index)
    mapping = m.drop_duplicates("dc_input_id").set_index("dc_input_id").bcpc_id
    strings = b.set_index([ID, T]).closed_strings
    limits = [k for k in p if k.startswith("raw_module_") and k.endswith("_limit")]
    for j in (1, 2):
        ids = p[ID] + f"-BESS{j}"
        v = p[f"dc_input_{j}_voltage"]
        amps = inputs.reindex(pd.MultiIndex.from_arrays([ids, p[T]])).to_numpy()
        tables.append(
            pd.DataFrame(
                {
                    "enclosure": v * amps / 1000,
                    "bus": v * p[f"bus_{j}_current"] / 1000,
                    "logged": p[f"dc_input_{j}_power"],
                }
            )
        )
        check = state_flags(p, j, fraction)
        bad |= check.suspect
        frozen = check.raw_v.groupby(runs(p, check.raw_v)).transform("size")
        a = check[check.suspect].copy()
        a["dc_input_id"] = ids.loc[a.index]
        a[T] = p.loc[a.index, T]
        a[ID] = p.loc[a.index, ID]
        a["source_file"] = p.loc[a.index, "source_file"]
        a["source_row"] = p.loc[a.index, "source_row"]
        a["bcpc_id"] = a.dc_input_id.map(mapping)
        a["closed_strings"] = strings.reindex(
            pd.MultiIndex.from_frame(a[["bcpc_id", T]])
        ).to_numpy()
        a["voltage_run_minutes"] = frozen.loc[a.index]
        a["capability_pct"] = p.loc[a.index, "raw_pcs_capability"]
        a["ac_kw"] = p.loc[a.index, "raw_pcs_ac_power"]
        a["reason"] = (
            "Low positive voltage with stopped PCS and inconsistent VI or current. Suspected telemetry inconsistency requiring engineering validation."
        )
        for col in limits:
            a[col] = p.loc[a.index, col]
        a["suspected_sentinel"] = a[limits].eq(65535).any(axis=1)
        audits.append(a)
    audit = pd.concat(audits, ignore_index=True)
    save(out, "channel_review", audit)
    save(
        out,
        "logged_dc_sensitivity",
        pd.DataFrame(
            [
                {
                    "scope": name,
                    "valid_input_minutes": int(y.count()),
                    "charge_mwh": -y.clip(upper=0).sum(min_count=1) / 60000,
                    "discharge_mwh": y.clip(lower=0).sum(min_count=1) / 60000,
                }
                for name, y in [
                    (
                        "raw",
                        pd.concat([p.raw_dc_input_1_power, p.raw_dc_input_2_power]),
                    ),
                    ("screened", pd.concat([p.dc_input_1_power, p.dc_input_2_power])),
                    (
                        "without_suspect_pcs",
                        pd.concat(
                            [
                                p.raw_dc_input_1_power.mask(bad),
                                p.raw_dc_input_2_power.mask(bad),
                            ]
                        ),
                    ),
                ]
            ]
        ),
    )
    if not audit.empty:
        keys = ["dc_input_id", "raw_v", "raw_a"]
        audit = audit.sort_values(["dc_input_id", T])
        audit["episode"] = (
            audit[keys].ne(audit[keys].shift()).any(axis=1) | audit[T].diff().ne(MIN)
        ).cumsum()
        grouped = audit.groupby(keys + ["episode"], dropna=False)
        summary = grouped.agg(
            start=(T, "min"),
            end=(T, "max"),
            minutes=(T, "size"),
            mean_vi_kw=("vi_kw", "mean"),
            mean_logged_kw=("logged_kw", "mean"),
            sentinel_minutes=("suspected_sentinel", "sum"),
        )
        summary["logged_mwh"] = grouped.logged_kw.sum(min_count=1) / 60000
        summary["calculated_mwh"] = grouped.vi_kw.sum(min_count=1) / 60000
        save(out, "channel_states", summary.reset_index())
    # Secondary sensitivity only. Retain the primary enclosure totals.
    excluded = pd.MultiIndex.from_frame(e[["dc_input_id", T]]).isin(
        pd.MultiIndex.from_frame(audit[["dc_input_id", T]])
    )
    save(
        out,
        "enclosure_sensitivity",
        pd.DataFrame(
            [
                {
                    "scope": label,
                    "valid_minutes": int(part.power_kw.count()),
                    "charge_mwh": -part.power_kw.clip(upper=0).sum(min_count=1) / 60000,
                    "discharge_mwh": part.power_kw.clip(lower=0).sum(min_count=1)
                    / 60000,
                }
                for label, part in [
                    ("primary", e),
                    ("without_flagged_channels", e.loc[~excluded]),
                ]
            ]
        ),
    )
    both = pd.concat(tables, ignore_index=True)
    dc = p.dc_input_1_power + p.dc_input_2_power
    raw = p.raw_dc_input_1_power + p.raw_dc_input_2_power
    ac = p.pcs_ac_power
    total = s[T].map(p.groupby(T).pcs_ac_power.sum(min_count=m.pcs_id.nunique()))
    rows = []
    for k, (x, y) in enumerate(
        [
            (both.enclosure, both.bus),
            (both.bus, both.logged),
            (dc, ac),
            (total, s.station_active_power),
        ]
    ):
        for sign in (-1, 1):
            rows.append(compare(x, y, k, sign))
            rows.append(compare(x, y, k, sign, floor=floor, screen="same_direction"))
    for sign in (-1, 1):
        for name, x in [("raw", raw), ("raw_without_suspect", raw.mask(bad))]:
            rows.append(compare(x, p.raw_pcs_ac_power, 2, sign, screen=name))
            rows.append(
                compare(
                    x, p.raw_pcs_ac_power, 2, sign, screen=name + "_same", floor=floor
                )
            )
    save(out, "meter_windows", pd.DataFrame(rows))
    evidence = []
    for asset, idx in p.groupby(ID).groups.items():
        for sign in (1, -1):
            evidence.append(
                dict(asset_id=asset, **compare(dc.loc[idx], ac.loc[idx], 2, sign))
            )
    contribution = pd.DataFrame(evidence)
    contribution["rank_by_absolute_net"] = contribution.groupby(
        "direction"
    ).absolute_net_mwh.rank(ascending=False, method="min")
    save(
        out,
        "pcs_discrepancy",
        contribution.sort_values(["direction", "rank_by_absolute_net"]),
    )
    shifts = {}
    for lag in range(-2, 3):
        shifts[lag] = dc.shift(-lag).where(
            p[ID].eq(p[ID].shift(-lag)) & (p[T].shift(-lag) - p[T]).eq(lag * MIN)
        )
    common = pd.DataFrame(shifts).notna().all(axis=1) & ac.notna()
    sensitivity = []
    for sign in (-1, 1):
        for threshold in sorted({0, 50, floor, 250, 500}):
            fixed = (
                common
                & (ac * sign > threshold)
                & (pd.DataFrame(shifts) * sign > threshold).all(axis=1)
            )
            for lag, x in shifts.items():
                sensitivity.append(
                    dict(
                        dc_offset_min=lag,
                        **compare(
                            x,
                            ac,
                            2,
                            sign,
                            screen="common_all_offsets",
                            floor=threshold,
                            common=fixed,
                        ),
                    )
                )
    save(out, "meter_offsets", pd.DataFrame(sensitivity))
