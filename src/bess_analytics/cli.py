"""Command-line entry points."""

import argparse
from pathlib import Path

from .coverage import run_coverage
from .data_loader import ingest, profile_parquet_files
from .electrical import validate_site
from .equipment import export_catalog
from .features import build_features
from .layers import build_layers
from .pipeline import run_pipeline
from .profiling import profile_signals
from .quality import audit
from .timing import audit_timing


def main() -> None:
    parser = argparse.ArgumentParser(
        description="BESS enclosure daily energy analytics"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    profile = sub.add_parser("profile", help="Inspect Parquet schemas and data quality")
    profile.add_argument("--input", default="Original_dataset")
    profile.add_argument("--output", default="outputs")
    timing = sub.add_parser("timing", help="Audit observed windows and timing")
    timing.add_argument("--input", default="Original_dataset")
    timing.add_argument("--output", default="outputs/timing")
    timing.add_argument("--timestamp-column", default="Timestamp")
    equipment = sub.add_parser(
        "equipment", help="Build equipment inventory and signal dictionary"
    )
    equipment.add_argument("--input", default="Original_dataset")
    equipment.add_argument("--output", default="outputs/equipment")
    equipment.add_argument("--site", default="config/site.private.yaml")
    stats = sub.add_parser(
        "statistics", help="Profile signals by asset, day and operating mode"
    )
    stats.add_argument("--input", default="Original_dataset")
    stats.add_argument("--output", default="outputs/statistics")
    stats.add_argument("--site", default="config/site.private.yaml")
    stats.add_argument("--idle-kw", type=float, default=1000)
    coverage = sub.add_parser(
        "coverage", help="Audit missing readings and energy eligibility"
    )
    coverage.add_argument("--input", default="Original_dataset")
    coverage.add_argument("--output", default="outputs/coverage")
    coverage.add_argument("--site", default="config/site.private.yaml")
    coverage.add_argument("--idle-kw", type=float, default=1000)
    quality = sub.add_parser("quality", help="Run engineering checks")
    quality.add_argument("--input", default="Original_dataset")
    quality.add_argument("--output", default="outputs/quality")
    quality.add_argument("--site", default="config/site.private.yaml")
    quality.add_argument("--idle-kw", type=float, default=1000)
    electrical = sub.add_parser(
        "electrical", help="Validate wiring, polarity and meter boundaries"
    )
    electrical.add_argument("--input", default="Original_dataset")
    electrical.add_argument("--output", default="outputs/electrical")
    electrical.add_argument("--site", default="config/site.private.yaml")
    layers = sub.add_parser("layers", help="Build audited Bronze and Silver snapshots")
    layers.add_argument("--input", default="Original_dataset")
    layers.add_argument("--output", default="outputs/layers")
    layers.add_argument("--site", default="config/site.private.yaml")
    features = sub.add_parser(
        "features", help="Derive features from the current Silver snapshot"
    )
    features.add_argument("--input", default="outputs/layers")
    features.add_argument("--output", default="outputs/features")
    run = sub.add_parser(
        "run", help="Run configured analysis and create findings report"
    )
    run.add_argument("--config", default="config/config.yaml")
    benchmark = sub.add_parser(
        "benchmark", help="Compare measured energy with the configured reference"
    )
    benchmark.add_argument("--config", default="config/config.yaml")
    benchmark.add_argument("--reference", default="config/benchmarks.private.yaml")
    gold = sub.add_parser("gold", help="Build daily and period KPI tables")
    gold.add_argument("--root", default="outputs")
    review = sub.add_parser(
        "investigate", help="Build equipment investigations and supporting events"
    )
    review.add_argument("--root", default="outputs")
    review.add_argument("--config", default="config/investigations.private.yaml")
    robust = sub.add_parser(
        "robustness", help="Compare ranking scenarios and screen anomalies"
    )
    robust.add_argument("--root", default="outputs")
    robust.add_argument("--site", default="config/site.private.yaml")
    dash = sub.add_parser(
        "dashboard", help="Export the private offline operations dashboard"
    )
    dash.add_argument("--root", default="outputs")
    demo = sub.add_parser("demo", help="Write a synthetic source and example site file")
    demo.add_argument("--output", required=True, type=Path)
    publish = sub.add_parser(
        "publish", help="Publish an immutable site run with integrity checks"
    )
    for flag in ("input", "output", "site"):
        publish.add_argument("--" + flag, required=True, type=Path)
    publish.add_argument("--start", help="First operating date, YYYY-MM-DD")
    publish.add_argument("--end", help="Last operating date, YYYY-MM-DD")
    publish.add_argument(
        "--asset", action="append", default=[], help="Enclosure ID, repeatable"
    )
    publish.add_argument(
        "--cases",
        type=Path,
        help="Enable the full one-minute historian profile with this case file",
    )
    args = parser.parse_args()
    if args.command == "demo":
        from .site import demo as make_demo

        if (args.output / "site.yaml").exists():
            parser.error("Demo configuration already exists")
        make_demo(args.output / "input")
        (args.output / "site.yaml").write_bytes(
            Path(__file__).with_name("site.example.yaml").read_bytes()
        )
        print(args.output)
        return
    if args.command == "publish":
        from .publication import publish as publish_run

        try:
            result = publish_run(
                args.input,
                args.output,
                args.site,
                start=args.start,
                end=args.end,
                assets=tuple(args.asset),
                cases=args.cases,
            )
        except (ValueError, KeyError, TypeError, OSError) as error:
            parser.error(str(error))
        print(result)
        return
    if args.command == "dashboard":
        from .dashboard import build_dashboard

        print(build_dashboard(args.root))
        return
    if args.command == "robustness":
        from .robustness import build

        print(build(args.root, args.site))
        return
    if args.command == "investigate":
        from .investigations import investigate

        print(investigate(args.root, args.config))
        return
    if args.command == "gold":
        from .gold import build_gold

        print(build_gold(args.root))
        return
    if args.command == "benchmark":
        from .benchmarks import verify

        print(verify(args.config, args.reference))
        return
    if args.command == "features":
        print(build_features(args.input, args.output))
    elif args.command == "layers":
        snapshot = build_layers(args.input, args.output, args.site)
        print(f"Published Bronze and Silver snapshot at {snapshot}")
    elif args.command == "profile":
        result = profile_parquet_files(args.input, output_dir=args.output)
        print(f"Profile saved to {Path(args.output) / 'data_profile.json'}")
        for item in result["files"]:
            print(
                f"{item['file']}: {item['rows']:,} rows, {item['column_count']:,} columns"
            )
    elif args.command in (
        "equipment",
        "statistics",
        "coverage",
        "quality",
        "electrical",
    ):
        raw, profile = ingest(args.input, output_dir=args.output)
        raw = audit_timing(raw, Path(args.output) / "timing", run_id=profile["run_id"])
        tables = export_catalog(raw, args.output, args.site)
        if args.command == "electrical":
            validate_site(raw, tables, args.output, args.site)
        if args.command == "quality":
            audit(raw, tables, args.output, args.idle_kw)
        if args.command == "coverage":
            run_coverage(raw, tables, args.output, args.idle_kw)
            print(f"Coverage saved to {args.output}")
        if args.command == "statistics":
            profile_signals(raw, tables, args.output, args.idle_kw)
            print(f"Statistics saved to {args.output}")
        print(f"Equipment inventory saved to {args.output}")
    elif args.command == "timing":
        raw, profile = ingest(args.input, timestamp_column=args.timestamp_column)
        audit_timing(raw, args.output, args.timestamp_column, profile["run_id"])
        print(f"Timing audit saved to {args.output}")
    else:
        result = run_pipeline(args.config)
        print(f"Analysis complete. Findings report: {result['report']}")
        print(
            f"Enclosures: {result['summary'].enclosure_id.nunique()}; dates: {result['daily'].date.nunique()}"
        )


if __name__ == "__main__":
    main()
