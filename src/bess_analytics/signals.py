"""Source label to signal definition. Rules describe screening, not applied corrections."""

SIGNALS = {}
SIGNED = "signed; positive discharge provisional"
FLOW = "signed finite value; equipment limits unknown"


def define(label, level, key, unit, domain, rule, kpi, sign="non-directional"):
    SIGNALS[label] = {
        "level": level,
        "signal": key,
        "unit": unit,
        "domain": domain,
        "sign_convention": sign,
        "quality_rule": "Missing or nonfinite: flag. " + rule,
        "kpi_dependencies": kpi,
    }


for label, level in [
    ("BESS SOC (%)", "station"),
    ("SOC (%)", "pcs"),
    ("State of charge (%)", "bcpc"),
    ("System state of charge (%)", "enclosure"),
]:
    define(
        label,
        level,
        level + "_soc",
        "%",
        "0 to 100",
        "Check bounds and abrupt changes.",
        "Charge level, utilization and balance",
    )

define(
    "BESS active power (kW)",
    "station",
    "station_active_power",
    "kW",
    FLOW,
    "Compare with total PCS AC power.",
    "Station energy and dispatch tracking",
    SIGNED,
)
define(
    "External active power setpoint (kW)",
    "station",
    "external_setpoint",
    "kW",
    FLOW,
    "Compare with station response.",
    "Dispatch tracking",
    "signed command; verify polarity",
)
define(
    "Power Inverter AC (kW)",
    "pcs",
    "pcs_ac_power",
    "kW",
    FLOW,
    "Check flatlines and reconcile station power.",
    "AC output and reconciliation",
    SIGNED,
)
define(
    "Power Inverter AC setpoint (%) (%)",
    "pcs",
    "pcs_ac_setpoint",
    "%",
    "signed; scaling unknown",
    "Review magnitude above 100 without clipping.",
    "Local dispatch tracking",
    "signed command; verify scaling",
)
define(
    "Capability (%)",
    "pcs",
    "pcs_capability",
    "%",
    "0 to 100",
    "Check bounds and duration at zero.",
    "Capability and restriction duration",
)
for i in (1, 2):
    define(
        f"BESS{i} DC Input Power (kW)",
        "pcs",
        f"dc_input_{i}_power",
        "kW",
        FLOW,
        "Compare with bus voltage times current.",
        "DC power reconciliation",
        SIGNED,
    )
    define(
        f"DC voltage of the BESS{i} (Vdc)",
        "pcs",
        f"dc_input_{i}_voltage",
        "Vdc",
        "positive for energy estimation",
        "Flag nonpositive and verify input association.",
        "Enclosure energy and DC reconciliation",
    )
    define(
        f"DC Current bus {i} (A)",
        "pcs",
        f"bus_{i}_current",
        "A",
        FLOW,
        "Check stale values and summed enclosure current.",
        "Wiring and DC power",
        SIGNED,
    )
    for direction in ("Charge", "Discharge"):
        define(
            f"DC Current Limit Module {i} {direction} (A)",
            "pcs",
            f"module_{i}_{direction.lower()}_limit",
            "A",
            ">=0; upper bound unknown",
            "Review 65535 and abrupt changes. Zero can be protective.",
            "Current restrictions",
            direction + " magnitude",
        )
for direction in ("Charge", "Discharge"):
    define(
        f"Available {direction} Power (kW)",
        "pcs",
        f"available_{direction.lower()}_power",
        "kW (label only)",
        ">=0; scaling unverified",
        "Check 0 to 100 scaling. Withhold physical kW claims.",
        "Reported availability proxy",
        direction + " magnitude",
    )
define(
    "Number of strings with contactor closed (-)",
    "bcpc",
    "closed_strings",
    "count",
    "nonnegative integer",
    "Compare with inferred string count. Confirm design separately.",
    "Connected strings and availability",
)
for extreme in ("max", "min"):
    define(
        f"Cell voltage {extreme} (Vdc)",
        "enclosure",
        f"cell_voltage_{extreme}",
        "Vdc",
        ">=0; OEM limits unknown",
        "Check min <= max, contextual zeros and 65.535 V.",
        "Cell voltage spread and imbalance",
    )
define(
    "DC Meter Current (A)",
    "enclosure",
    "enclosure_current",
    "A",
    FLOW,
    "Verify polarity using SOC and peers. Check idle offset.",
    "Enclosure energy and sharing",
    SIGNED,
)
