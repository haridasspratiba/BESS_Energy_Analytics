import json

import pandas as pd

from bess_analytics.benchmarks import compare


def test_reference_and_regressions(tmp_path):
    day = "2022-01-01"
    reference = {
        "raw": {"signals": 2},
        "minutes": {"expected_minutes": 2, "valid_minutes": 1, "coverage_pct": 50},
        "days": {"complete": 1, "partial": 0, "unknown": 1},
        "unknown_days": [day + "/B"],
        "daily_mwh": {day: [1, 2]},
        "period_mwh": [1, 2],
        "charged": [["A", 1]],
        "discharged": [["A", 2]],
        "distinct_enclosures": 1,
        "distinct_pcs": 1,
    }

    def write(name, **data):
        pd.DataFrame(data).to_csv(tmp_path / (name + ".csv"), index=False)

    energy = {"charged_energy_kwh": [1000.00049], "discharged_energy_kwh": [2000]}
    write("daily_energy_overview", date=[day], **energy)
    write(
        "period_energy", **energy, **{k: [v] for k, v in reference["minutes"].items()}
    )
    write(
        "daily_enclosure_energy",
        date=[day, day],
        enclosure_id=["A", "B"],
        quality_status=["complete", "unknown"],
        valid_minutes=[1, 0],
        expected_minutes=[1, 1],
        **{k: v + [None] for k, v in energy.items()},
    )
    for direction, kwh in zip(["charged", "discharged"], [1000, 2000]):
        write(
            f"lowest_{direction}_enclosures",
            rank=[1],
            enclosure_id=["A"],
            inverter_id=["P"],
            total_energy_kwh=[kwh],
        )

    checks = compare(reference, {"signals": 2}, tmp_path)
    assert all(item["passed"] for item in checks)
    json.dumps(checks, allow_nan=False)
    path = tmp_path / "daily_enclosure_energy.csv"
    daily = pd.read_csv(path)
    daily.loc[1, "charged_energy_kwh"] = 0
    daily.loc[0, "discharged_energy_kwh"] += 0.00051
    daily.to_csv(path, index=False)
    write(
        "lowest_charged_enclosures",
        rank=[1],
        enclosure_id=["B"],
        inverter_id=["P"],
        total_energy_kwh=[1000],
    )
    failures = {
        item["metric"]
        for item in compare(reference, {"signals": 3}, tmp_path)
        if not item["passed"]
    }
    assert {
        "raw.signals",
        "charged.order",
        "charged.missing_only_when_unknown",
        day + ".discharged_mwh",
    } <= failures
