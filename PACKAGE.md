# BESS Energy Analytics

Local battery storage analytics for interval-ending Parquet measurements. Python 3.10 or newer is required. Install with `python -m pip install .` or install the wheel.

## Synthetic example

Run in an empty working directory.

```sh
bess-analytics demo --output demo
bess-analytics publish --input demo/input --site demo/site.yaml --output demo/results
```

Read the directory named by demo/results/LATEST. The manifest records source, code and configuration fingerprints. Daily and period tables report charge and discharge in kWh. Null energy is unknown. Review the mapping table and interval flags before comparing assets.

## Site settings

Use the generated site.yaml as a starting point. Supply a station ID, site-local end timestamp, optional integer revision column, sample interval in seconds dividing one day, current and voltage templates, units, numeric screening limits, string count assumptions and explicit asset hierarchy. Individual asset entries can override current and voltage column names. Multiply measured current by the configured sign so positive denotes discharge. Available units are A, mA, kA and V, Vdc, mV, kV. The input must be flat numeric Parquet with one complete wide reading per timestamp and revision. Convert timezone-aware clocks upstream with explicit handling of clock changes.

Use inclusive --start and --end operating dates and repeat --asset for multiple enclosures. Coverage uses observed intervals. A missing timestamp contributes no estimated energy. For corrections, add immutable complete rows with a higher revision and rerun against the whole source directory. Equal-revision conflicts stop publication. Keep different sites and scopes in separate output roots when independent LATEST pointers are needed.

The optional --cases profile runs the extended analysis for a compatible one-minute historian schema with its own complete station metadata and reviewed equipment cases. It requires all station data. The portable profile computes DC interval energy, daily results and period totals for configurable sites. The distribution contains only synthetic example configuration. Keep source exports, site settings and results private.
