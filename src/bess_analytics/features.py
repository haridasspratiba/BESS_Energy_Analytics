"""Measured-only features from a fixed Silver snapshot."""

import json
from pathlib import Path

import numpy as np
import pandas as pd


def ramp(frame, column):
    groups = frame.groupby("asset_id", sort=False)
    return groups[column].diff().where(groups.timestamp.diff().eq(pd.Timedelta("1min")))


def build_features(root="outputs/layers", output="outputs/features"):
    root, out = Path(root), Path(output)
    snapshot = root / (root / "LATEST").read_text().strip()
    out.mkdir(parents=True, exist_ok=True)
    m = pd.read_csv(snapshot / "equipment_mapping.csv")
    pcs = pd.read_parquet(snapshot / "silver/pcs.parquet")
    station = pd.read_parquet(snapshot / "silver/station.parquet")
    bcpc = pd.read_parquet(snapshot / "silver/bcpc.parquet")
    e = pd.read_parquet(snapshot / "silver/enclosure.parquet")
    refs = []
    for j in (1, 2):
        f = pcs[
            [
                "timestamp",
                "asset_id",
                f"dc_input_{j}_voltage",
                f"bus_{j}_current",
                f"dc_input_{j}_power",
            ]
        ].copy()
        f.columns = [
            "timestamp",
            "pcs_id",
            "voltage_v",
            "bus_current_a",
            "logged_power_kw",
        ]
        f["dc_input_id"] = f.pcs_id + f"-BESS{j}"
        refs.append(f)
    inputs = pd.concat(refs)
    e = e.merge(
        inputs[["timestamp", "dc_input_id", "voltage_v"]],
        on=["timestamp", "dc_input_id"],
        validate="many_to_one",
    )
    e["power_kw"] = (e.enclosure_current * e.voltage_v / 1000).where(e.energy_eligible)
    e["charge_kw"], e["discharge_kw"] = (
        -e.power_kw.clip(upper=0),
        e.power_kw.clip(lower=0),
    )
    e["charge_kwh"], e["discharge_kwh"] = e.charge_kw / 60, e.discharge_kw / 60
    e["throughput_kwh"] = e.charge_kwh + e.discharge_kwh
    e["mode"] = np.select(
        [e.power_kw.isna(), e.power_kw < -5, e.power_kw > 5],
        ["unknown", "charge", "discharge"],
        default="idle",
    )
    e["soc_change_pp"] = ramp(e, "enclosure_soc")
    e["cell_spread_v"] = (e.cell_voltage_max - e.cell_voltage_min).where(
        e.spread_eligible
    )
    group = e.groupby(["timestamp", "dc_input_id"])
    total = group.enclosure_current.transform("sum").where(
        group.enclosure_current.transform("count")
        == group.enclosure_current.transform("size")
    )
    count = group.enclosure_current.transform("size")
    e["share_eligible"] = (
        total.abs().ge(50)
        & total.notna()
        & (total * e.enclosure_current)
        .gt(0)
        .groupby([e.timestamp, e.dc_input_id])
        .transform("all")
    )
    e["current_share"] = (e.enclosure_current / total).where(e.share_eligible)
    e["equal_peer_share"] = 1 / count
    e["share_deviation"] = e.current_share - e.equal_peer_share
    e["soc_band"] = pd.cut(
        e.enclosure_soc,
        [-0.001, 10, np.nextafter(90.0, 0.0), 100],
        labels=["low", "middle", "high"],
    )
    e["current_band"] = pd.cut(
        e.enclosure_current.abs(),
        [-0.001, 5, 100, np.inf],
        labels=["small", "moderate", "large"],
    )
    e["enclosures_per_pcs"] = e.pcs_id.map(m.groupby("pcs_id").size())
    e["soc_low"] = e.enclosure_soc.le(10).where(e.enclosure_soc.notna())
    e["soc_high"] = e.enclosure_soc.ge(90).where(e.enclosure_soc.notna())
    daily = e.groupby(["asset_id", "operating_day"]).agg(
        observed_minutes=("timestamp", "size"),
        soc_minutes=("enclosure_soc", "count"),
        soc_min=("enclosure_soc", "min"),
        soc_max=("enclosure_soc", "max"),
        first_measured_soc=("enclosure_soc", "first"),
        last_measured_soc=("enclosure_soc", "last"),
        low_soc_minutes=("soc_low", lambda s: s.sum(min_count=1)),
        high_soc_minutes=("soc_high", lambda s: s.sum(min_count=1)),
    )
    daily["soc_swing_pp"] = daily.soc_max - daily.soc_min
    daily.to_csv(out / "daily_soc.csv")
    nominal = m.groupby("bcpc_id").inferred_strings_bcpc.first()
    bcpc["nominal_strings"] = bcpc.asset_id.map(nominal)
    bcpc["string_deficit"] = bcpc.nominal_strings - bcpc.closed_strings
    bcpc["fraction_connected"] = bcpc.closed_strings / bcpc.nominal_strings
    bcpc["strings_eligible"] = bcpc.closed_strings.notna()
    pcs["capability_deficit_pp"] = 100 - pcs.pcs_capability
    pcs["restricted_minute"] = pcs.pcs_capability.lt(100).where(
        pcs.pcs_capability.notna()
    )
    for key in ("voltage", "current", "power"):
        a, b = {
            "voltage": ("dc_input_1_voltage", "dc_input_2_voltage"),
            "current": ("bus_1_current", "bus_2_current"),
            "power": ("dc_input_1_power", "dc_input_2_power"),
        }[key]
        pcs[key + "_asymmetry"] = pcs[a] - pcs[b]
    pcs["energy_asymmetry_kwh"] = pcs.power_asymmetry / 60
    pcs["ac_ramp_kw_per_min"] = ramp(pcs, "pcs_ac_power")
    pcs["current_limit_margin_a"] = np.nan
    pcs["margin_eligible"] = False
    pcs["margin_reason"] = "Module-to-input association unconfirmed"
    station["tracking_error_kw"] = (
        station.station_active_power - station.external_setpoint
    )
    station["tracking_eligible"] = station.tracking_error_kw.notna()
    station["directional_delivery"] = (
        station.station_active_power / station.external_setpoint
    ).where(station.external_setpoint.abs().ge(1000))
    station["actual_ramp_kw_per_min"] = ramp(station, "station_active_power")
    station["request_ramp_kw_per_min"] = ramp(station, "external_setpoint")
    for name, frame in [
        ("enclosure", e),
        ("pcs", pcs),
        ("bcpc", bcpc),
        ("station", station),
    ]:
        for feature in {
            "enclosure": ["soc_change_pp", "soc_band", "current_band"],
            "pcs": [
                "capability_deficit_pp",
                "voltage_asymmetry",
                "current_asymmetry",
                "power_asymmetry",
                "ac_ramp_kw_per_min",
            ],
            "bcpc": [],
            "station": [
                "directional_delivery",
                "actual_ramp_kw_per_min",
                "request_ramp_kw_per_min",
            ],
        }[name]:
            frame[feature + "_eligible"] = frame[feature].notna()
        assert not frame.duplicated(["asset_id", "timestamp"]).any()
        frame.to_parquet(
            out / (name + "_features.parquet"), index=False, compression="zstd"
        )
    report = {
        "snapshot": snapshot.name,
        "enclosure_rows": len(e),
        "eligible": int(e.energy_eligible.sum()),
        "charge_mwh": e.charge_kwh.sum() / 1000,
        "discharge_mwh": e.discharge_kwh.sum() / 1000,
        "share_minutes": int(e.share_eligible.sum()),
        "spread_minutes": int(e.spread_eligible.sum()),
    }
    (out / "feature_audit.json").write_text(json.dumps(report, indent=2))
    (out / "feature_dictionary.md").write_text(DICTIONARY, encoding="utf-8")
    return report


DICTIONARY = """Measurement feature dictionary

Each Parquet row represents one observed minute for the named asset. Use the screened Silver values and their source flags. A missing required input yields a null numerical feature. Operating state then reads unknown. The timestamp closes the minute. All thresholds below are exploratory.

| Table | Features and units | Calculation and coverage |
|---|---|---|
| Enclosure | voltage_v, power_kw | Join PCS input voltage by mapped input and timestamp. Multiply positive finite volts by normalized amperes and divide by 1,000. See energy_eligible. |
| Enclosure | charge_kw, discharge_kw | Positive magnitudes of negative and positive power respectively. |
| Enclosure | charge_kwh, discharge_kwh, throughput_kwh | Divide each directional power by 60. Throughput adds both. A measured zero contributes zero. |
| Enclosure | mode | Below −5 kW means charge, above +5 kW means discharge, otherwise idle. The band changes labels only. |
| Enclosure | soc_change_pp, soc_band, soc_low, soc_high | Difference in percentage points between consecutive observed minutes with valid SOC. Low is at most 10%, high is at least 90%. |
| Enclosure | cell_spread_v | Maximum minus minimum cell voltage for a valid pair. See spread_eligible. |
| Enclosure | current_share, equal_peer_share, share_deviation | Signed current divided by the sum on the same DC input. Require complete sibling readings and at least 50 A absolute net current. Reference is one divided by group size. Deviation is share minus reference. See share_eligible. |
| Enclosure | current_band, enclosures_per_pcs | Absolute current at most 5 A, above 5 through 100 A, or above 100 A. Compare equipment with four or six enclosures per inverter. |
| Daily enclosure SOC | first_measured_soc, last_measured_soc, soc_min, soc_max, soc_swing_pp | First and last available SOC and observed extremes (%). Swing equals max minus min in percentage points. Interpret with soc_minutes and observed_minutes. |
| Daily enclosure SOC | low_soc_minutes, high_soc_minutes | Counts of observed minutes at the thresholds above. An entirely unknown day stays null. |
| BCPC | nominal_strings, string_deficit, fraction_connected | Inferred nominal count minus measured closed strings, and closed divided by nominal. See strings_eligible. |
| PCS | voltage_asymmetry, current_asymmetry, power_asymmetry, energy_asymmetry_kwh | Input 1 minus input 2 in V, A or kW, requiring both readings. Signed energy difference equals logged power difference divided by 60. |
| PCS | capability_deficit_pp, restricted_minute | 100 minus reported capability (%). Each observed minute below 100% contributes one minute of reported restriction. Missing capability stays unknown. |
| PCS | current_limit_margin_a | Withheld pending verified module-to-input mapping. margin_eligible is false and margin_reason records why. |
| Station | tracking_error_kw, directional_delivery | Actual station kW minus signed requested kW. Delivery is actual divided by request when request magnitude is at least 1,000 kW. Negative indicates opposite directions. |
| Station and PCS | actual_ramp_kw_per_min, request_ramp_kw_per_min, ac_ramp_kw_per_min | Current minus previous value for adjacent minutes on the same asset. Gaps break the calculation. |
"""
