"""Content-addressed local publications. The only mutable pointer is LATEST."""

from __future__ import annotations

import json
import shutil
import sys
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pandas as pd
import pyarrow
import yaml

from . import __version__
from .site import calculate


def digest(path: Path) -> str:
    """Stream large inputs without retaining them for hashing."""
    h = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def encode(data: dict) -> str:
    return json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":"))


def emit(event: str, **fields) -> None:
    """Write machine-readable events to stderr without exposing raw readings."""
    print(
        encode(
            dict(event=event, time=datetime.now(timezone.utc).isoformat(), **fields)
        ),
        file=sys.stderr,
        flush=True,
    )


def fingerprints(source: Path) -> dict[str, str]:
    files = {p.name: digest(p) for p in sorted(source.glob("*.parquet")) if p.is_file()}
    if not files:
        raise ValueError("No source Parquet files")
    return files


def artifacts(folder: Path) -> dict[str, str]:
    return {
        p.relative_to(folder).as_posix(): digest(p)
        for p in sorted(folder.rglob("*"))
        if p.is_file() and p != folder / "manifest.json"
    }


def full(source: Path, out: Path, site: Path, cases: Path) -> dict:
    """Run the supplied historian profile with full station context in a private stage."""
    from .dashboard import build_dashboard
    from .data_loader import ingest
    from .electrical import validate_site
    from .equipment import export_catalog
    from .features import build_features
    from .gold import build_gold
    from .investigations import investigate
    from .layers import build_layers
    from .pipeline import run_pipeline
    from .quality import audit
    from .robustness import build
    from .timing import audit_timing

    for stage, fn in [("quality", audit), ("electrical", validate_site)]:
        emit("stage", name=stage)
        folder = out / stage
        raw, profile = ingest(source, output_dir=folder)
        raw = audit_timing(raw, folder / "timing", run_id=profile["run_id"])
        tables = export_catalog(raw, folder, site)
        if stage == "quality":
            fn(raw, tables, folder)
        else:
            fn(raw, tables, folder, site)
        del raw, tables
    emit("stage", name="layers")
    build_layers(source, out / "layers", site)
    summary = build_features(out / "layers", out / "features")
    config = out.parent / "run.yaml"
    config.write_text(
        yaml.safe_dump(
            {
                "input": {
                    "directory": str(source),
                    "site": str(site),
                    "timestamp_column": "Timestamp",
                },
                "output": {"directory": str(out)},
            }
        )
    )
    emit("stage", name="energy")
    run_pipeline(config)
    emit("stage", name="gold")
    build_gold(out, yaml.safe_load(site.read_text()).get("diagnostics"))
    emit("stage", name="investigations")
    investigate(out, cases)
    build(out, site)
    emit("stage", name="dashboard")
    build_dashboard(out)
    from .reporting import append_engineering
    from .snapshot import generate

    emit("stage", name="performance")
    data = generate(out, yaml.safe_load(site.read_text()).get("diagnostics"))
    append_engineering(out, data)
    return {"intervals": summary["enclosure_rows"], "usable": summary["eligible"]}


def publish(
    source: Path,
    output: Path,
    config: Path,
    *,
    start: str | None = None,
    end: str | None = None,
    assets: tuple[str, ...] = (),
    cases: Path | None = None,
) -> Path:
    """Publish a verified immutable snapshot, or reuse a matching verified snapshot."""
    begin = perf_counter()
    source, output, config = (
        Path(source).resolve(),
        Path(output).resolve(),
        Path(config),
    )
    if output == source or output.is_relative_to(source):
        raise ValueError("Keep the output outside the input directory")
    if start and end and date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError("Start date must precede or equal end date")
    scope = {
        "start": date.fromisoformat(start).isoformat() if start else None,
        "end": date.fromisoformat(end).isoformat() if end else None,
        "assets": sorted(set(assets)),
    }
    if cases and any(scope.values()):
        raise ValueError(
            "Use the portable profile for scopes. The full dashboard requires all station peers."
        )
    conf = config.read_bytes()
    case_bytes = Path(cases).read_bytes() if cases else None
    site = yaml.safe_load(conf)
    inputs = fingerprints(source)
    pkg = Path(__file__).parent
    code = {
        str(p.relative_to(pkg)): digest(p)
        for p in [*pkg.glob("*.py"), *pkg.glob("dashboard_ui/*")]
        if p.is_file()
    }
    identity = {
        "version": __version__,
        "station": site["station_id"],
        "scope": scope,
        "inputs": inputs,
        "code_sha256": sha256(encode(code).encode()).hexdigest(),
        "config_sha256": sha256(conf).hexdigest(),
        "cases_sha256": sha256(case_bytes).hexdigest() if cases else None,
        "pandas": pd.__version__,
        "pyarrow": pyarrow.__version__,
        "profile": "full" if cases else "energy",
    }
    key = sha256(encode(identity).encode()).hexdigest()
    output.mkdir(parents=True, exist_ok=True)
    target = output / key
    emit("started", run=key, profile=identity["profile"])
    try:
        with TemporaryDirectory(dir=output) as temp:
            scratch = Path(temp)
            stage = scratch / "result"
            reused = target.exists()
            if not reused:
                stage.mkdir()
                bronze = scratch / "inputs" if cases else stage / "bronze"
                bronze.mkdir()
                for name in inputs:
                    shutil.copyfile(source / name, bronze / name)
                if fingerprints(bronze) != inputs:
                    raise ValueError("Input changed during copy")
                if cases:
                    site_file, case_file = scratch / "site.yaml", scratch / "cases.yaml"
                    site_file.write_bytes(conf)
                    case_file.write_bytes(case_bytes)
                    metrics = full(bronze, stage, site_file, case_file)
                else:
                    metrics = calculate(
                        sorted(bronze.glob("*.parquet")), site, scope, stage
                    )
                manifest = {
                    "identity": identity,
                    "run_id": key,
                    "metrics": metrics,
                    "artifacts": artifacts(stage),
                }
                (stage / "manifest.json").write_text(encode(manifest) + "\n")
            if (
                inputs != fingerprints(source)
                or config.read_bytes() != conf
                or (cases and Path(cases).read_bytes() != case_bytes)
            ):
                raise ValueError("Input or configuration changed during calculation")
            if not reused:
                try:
                    stage.rename(target)
                except OSError:
                    if not target.is_dir():
                        raise
                    reused = True
            if reused:
                saved = json.loads((target / "manifest.json").read_text())
                if (
                    saved["identity"] != identity
                    or saved["run_id"] != key
                    or saved["artifacts"] != artifacts(target)
                ):
                    raise ValueError("Existing publication failed integrity checks")
            pointer = scratch / "LATEST"
            pointer.write_text(key + "\n")
            pointer.replace(output / "LATEST")
        emit(
            "reused" if reused else "published",
            run=key,
            seconds=round(perf_counter() - begin, 3),
        )
        return target
    except Exception as exc:
        emit("failed", run=key, error=type(exc).__name__)
        raise
