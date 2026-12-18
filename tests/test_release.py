import pytest

from tools.check_release import screen


@pytest.mark.parametrize(
    "filename",
    [
        "config/site.private.yaml",
        "outputs/summary.html",
        "private/sample.py",
        "original.parquet",
        "raw.csv",
        "history.zip",
        ".env",
        "copy/data/report.md",
    ],
)
def test_reject_private_paths(filename):
    with pytest.raises(ValueError):
        screen(filename, b"placeholder")


def test_reject_payloads_and_private_paths_in_text():
    for value in (b"x" * 501, b"/" + b"Users/" + b"example/result", b"one\x00two"):
        with pytest.raises(ValueError):
            screen("docs/example.md", value)
    screen("src/analytics.py", b"def power(v, i): return v*i")
