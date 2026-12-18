"""Create a findings document from the generated analytical outputs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor


def _add_table(doc: Document, frame: pd.DataFrame, digits: int = 2) -> None:
    table = doc.add_table(rows=1, cols=len(frame.columns))
    table.style = "Light Shading Accent 1"
    for cell, value in zip(table.rows[0].cells, frame.columns):
        cell.text = str(value)
    for _, row in frame.iterrows():
        cells = table.add_row().cells
        for cell, value in zip(cells, row):
            if pd.isna(value):
                cell.text = ""
            elif isinstance(value, (float, np.floating)):
                cell.text = f"{value:,.{digits}f}"
            else:
                cell.text = str(value)


def _add_figure(doc: Document, path: str | Path | None, width: float = 6.4) -> None:
    if path and Path(path).exists():
        doc.add_picture(str(path), width=Inches(width))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER


def generate_findings_report(
    daily: pd.DataFrame,
    station: pd.DataFrame,
    summary: pd.DataFrame,
    rankings: dict[str, pd.DataFrame],
    validation: pd.DataFrame,
    validation_overall: dict[str, float],
    quality: pd.DataFrame,
    topology: pd.DataFrame,
    figures: dict[str, Path],
    output_path: str | Path,
    source_profile: list[dict[str, Any]],
) -> Path:
    """Generate a detailed Word report with tables, figures and caveats."""
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Inches(0.65)
    section.bottom_margin = Inches(0.65)
    section.left_margin = Inches(0.7)
    section.right_margin = Inches(0.7)
    styles = doc.styles
    styles["Normal"].font.name = "Aptos"
    styles["Normal"].font.size = Pt(9)
    styles["Title"].font.name = "Aptos Display"
    styles["Title"].font.size = Pt(25)
    styles["Heading 1"].font.color.rgb = RGBColor(31, 78, 121)

    title = doc.add_heading("BESS Energy Analysis", 0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle = doc.add_paragraph(
        "Battery Energy Storage Station | Findings and analytical outputs"
    )
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle.runs[0].italic = True
    doc.add_paragraph(
        "Energy values in this report "
        "are calculated at the DC enclosure level from the available current and voltage tags."
    )

    total_charge = float(daily["charged_energy_kwh"].sum())
    total_discharge = float(daily["discharged_energy_kwh"].sum())
    observed_dates = sorted(str(value) for value in daily["date"].unique())
    coverage_mean = float(summary["coverage_pct"].mean())
    coverage_median = float(summary["coverage_pct"].median())
    coverage_min = float(summary["coverage_pct"].min())

    doc.add_heading("1. Executive summary", level=1)
    doc.add_paragraph(
        f"The analysis covers {len(topology)} inverters and {summary['enclosure_id'].nunique()} "
        f"battery-system/enclosure identifiers. Observed operating dates total {len(observed_dates)}. "
        f"{', '.join(observed_dates)}. Across these observed windows, calculated energy was "
        f"{total_charge:,.1f} kWh charged and {total_discharge:,.1f} kWh discharged."
    )
    doc.add_paragraph(
        f"Average enclosure interval coverage was {coverage_mean:.2f}% (median "
        f"{coverage_median:.2f}%; minimum {coverage_min:.2f}%). The five lowest-energy "
        "enclosures are listed separately for charge and discharge. Low-energy rankings are "
        "screening results, not proof of equipment faults."
    )
    doc.add_heading("Key findings", level=2)
    min_charge_day = station.loc[station["charged_energy_kwh"].idxmin()]
    max_charge_day = station.loc[station["charged_energy_kwh"].idxmax()]
    min_discharge_day = station.loc[station["discharged_energy_kwh"].idxmin()]
    max_discharge_day = station.loc[station["discharged_energy_kwh"].idxmax()]
    key_findings = [
        f"The exports contain {len(topology)} inverter groups and {len(summary)} battery-system identifiers.",
        (
            f"{int((topology.enclosure_count == 4).sum())} inverters have four enclosure current tags (two per DC input); "
            f"{int((topology.enclosure_count == 6).sum())} have six (three per DC input)."
        ),
        f"The source cadence is one minute across {len(source_profile)} files and {sum(x['rows'] for x in source_profile):,} timestamp rows.",
        (
            f"Aggregate enclosure DC charging ranged from {min_charge_day.charged_energy_kwh / 1000:,.1f} MWh "
            f"({min_charge_day.date}) to {max_charge_day.charged_energy_kwh / 1000:,.1f} MWh "
            f"({max_charge_day.date}); discharging ranged from "
            f"{min_discharge_day.discharged_energy_kwh / 1000:,.1f} MWh ({min_discharge_day.date}) "
            f"to {max_discharge_day.discharged_energy_kwh / 1000:,.1f} MWh ({max_discharge_day.date})."
        ),
        (
            f"The enclosure-derived power cross-check used {validation_overall['paired_readings']:,.0f} paired samples. "
            f"Overall correlation with direct inverter DC input power was "
            f"{validation_overall['overall_correlation']:.4f}; median per-input correlation was "
            f"{validation_overall['median_group_correlation']:.5f}."
        ),
        (
            f"Mean absolute difference in the cross-check was {validation_overall['mean_absolute_error_kw']:.1f} kW; "
            f"the lowest per-input correlation was {validation_overall['minimum_group_correlation']:.3f} and merits review."
        ),
    ]
    for item in key_findings:
        doc.add_paragraph(item, style="List Bullet")

    doc.add_heading("2. Energy tables and charts", level=1)
    doc.add_paragraph("The report covers four measures and views.")
    for item in [
        "Total daily energy charged by each BESS enclosure/battery system.",
        "Total daily energy discharged by each BESS enclosure/battery system.",
        "A daily discharge heatmap covering all enclosures and observed dates.",
        "Separate tables ranking the five lowest-energy enclosures for charging and discharging.",
    ]:
        doc.add_paragraph(item, style="List Bullet")

    doc.add_heading("3. Source data and coverage", level=1)
    source_frame = pd.DataFrame(source_profile)[
        [
            "file",
            "rows",
            "source_columns",
            "start_timestamp",
            "end_timestamp",
            "median_interval_seconds",
        ]
    ]
    _add_table(doc, source_frame, digits=0)
    doc.add_paragraph(
        "Only observed operating dates are included. Missing dates are not interpolated."
    )
    doc.add_heading("3.1 Enclosure topology", level=2)
    topology_summary = (
        topology.groupby("enclosure_count")
        .size()
        .rename("inverter_count")
        .reset_index()
    )
    topology_summary["enclosures_per_dc_input"] = (
        topology_summary["enclosure_count"] // 2
    )
    _add_table(doc, topology_summary)
    doc.add_paragraph(
        "Battery-system tags are grouped by their inverter prefix. Within each inverter, "
        "the inferred mapping links every enclosure to its DC input. "
        "Sign corrections precede power estimation. The mapping is checked against "
        "the direct inverter DC input power tags."
    )
    doc.add_heading("3.2 Data quality", level=2)
    quality_view = quality[
        [
            "file",
            "enclosure_time_rows",
            "missing_current",
            "missing_voltage",
            "missing_derived_power",
            "valid_power_pct",
        ]
    ]
    _add_table(doc, quality_view)
    doc.add_paragraph(
        f"Across all enclosures, mean integrated-interval coverage was {coverage_mean:.2f}%. "
        "Compare coverage across inverter groups before interpreting low totals. "
        "Enclosures can appear to have "
        "low energy simply because some intervals are unavailable."
    )
    _add_figure(doc, figures.get("coverage"), width=6.2)

    doc.add_heading("4. Calculation methodology", level=1)
    doc.add_paragraph(
        "The source provides DC Meter Current (A) for each battery-system identifier and "
        "DC voltage (V) for each inverter's BESS1 and BESS2 DC inputs. For each battery system, "
        "the associated inverter input voltage is applied to its measured current."
    )
    doc.add_paragraph(
        "Enclosure DC power (kW) = DC Meter Current (A) × DC input voltage (V) ÷ 1,000"
    )
    doc.add_paragraph(
        "Positive calculated power is treated as discharge and negative power as charge. "
        "This sign convention is consistent with observed state-of-charge movement and the "
        "direct inverter DC input power measurements."
    )
    doc.add_paragraph(
        "Each timestamp closes one measured minute. Midnight closes the previous operating day. "
        "We divide negative power magnitude and positive power by 60 separately to calculate "
        "charged and discharged kWh. Gaps contribute no estimated energy. "
        "These totals measure DC energy at enclosure level."
    )

    doc.add_heading("5. Daily aggregate enclosure DC energy", level=1)
    station_view = station.copy()
    station_view["charged_MWh"] = station_view["charged_energy_kwh"] / 1000
    station_view["discharged_MWh"] = station_view["discharged_energy_kwh"] / 1000
    station_view = station_view[
        [
            "date",
            "charged_MWh",
            "discharged_MWh",
            "enclosures_reporting",
            "mean_coverage_pct",
        ]
    ]
    _add_table(doc, station_view)
    _add_figure(doc, figures.get("station_trend"), width=6.3)

    doc.add_heading("6. Daily energy by enclosure", level=1)
    doc.add_paragraph(
        f"The detailed daily table contains {len(daily):,} enclosure-date records, "
        f"covering {daily['enclosure_id'].nunique()} enclosures and {daily['date'].nunique()} "
        "observed dates. The complete table is supplied separately as "
        "outputs/tables/daily_enclosure_energy.csv."
    )
    doc.add_heading("6.1 Daily discharged energy heatmap", level=2)
    _add_figure(doc, figures.get("discharge_heatmap"), width=6.5)
    doc.add_paragraph(
        "Each cell represents the integrated discharged energy for one enclosure on one "
        "observed date. Gray cells indicate unknown energy. Dots indicate partial coverage."
    )
    doc.add_heading("6.2 Daily charged energy heatmap", level=2)
    _add_figure(doc, figures.get("charge_heatmap"), width=6.5)
    doc.add_heading("6.3 Enclosure-level charge/discharge comparison", level=2)
    _add_figure(doc, figures.get("enclosure_scatter"), width=6.0)

    doc.add_heading("7. Five enclosures with the lowest energy", level=1)
    doc.add_heading("7.1 Lowest charged energy", level=2)
    charge_view = rankings["lowest_charged"].rename(
        columns={"total_energy_kwh": "total_charged_energy_kWh"}
    )
    _add_table(doc, charge_view.iloc[:, :6])
    _add_figure(doc, figures.get("lowest_charge"), width=6.0)
    doc.add_heading("7.2 Lowest discharged energy", level=2)
    discharge_view = rankings["lowest_discharged"].rename(
        columns={"total_energy_kwh": "total_discharged_energy_kWh"}
    )
    _add_table(doc, discharge_view.iloc[:, :6])
    _add_figure(doc, figures.get("lowest_discharge"), width=6.0)
    doc.add_paragraph(
        "The ranking is based on total energy over the observed dates. It is not normalized "
        "for operating hours, availability, or differences in enclosure configuration. "
        "Review the coverage of each ranked enclosure before interpreting its total."
    )

    doc.add_heading("8. Validation against inverter DC input power", level=1)
    doc.add_paragraph(
        f"Summed enclosure-derived power was compared with the direct BESS1/BESS2 DC input "
        f"power tags for {validation_overall['paired_readings']:,.0f} paired timestamp/input "
        f"observations. Overall Pearson correlation was {validation_overall['overall_correlation']:.4f}; "
        f"median correlation across the {len(validation)} inverter-input groups was "
        f"{validation_overall['median_group_correlation']:.5f}. Mean absolute difference was "
        f"{validation_overall['mean_absolute_error_kw']:.1f} kW and mean signed bias was "
        f"{validation_overall['mean_bias_kw']:.1f} kW."
    )
    _add_figure(doc, figures.get("validation"), width=6.0)
    weakest = validation.nsmallest(5, "correlation")[
        [
            "inverter_id",
            "dc_input",
            "paired_readings",
            "correlation",
            "mean_absolute_error_kw",
            "mean_bias_kw",
        ]
    ]
    doc.add_paragraph("The five lowest-correlation inverter/DC-input groups are:")
    _add_table(doc, weakest)
    doc.add_paragraph(
        "The weakest group should be reviewed before operational conclusions are drawn. "
        "The validation is a consistency check, not proof that every current/voltage mapping "
        "or sensor is fault-free. Mean percentage error is not used because measured power "
        "frequently approaches zero, making percentage errors unstable."
    )

    doc.add_heading("9. Findings and recommended follow-up", level=1)
    findings = [
        "Use the daily enclosure CSV and heatmaps to locate periods of low or changing energy throughput.",
        "Check whether the lowest discharge totals share an inverter restriction.",
        "Investigate missing telemetry before comparing enclosure totals.",
        "Check weak inverter correlations against historian records and electrical drawings.",
        "Confirm the BAT suffix-to-DC-input mapping with the plant's official topology documentation before using the outputs for operational decisions.",
        "Extend the analysis to a continuous period and normalize by availability or operating hours for fairer performance comparisons.",
    ]
    for item in findings:
        doc.add_paragraph(item, style="List Bullet")

    doc.add_heading("10. Limitations", level=1)
    limitations = [
        "The analysis covers sampled dates only. Missing telemetry cannot establish downtime.",
        "Validation measures agreement between signals. Check calibration, physical wiring and polarity with the site.",
        "The one-minute interval-ending convention is inferred from export timing.",
        "Battery-system current is combined with inverter DC-input voltage; the mapping is inferred from the naming/topology pattern and cross-checked against inverter power tags.",
        "Missing current or voltage values reduce the number of integrable intervals. Missing energy is not assumed to be zero.",
        "The lowest five totals are descriptive rankings. A low rank alone cannot establish a fault.",
        "This DC energy report supports screening only. Contractual availability, capacity, battery state of health, certified efficiency, warranty outcomes and revenue impacts require independent evidence.",
    ]
    for item in limitations:
        doc.add_paragraph(item, style="List Bullet")

    doc.add_heading("11. Deliverable files", level=1)
    for item in [
        "outputs/tables/daily_enclosure_energy.csv – daily charge/discharge by enclosure.",
        "outputs/tables/enclosure_energy_summary.csv – cumulative energy and coverage by enclosure.",
        "outputs/tables/lowest_charged_enclosures.csv and lowest_discharged_enclosures.csv – lowest five totals in each direction.",
        "outputs/tables/inverter_power_validation.csv – inverter/DC-input consistency checks.",
        "outputs/figures/ – static figures and the interactive HTML discharge heatmap.",
    ]:
        doc.add_paragraph(item, style="List Bullet")

    # Footer
    for sec in doc.sections:
        footer = sec.footer.paragraphs[0]
        footer.text = "BESS Energy Analysis"
        footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


def append_engineering(root, data):
    """Add the same measured evidence used by the performance view."""
    path = Path(root) / "reports/BESS_Findings_Report.docx"
    doc = Document(path)
    extra = data["extra"]

    def add(rows):
        _add_table(doc, pd.DataFrame(rows))

    doc.add_page_break()
    doc.add_heading("Meter comparisons", level=1)
    doc.add_paragraph(
        "Each boundary uses its own simultaneous equipment and time pairs. The downstream meter sets the direction. Δ is downstream minus upstream. Matched energy share uses the downstream meter in that direction."
    )
    meters = [x for x in extra["meters"] if x["screen"] == "downstream"]
    add(
        [
            {
                "Boundary": x["boundary"],
                "Mode": x["direction"],
                "From MWh": x["from_mwh"],
                "To MWh": x["to_mwh"],
                "Δ MWh": x["to_minus_from_mwh"],
            }
            for x in meters
        ]
    )
    for x in meters:
        if x["warning"]:
            doc.add_paragraph(
                f"AC / logged DC = {x['to_over_from_pct']:.2f}%. " + x["warning"]
            )
        if "station" in x["boundary"] and x["coverage_pct"] is not None:
            doc.add_paragraph(
                f"Station {x['direction']} comparison covers {x['included_minutes']:,}/{x['reference_minutes']:,} minutes ({x['coverage_pct']:.2f}%) and {x['matched_reference_energy_pct']:.2f}% of directional MWh. Every PCS must report at the same time. This subset may not represent the full period."
            )
    doc.add_heading("Exploratory station energy ratios", level=2)
    doc.add_paragraph(
        "Start SOC excludes the preceding minute. The end reading closes the last interval. Timezone unconfirmed. Extended windows overlap candidates. These measurements cannot certify round-trip efficiency."
    )
    add(
        [
            {
                "Start": a[:16],
                "End": b[:16],
                "Window": "Extended" if x else "Candidate",
                "In MWh": c,
                "Out MWh": d,
                "Ratio %": ratio,
            }
            for a, b, _, _, c, d, ratio, x in extra["cycles"]
        ]
    )
    doc.add_page_break()
    doc.add_heading("Investigation evidence", level=1)
    for row in extra["channel_states"]:
        if row["minutes"] > 1 and abs(row["mean_logged_kw"] - row["mean_vi_kw"]) > 100:
            doc.add_paragraph(
                f"{row['dc_input_id']} · {row['minutes']} minutes from {row['start']} through {row['end']}. {row['raw_v']:.2f} V × {row['raw_a']:.2f} A / 1,000 = {row['mean_vi_kw']:.2f} kW. The logged mean was {row['mean_logged_kw']:.2f} kW ({row['logged_mwh']:.2f} MWh). Suspected telemetry inconsistency. Neither delivery nor loss is established."
            )
    w = extra["weakest"]
    doc.add_paragraph(
        f"Weakest comparison · {w['inverter_id']} input {w['dc_input']}, correlation {w['correlation']:.4f}, MAE {w['mean_absolute_error_kw']:.2f} kW and calculated minus logged bias {w['mean_bias_kw']:.2f} kW. Check scaling, offsets and sensor calibration even where correlation is high."
    )
    doc.add_heading("Dispatch tracking", level=2)
    doc.add_paragraph(
        "External active power setpoints are compared with measured station active power at matched timestamps. Absolute requests above 20 MW qualify. The positive shortfall proxy precedes contractual response-time allowances, ramp-rate tolerances and approved operating exclusions."
    )
    add(
        [
            {
                "Direction": r["direction"],
                "Minutes": r["minutes"],
                "Delivery %": r["delivery_pct"],
                "MAE MW": r["mae_mw"],
                "Gap MWh": r["shortfall_mwh"],
            }
            for r in extra["directions"]
        ]
    )
    for day, n, k in extra["reverse"]:
        if n:
            doc.add_paragraph(
                f"{day} · {int(n)} opposite-sign minutes, including {int(k)} within 1 MW of zero. Check timing and ramp constraints before interpreting direction."
            )
    doc.add_heading("Configuration-matched peers", level=2)
    for r in pd.read_csv(
        root / "investigations/full_capability_daily.csv"
    ).itertuples():
        if r.matched_minutes:
            doc.add_paragraph(
                f"{r.asset_id} · {r.operating_day} only. Below the median in {int(r.below_peer_minutes)} of {r.matched_minutes} qualifying minutes. Target and peer medians were {r.actual_median_kw:.2f} and {r.peer_median_kw:.2f} kW. Relative deficit {r.below_median_pct:.2f}%. Enclosure count cannot verify equal ratings. Check alarms, limits, dispatch restrictions and maintenance records."
            )
    doc.save(path)
