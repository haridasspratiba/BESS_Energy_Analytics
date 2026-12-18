"""Generate static and interactive BESS analysis visualizations."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns


def _save(fig, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(target, dpi=190, bbox_inches="tight")
    plt.close(fig)
    return target


def create_energy_heatmap(
    daily: pd.DataFrame,
    metric: str,
    output_path: str | Path,
    title: str,
) -> Path:
    pivot = daily.pivot(index="enclosure_id", columns="date", values=metric)
    order = pivot.sum(axis=1, min_count=1).sort_values(ascending=False).index
    pivot = pivot.loc[order]
    height = max(12, min(25, len(pivot) * 0.055))
    fig, ax = plt.subplots(figsize=(13, height))
    sns.heatmap(
        pivot,
        cmap="Greens" if metric.startswith("discharged") else "Blues",
        linewidths=0.08,
        linecolor="white",
        cbar_kws={"label": "Energy (kWh)"},
        ax=ax,
    )
    ax.set_facecolor("#929ea9")
    flags = daily.pivot(
        index="enclosure_id", columns="date", values="quality_status"
    ).loc[order]
    for column, name in enumerate(flags.columns):
        positions = [
            i + 0.5 for i, value in enumerate(flags[name]) if value == "partial"
        ]
        ax.scatter(
            [column + 0.5] * len(positions),
            positions,
            c="#142b46",
            s=5,
            edgecolors="white",
            linewidths=0.3,
        )
    ax.set_title(
        title + "  •  Dot = partial    Gray = unknown",
        fontsize=14,
        weight="bold",
        pad=14,
    )
    ax.set_xlabel("Observed date")
    ax.set_ylabel("BESS enclosure / battery system")
    ax.tick_params(axis="x", rotation=35)
    ax.tick_params(axis="y", labelsize=5)
    fig.tight_layout()
    return _save(fig, output_path)


def create_station_trend(daily_station: pd.DataFrame, output_path: str | Path) -> Path:
    """Plot sampled operating days as grouped bars, without implying continuity."""
    frame = daily_station.sort_values("date").copy()
    positions = range(len(frame))
    width = 0.38
    fig, ax = plt.subplots(figsize=(11, 5.5))
    ax.bar(
        [x - width / 2 for x in positions],
        frame.charged_energy_kwh / 1000,
        width=width,
        label="Charged",
    )
    ax.bar(
        [x + width / 2 for x in positions],
        frame.discharged_energy_kwh / 1000,
        width=width,
        label="Discharged",
    )
    ax.set_title(
        "Daily aggregate enclosure DC energy · observed minutes only",
        fontsize=15,
        weight="bold",
    )
    ax.set_xlabel("Observed date (exports are non-contiguous)")
    ax.set_ylabel("Energy (MWh)")
    ax.set_xticks(list(positions), frame.date.astype(str), rotation=30, ha="right")
    ax.grid(axis="y", alpha=0.25)
    ax.legend(frameon=False)
    fig.tight_layout()
    return _save(fig, output_path)


def create_enclosure_scatter(summary: pd.DataFrame, output_path: str | Path) -> Path:
    fig, ax = plt.subplots(figsize=(8.5, 7))
    sns.scatterplot(
        data=summary,
        x="total_charged_energy_kwh",
        y="total_discharged_energy_kwh",
        hue="dc_input",
        alpha=0.75,
        s=38,
        ax=ax,
    )
    ax.set_title("Enclosure-level cumulative energy", fontsize=14, weight="bold")
    ax.set_xlabel("Total charged energy (kWh)")
    ax.set_ylabel("Total discharged energy (kWh)")
    ax.grid(alpha=0.2)
    ax.legend(title="Inferred DC input", frameon=False)
    fig.tight_layout()
    return _save(fig, output_path)


def create_lowest_chart(
    rankings: pd.DataFrame, metric: str, output_path: str | Path, title: str
) -> Path:
    fig, ax = plt.subplots(figsize=(9, 4.8))
    frame = rankings.sort_values(metric, ascending=True)
    ax.barh(
        range(len(frame)),
        frame[metric] / 1000,
        color="#087b63" if "discharg" in title.lower() else "#3079b8",
    )
    ax.set_yticks(range(len(frame)), frame.enclosure_id)
    ax.invert_yaxis()
    if "coverage_pct" in frame:
        ax.set_yticks(
            range(len(frame)),
            [
                f"{key}  ({pct:.1f}% covered)"
                for key, pct in zip(frame.enclosure_id, frame.coverage_pct)
            ],
        )
    ax.set_title(title, fontsize=14, weight="bold")
    ax.set_xlabel("Energy (MWh)")
    ax.set_ylabel("BESS enclosure")
    ax.grid(axis="x", alpha=0.2)
    fig.tight_layout()
    return _save(fig, output_path)


def create_validation_scatter(
    validation: pd.DataFrame, output_path: str | Path
) -> Path:
    fig, ax = plt.subplots(figsize=(7.5, 7))
    sns.scatterplot(
        data=validation,
        x="measured_mean_kw",
        y="calculated_mean_kw",
        hue="dc_input",
        alpha=0.8,
        s=45,
        ax=ax,
    )
    low = min(validation.measured_mean_kw.min(), validation.calculated_mean_kw.min())
    high = max(validation.measured_mean_kw.max(), validation.calculated_mean_kw.max())
    ax.plot([low, high], [low, high], linestyle="--", linewidth=1, color="black")
    ax.set_title(
        "Mean enclosure-derived vs measured inverter power", fontsize=13, weight="bold"
    )
    ax.set_xlabel("Mean logged DC input power (kW)")
    ax.set_ylabel("Mean summed enclosure power (kW)")
    ax.grid(alpha=0.2)
    ax.legend(title="Inferred DC input", frameon=False)
    fig.tight_layout()
    return _save(fig, output_path)


def create_coverage_chart(summary: pd.DataFrame, output_path: str | Path) -> Path:
    frame = summary.nsmallest(15, "coverage_pct").sort_values("coverage_pct")
    fig, ax = plt.subplots(figsize=(9, 6))
    ax.barh(range(len(frame)), frame.coverage_pct)
    ax.set_yticks(range(len(frame)), frame.enclosure_id)
    ax.set_xlim(0, 100)
    ax.set_title(
        "15 enclosures with lowest measurement coverage", fontsize=13, weight="bold"
    )
    ax.set_xlabel("Valid integrated intervals (%)")
    ax.set_ylabel("BESS enclosure")
    ax.grid(axis="x", alpha=0.2)
    fig.tight_layout()
    return _save(fig, output_path)


def create_interactive_discharge_heatmap(
    daily: pd.DataFrame, output_path: str | Path
) -> Path:
    from html import escape

    from matplotlib.colors import to_hex

    pivot = daily.pivot(
        index="enclosure_id", columns="date", values="discharged_energy_kwh"
    )
    coverage = daily.pivot(index="enclosure_id", columns="date", values="coverage_pct")
    maximum = max(float(pivot.max().max()), 1)
    palette = plt.get_cmap("Greens")
    html = [
        """<!doctype html><meta charset="utf-8"><title>Daily discharge by enclosure</title>
    <style>body{font:15px system-ui;color:#183149;background:#f5f7fb;margin:0}
    main{max-width:1060px;margin:auto;padding:20px}h1{font-size:25px;margin:4px 0}
    header{position:sticky;top:0;background:#f5f7fb;padding:8px 0}
    input,select{padding:9px;border:1px solid #abc;border-radius:6px}
    table{border-spacing:3px;width:100%;font-variant-numeric:tabular-nums}
    th,td{padding:7px 5px;text-align:center;border-radius:4px}th{background:#e5ebf2}
    td{width:17%}small{display:block}tr:hover th{background:#bbd5e7}
    .legend{display:inline-block;width:145px;height:10px;background:linear-gradient(to right,#f7fcf5,#73c476,#00441b)}
    </style><main><header><h1>Daily discharge by enclosure · kWh</h1>
    <p>0 <span class="legend"></span> """
        + f"{maximum:,.1f} kWh"
        + """
    &nbsp; · &nbsp; ● Partial cells show coverage &nbsp; · &nbsp; Gray indicates unknown energy</p>
    <input id="find" placeholder="Find enclosure" aria-label="Find enclosure">
    <select id="filter" aria-label="Filter coverage"><option value="">All enclosures</option>
    <option value="partial">Any partial day</option><option value="unknown">Any unknown day</option></select>
    <span id="count"></span><table><tr><th>Enclosure</th>"""
        + "".join(f"<td>{day}</td>" for day in pivot.columns)
        + "</tr></table></header><table id=grid>"
    ]
    for asset, row in pivot.iterrows():
        cells, flags = [], set()
        for day, value in row.items():
            pct = coverage.loc[asset, day]
            if pd.isna(value):
                cells.append('<td style="background:#d4dbe2">Unknown</td>')
                flags.add("unknown")
                continue
            ratio = value / maximum
            color = to_hex(palette(ratio))
            ink = "white" if ratio > 0.65 else "#12243b"
            marker = ""
            if pct < 100:
                flags.add("partial")
                marker = f"<small>● {pct:.2f}% covered</small>"
            label = "&lt;0.01" if 0 < value < 0.005 else f"{value:,.2f}"
            cells.append(
                f'<td title="{day} · {pct:.2f}% covered" style="background:{color};color:{ink}">{label}{marker}</td>'
            )
        html.append(
            f'<tr class="{" ".join(sorted(flags))}"><th>{escape(asset)}</th>{"".join(cells)}</tr>'
        )
    html.append("""</table></main><script>
    const search=document.querySelector('#find'), select=document.querySelector('#filter');
    function update(){let n=0;for(const row of document.querySelectorAll('#grid tr')){
    row.hidden=!row.cells[0].textContent.toLowerCase().includes(search.value.trim().toLowerCase())
      || (select.value!=='' && !row.classList.contains(select.value));if(!row.hidden)n++}
    document.querySelector('#count').textContent=' '+n+' enclosures'}
    search.oninput=select.onchange=update;update()</script>""")
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("".join(html), encoding="utf-8")
    return target


def create_all_figures(
    daily, station, summary, rankings, validation, output_dir: str | Path
) -> dict[str, Path]:
    out = Path(output_dir)
    return {
        "discharge_heatmap": create_energy_heatmap(
            daily,
            "discharged_energy_kwh",
            out / "daily_discharge_heatmap.png",
            "Daily discharged energy by BESS enclosure",
        ),
        "charge_heatmap": create_energy_heatmap(
            daily,
            "charged_energy_kwh",
            out / "daily_charge_heatmap.png",
            "Daily charged energy by BESS enclosure",
        ),
        "station_trend": create_station_trend(
            station, out / "daily_aggregate_enclosure_dc_energy.png"
        ),
        "enclosure_scatter": create_enclosure_scatter(
            summary, out / "enclosure_charge_vs_discharge.png"
        ),
        "lowest_charge": create_lowest_chart(
            rankings["lowest_charged"],
            "total_energy_kwh",
            out / "lowest_5_charging.png",
            "Five enclosures with lowest charged energy",
        ),
        "lowest_discharge": create_lowest_chart(
            rankings["lowest_discharged"],
            "total_energy_kwh",
            out / "lowest_5_discharging.png",
            "Five enclosures with lowest discharged energy",
        ),
        "validation": create_validation_scatter(
            validation, out / "inverter_power_validation.png"
        ),
        "coverage": create_coverage_chart(summary, out / "enclosure_data_coverage.png"),
        "interactive_heatmap": create_interactive_discharge_heatmap(
            daily, out / "daily_discharge_heatmap.html"
        ),
    }
