import base64
import gzip

import numpy as np
import pandas as pd

from bess_analytics.dashboard import FIELDS, pack_series, render


def test_offline_telemetry_preserves_null_zero_and_sign():
    frame = pd.DataFrame({"current": [-3.5, 0, None], "soc": [0, 44, 100]})
    raw = gzip.decompress(base64.b64decode(pack_series(frame, ["soc", "current"])))
    values = np.frombuffer(raw, dtype="<f4").reshape(2, 3)
    np.testing.assert_allclose(
        values, [[0, 44, 100], [-3.5, 0, np.nan]], equal_nan=True
    )
    assert "pcs_soc" in FIELDS["pcs"].split()


def test_offline_layout(tmp_path):
    path = render(tmp_path, "PACKED")
    html = path.read_text()
    assert "__PAYLOAD__" not in html and ">PACKED</script>" in html
    assert "<script src=" not in html and "default-src 'none'" in html
    assert "Station overview" in html and "Investigate" in html
