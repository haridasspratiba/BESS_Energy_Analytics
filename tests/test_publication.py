import json
from pathlib import Path

import pandas as pd
import pytest
import yaml

from bess_analytics.publication import publish
from bess_analytics.site import demo, layout


@pytest.fixture
def sample(tmp_path):
    path = demo(tmp_path / "input")
    site = tmp_path / "site.yaml"
    site.write_bytes(
        (
            Path(__file__).parents[1] / "src/bess_analytics/site.example.yaml"
        ).read_bytes()
    )
    return path.parent, tmp_path / "out", site


def test_replay_and_duplicate_revision(sample):
    source, out, _config = sample
    first = publish(*sample)
    assert publish(*sample) == first
    assert (
        json.loads((first / "manifest.json").read_text())["metrics"]["intervals"] == 12
    )
    original = pd.read_parquet(source / "demo.parquet")
    original.iloc[[0]].to_parquet(source / "duplicate.parquet", index=False)
    second = publish(*sample)
    assert (second / "daily.csv").read_bytes() == (first / "daily.csv").read_bytes()
    assert (out / "LATEST").read_text().strip() == second.name


def test_correct_late_and_failed_retry(sample):
    source, out, _config = sample
    before = publish(*sample)
    late = pd.read_parquet(source / "demo.parquet").iloc[[0]].copy()
    late["North.current"] = -24000.0
    late.to_parquet(source / "late.parquet", index=False)
    with pytest.raises(ValueError, match="Conflicting"):
        publish(*sample)
    assert (out / "LATEST").read_text().strip() == before.name
    late["revision"] = 2
    late.to_parquet(source / "late.parquet", index=False)
    after = publish(*sample)
    assert after != before
    for file in ["daily.csv", "period.csv"]:
        assert pd.read_csv(before / file).charge_kwh.sum() == pytest.approx(2.75)
        assert pd.read_csv(after / file).charge_kwh.sum() == pytest.approx(3.75)
    late["time_end"] = pd.Timestamp("2025-01-01 23:45")
    late.to_parquet(source / "new.parquet", index=False)
    assert pd.read_csv(publish(*sample) / "period.csv").observed.sum() == 14


def test_unit_polarity_midnight_and_scope(sample):
    run = publish(*sample, start="2025-01-01", end="2025-01-01", assets=("South",))
    row = pd.read_csv(run / "daily.csv").iloc[0]
    assert row.asset == "South" and row.observed == 3
    assert row.charge_kwh == pytest.approx(1.25) and row.discharge_kwh == 0
    with pytest.raises(ValueError, match="Unknown enclosure"):
        publish(*sample, assets=("bad",))


def test_tamper_and_invalid_input(sample):
    first = publish(*sample)
    (first / "daily.csv").write_text("broken")
    with pytest.raises(ValueError, match="integrity"):
        publish(*sample)
    with pytest.raises(FileExistsError):
        demo(sample[0])
    site = yaml.safe_load(sample[2].read_text())
    site["signals"]["current"]["unit"] = "kW"
    with pytest.raises(ValueError, match="unit"):
        layout(site)


def test_all_missing_remains_unknown(sample):
    source, _, _ = sample
    raw = pd.read_parquet(source / "demo.parquet")
    raw["North.current"] = float("nan")
    raw.to_parquet(source / "demo.parquet", index=False)
    row = pd.read_csv(publish(*sample) / "period.csv").set_index("asset").loc["North"]
    assert (
        row.status == "unknown"
        and pd.isna(row.charge_kwh)
        and pd.isna(row.discharge_kwh)
    )


def test_identical_calculations_in_independent_roots(sample):
    source, out, site = sample
    first = publish(source, out, site)
    other = publish(source, out.parent / "other", site)
    assert first.name == other.name
    assert (first / "manifest.json").read_bytes() == (
        other / "manifest.json"
    ).read_bytes()
