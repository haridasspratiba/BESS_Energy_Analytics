"""Rank enclosures by measured energy."""

from __future__ import annotations

import pandas as pd

from .energy_calculations import rank_lowest_enclosures


def lowest_energy_enclosures(
    daily: pd.DataFrame, n: int = 5
) -> dict[str, pd.DataFrame]:
    """Return separate lowest charging and discharging enclosure tables."""
    charge = rank_lowest_enclosures(daily, "charged_energy_kwh", n)
    discharge = rank_lowest_enclosures(daily, "discharged_energy_kwh", n)
    return {"lowest_charged": charge, "lowest_discharged": discharge}
