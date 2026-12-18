"""Configuration loading and validation."""

from pathlib import Path
from typing import Any

import yaml


class ConfigurationError(ValueError):
    """Raised when project configuration is invalid or incomplete."""


def load_config(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(
            f"Configuration not found: {path}. Copy config/config.example.yaml "
            "to config/config.yaml."
        )
    with path.open("r", encoding="utf-8") as handle:
        config = yaml.safe_load(handle) or {}
    validate_config(config)
    return config


def validate_config(config: dict[str, Any]) -> None:
    input_cfg = config.get("input", {})
    if not input_cfg.get("timestamp_column"):
        raise ConfigurationError("input.timestamp_column is required")
    analysis = config.get("analysis", {})
    if float(analysis.get("max_gap_seconds", 90)) <= 0:
        raise ConfigurationError("analysis.max_gap_seconds must be positive")
    if int(analysis.get("lowest_n", 5)) < 1:
        raise ConfigurationError("analysis.lowest_n must be at least 1")
