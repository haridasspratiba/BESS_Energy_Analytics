import json
import shutil

import pandas as pd
import pytest

from bess_analytics.data_loader import EMPTY_FIELD, ingest


def test_index_and_column_exports(tmp_path):
    times = pd.date_range("2022-01-01", periods=4, freq="min")
    first = pd.DataFrame({"Timestamp": times[:2], "a": [1, 2], "b": [2, 3]})
    first.set_index("Timestamp").to_parquet(tmp_path / "a.parquet", row_group_size=1)
    pd.DataFrame(
        {
            "b": [1, 2],
            "a": [3.5, None],
            EMPTY_FIELD: [None, None],
            "Timestamp": times[2:],
        }
    ).to_parquet(tmp_path / "b.parquet", index=False)
    out = tmp_path / "audit"
    raw, report = ingest(tmp_path, output_dir=out)
    assert raw.Timestamp.tolist() == list(times)
    assert raw._source_row.tolist() == [1, 2, 1, 2]
    assert raw._source_file.tolist() == ["a.parquet"] * 2 + ["b.parquet"] * 2
    assert EMPTY_FIELD not in raw
    assert report["source_signal_cells"] == 8 and report["missing_signal_cells"] == 1
    manifest = pd.read_csv(out / "source_file_manifest.csv")
    assert manifest.row_groups.tolist() == [2, 1]
    assert manifest.run_id.eq(report["run_id"]).all()
    diff = json.loads((out / "schema_comparison.json").read_text())["pairs"][0]
    assert diff["added"] == [EMPTY_FIELD] and diff["reordered"] == ["b", "a"]
    assert diff["type_changes"][0]["column"] == "a"
    inventory = pd.read_csv(out / "raw_data_inventory.csv")
    assert inventory["missing"].sum() == 3
    available = inventory.dropna(subset=["footer_nulls"])
    assert available.footer_nulls.eq(available["missing"]).all()
    assert inventory.loc[inventory.column == "a", "footer_nulls"].tolist() == [0, 1]


@pytest.mark.parametrize("content", [b"", b"bad file"])
def test_invalid_export(tmp_path, content):
    (tmp_path / "bad.parquet").write_bytes(content)
    with pytest.raises(ValueError, match="bad.parquet"):
        ingest(tmp_path)


def test_duplicate_export(tmp_path):
    path = tmp_path / "a.parquet"
    pd.DataFrame({"Timestamp": [pd.Timestamp("2022-01-01")], "a": [2]}).to_parquet(path)
    shutil.copyfile(path, tmp_path / "b.parquet")
    with pytest.raises(ValueError, match="Duplicate content"):
        ingest(tmp_path)


def test_do_not_discard_new_values(tmp_path):
    pd.DataFrame(
        {"Timestamp": [pd.Timestamp("2022-01-01")], EMPTY_FIELD: [1]}
    ).to_parquet(tmp_path / "a.parquet")
    with pytest.raises(ValueError, match="unexpected data"):
        ingest(tmp_path)
