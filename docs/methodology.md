# Measurement guide

## Source measurements

Each Parquet export contains timestamped station readings. The analysis checks timestamps and signal names, preserves raw readings and records why measurements were excluded. It pairs each enclosure current with its assigned DC input voltage before calculating daily totals.

## Asset topology

```text
Station meter (AC)
 └─ Electrical block
     └─ Power conversion system (PCS)
         ├─ DC input 1 ─ controller ─ enclosure currents
         └─ DC input 2 ─ controller ─ enclosure currents
```

Each DC input provides voltage to its assigned enclosures. Validate assignments with electrical drawings and meter comparisons. An input-level measurement repeated for several enclosures contributes once at its own level. Controller string counts cannot locate a fault to an individual enclosure.

## Energy and coverage

Each timestamp closes one interval. Midnight closes the preceding operating day. Use the source clock and confirm the timezone before matching external records. After normalizing units and checking polarity, signed power in kW equals voltage in volts times current in amperes divided by 1,000. At each interval add positive power to discharge and the magnitude of negative power to charge, multiplied by interval hours. A valid zero contributes zero. Missing current, missing voltage and nonpositive voltage yield no energy estimate. An entirely unusable group remains blank. Recorded coverage excludes dates for which no export exists.

Rank by total measured energy ascending and break ties by enclosure ID. Include partial observations in the observed ranking. The complete variant excludes incomplete coverage. For the peer calculation, require a different parent inverter of the same size and valid readings at every usable minute of the target. Sum each eligible peer before taking the median. No peers means no comparison. A zero median leaves the percentage undefined.

For the full-capability comparison, the target discharge command must be at least 50%. At least five other inverters of the same size must qualify at the same minute. The target and peers must all report 100% capability. Each peer’s command and state of charge must be within five percentage points of the target’s values.

## Output dictionary

| Field | Meaning |
|---|---|
| date, enclosure_id | Operating day and unique enclosure key |
| inverter_id, dc_input, dc_input_id, block_id | Parent assignment, input number, unique input key and block |
| enclosures_per_pcs | Number of enclosures attached to the inverter |
| charged_energy_kwh, discharged_energy_kwh | Directional DC estimates in kWh |
| throughput_kwh | Charge plus discharge in kWh |
| mean_power_kw, max_abs_power_kw | Signed mean and peak magnitude over usable measurements |
| expected_intervals, valid_intervals | Recorded slots and usable pairs |
| expected_minutes, valid_minutes | Durations at the historian profile's one-minute cadence |
| unknown_minutes, invalid_minutes | Missing pairs and present but rejected pairs, respectively |
| coverage_pct, quality_status | Usable share and complete, partial or unknown status |
| rank, total_energy_kwh | Ordinal position and observed directional total |
| peer_count, peer_median_kwh | Eligible enclosures and their same-minute median energy |
| difference_from_peer_kwh, difference_from_peer_pct | Target minus median, in kWh and as a signed percentage of the positive median |
| matched_minutes, below_peer_minutes | Full-capability comparison minutes and minutes below their peer median |
| actual_median_kw, peer_median_kw | Median PCS output and median of per-minute peer medians |
| below_median_pct | 100 times one minus actual median divided by a positive peer median |

## Interpretation limits

Reported capability and contactors are operating signals. Deriving contractual availability requires rated capability, eligible time and exclusions. A telemetry gap does not establish downtime. A shortfall measures directional unmet request at the observed meter. Neither prices nor contract remedies are available. Do not infer revenue loss, damages, warranty compliance, repairs, confirmed failures or maintenance outcomes.

Exploratory cycle ratios require continuous matched readings at one boundary. Meter differences can include scaling, timing and measurement bias. Certified efficiency needs verified boundaries and controlled conditions. Standardized reference tests and long histories are needed for usable capacity, retention, state of health, aging, remaining life or augmentation planning. Cell extrema cannot identify individual cell degradation. Temperature, HVAC condition and internal resistance require other measurements.

Confirm inferred input assignments, string counts, module relationships, power-limit units, polarity and setpoint conversion before operational use. Thresholds are exploratory choices. Dispatch and comparable-load screens do not define OEM limits. File replay measures software behavior. Actual ingestion latency requires source arrival timestamps.
