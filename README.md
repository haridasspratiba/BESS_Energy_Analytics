# BESS Energy Analytics

How much energy did each battery enclosure take in and deliver each day? This package pairs the current from each enclosure with its DC input voltage and totals the two directions separately. A blank means there were no usable measurements. A measured zero means the meter was reporting.

## Results from station exports

| Analysis | Full profile output in the published snapshot |
|---|---|
| Daily charge | tables/daily_enclosure_energy.csv · charged_energy_kwh |
| Daily discharge | tables/daily_enclosure_energy.csv · discharged_energy_kwh |
| Daily discharge heatmap | figures/daily_discharge_heatmap.html and figures/daily_discharge_heatmap.png |
| Lowest five | tables/lowest_charged_enclosures.csv and tables/lowest_discharged_enclosures.csv |

The two rankings use measured totals over the recorded days. A low total can reflect missing readings. Check coverage and compare the same minutes across similar equipment before investigating an enclosure.

## Try the calculation with synthetic data

Use Python 3.10 or newer. The test suite runs on Python 3.13. From a fresh checkout on macOS or Linux, run the following commands.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
bess-analytics --help
bess-analytics demo --output demo
bess-analytics publish --input demo/input --site demo/site.yaml --output demo/results
cat "demo/results/$(cat demo/results/LATEST)/period.csv"
```

The demo produces daily and period tables. The heatmap and rankings require the station exports and private settings. North should show 1.50 kWh charged and 0.75 kWh discharged. South should show 1.25 kWh in each direction. Both have five usable readings out of six. The demo command creates a new directory. To repeat the calculation, rerun the publish command on the existing inputs.

## Reproduce the full analysis

Place the original one-minute Parquet exports in a sibling directory named `Original_dataset`. Extract the separately supplied settings beside it so both YAML files are in `../config/`. From the repository root, run

```sh
bess-analytics publish --input ../Original_dataset --site ../config/site.private.yaml --cases ../config/investigations.private.yaml --output ../private/results
```

Open the directory named in `../private/results/LATEST` under that results folder. The table above lists paths relative to this directory. Keep the entire results folder private because it contains copies of the inputs.

See the [measurement guide](docs/methodology.md) for the equipment mapping, assumptions and comparison rules.

## Rebuild the interactive dashboard

The full analysis generates the daily discharge heatmap. The separate interactive dashboard also needs the private minute traces and matching tables. Extract the private results archive beside the repository so that `../BESS_Submission/data/` exists. From the repository root, run

```sh
python tools/build_performance.py ../BESS_Submission/data ../BESS_Submission/BESS_Performance.html
```

Open `BESS_Performance.html` in a current browser with gzip stream support. To check filters, drilldowns and downloads, install Playwright for Node.js and Chromium, then run

```sh
node tests/check_performance.cjs ../BESS_Submission/BESS_Performance.html
```

For a new period, regenerate the snapshot with the separate site exporter and supply the matching daily and investigation tables. Keep the data and generated HTML outside Git.

## Development

```sh
python -m pip install ".[test]"
python -m pytest -q
```

Build a wheel with `python -m pip wheel --no-deps . -w dist`. The wheel installs the analytical package. Run the performance renderer and browser tests from the checkout.

Run `python tools/check_release.py` before pushing. Review the staged files and Git author details. Keep station settings, data and generated reports outside the repository.
