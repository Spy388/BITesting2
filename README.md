# Construction Market Intelligence-to-Action Cockpit (prototype)

A Power BI prototype that links **real public market indicators** (construction wages, steel and
equipment prices, diesel, USD/CAD) to a **made-up construction procurement portfolio**, scores the risk of
each construction sub-category, and turns the changes into dated, owned procurement actions.

> **Demo data.** Every contractor, project, contract, spend line, capacity figure and performance score is
> invented. Only the market indices are real (Statistics Canada, US Bureau of Labor Statistics, Bank of Canada).

## What it does

1. **Pulls public indices.** It needs no API keys and keeps a cache, so it also works offline.
2. **Generates a fictional portfolio** for 12 construction sub-categories. The made-up history is priced off the real indices, so it moves with the actual market.
   - Capital projects: Major Projects, Core, HDD, Hot Tapping, Electrical, Commissioning.
   - Integrity and maintenance: Pipeline Maintenance Std, Complex and Integrity Digs, Geohazards, Hydrohazards.
   - Tanks: maintenance, cleaning, mechanical repair and coatings.
3. **Scores risk** per sub-category on five weighted dimensions (below), replayed monthly for the last 12 months.
4. **Raises actions** with fixed rules: renew contracts, reserve crews, expedite long-lead orders, qualify alternates, and so on. Each action cites its evidence record, owner role and due date, and is tracked from Open to In progress to Done.
5. **Explains every score** in plain language. Explanations cite record IDs and state data lags. No AI is involved; all text comes from rules.

## Risk framework

| Dimension | Weight | Measures |
|---|---|---|
| Market | 40% | Cost pressure: 12-month average change of the indices in the sub-category's cost mix, plus USD/CAD on the US-dollar share |
| Schedule | 20% | Float left to award and mobilize, long-lead orders, peak crew load, contractor on-time delivery |
| Supply Chain | 15% | Crew demand vs available capacity, spend concentration, bid turnout, contracts expiring |
| Quality | 15% | NCRs, TRIF and change orders, weighted by spend |
| Engineering | 10% | Technical complexity and engineering maturity of upcoming scopes |

**Bands:** Critical ≥ 70, High ≥ 55, Medium ≥ 40, Low < 40.

The market score is 40 at 3% cost pressure and moves 8 points per percentage point. All thresholds live in [engine/config.py](engine/config.py) and [engine/scoring.py](engine/scoring.py).

## Run it

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m engine.build --refresh   # download latest indices, build data/model/*.csv
.venv\Scripts\python -m pytest -q                # tests
```

Without `--refresh`, the build uses the cached indices in `data/cache/`. Use `--as-of YYYY-MM-DD` to rebuild for a fixed date. All made-up dates are set relative to the as-of date.

## Power BI report

```powershell
.venv\Scripts\python -m tools.make_report        # writes powerbi\Demo.pbip
```

Open `powerbi\Demo.pbip` in Power BI Desktop and press **Refresh**: the model reads the CSV files in `data/model/` through the `DataFolder` parameter. Use **File > Save as** to keep a `.pbix` copy.

The `powerbi/` folder is generated and not committed: it holds this machine's data path, and the brand backgrounds when `assets/brand/` has them (otherwise plain stand-ins without a logo are used). The generator stops rather than overwrite files you saved from Desktop; `--force` overwrites them.

| Page | Shows |
|---|---|
| Construction Pulse | Risk score of every sub-category by dimension, the trend, the biggest market moves and the active actions |
| Deep Dive | One sub-category: score build-up, plain-language explanation, cost drivers, crew demand vs capacity, actions |
| Capital Projects | Open scopes by float, long-lead orders coming due, sourcing events and bid turnout |
| Tanks | Crew load and outage workload by service line, contractor share of spend, tank MSAs |
| Digs | Crew load by region and month, digs by region and by status, dig contractor performance |
| Contractors | Scorecard (on-time, NCRs, TRIF, change orders), on-time vs quality, concentration, expiring contracts |
| Actions | Every action with owner, priority, status, due date and value; select one to see why it was raised |
| Market Data | The public indices since 2019, their 12-month change, source, publication lag and link |
| Method | How the scores and actions work, the risk dimensions, the action rules and how current the data is |

Every page is tagged "DEMO · made-up data". All but Deep Dive and Method have a filter panel on the left and a **Clear all slicers** button (in Desktop, Ctrl+click it).

## Public data used

| Source | Series |
|---|---|
| Statistics Canada 18-10-0140 | Construction union wage rate indexes by trade and city (monthly) |
| Statistics Canada 18-10-0001 | Retail diesel price (Edmonton; StatCan publishes diesel by city) |
| US BLS producer price indexes | Steel mill products, steel pipe, fittings, valves, switchgear, transformers, cable, coatings, construction machinery, equipment rental |
| Bank of Canada Valet | USD/CAD daily rate, averaged monthly |

Publication lags differ: wage indexes trail by about six months and producer prices by about two. Past snapshots only use what had been published at that time.

## Layout

```
engine/          Python: public data, made-up data, scoring, actions, build, validation
tools/           Power BI generator: semantic model (TMDL), report pages (PBIR), theme
tests/           pytest suite (scoring rules, lags, missing data, integrity, actions, Power BI project)
data/cache/      cached public API responses
data/model/      CSV tables for the Power BI model (+ _schema.json)
assets/powerbi/  Microsoft's base report theme, copied into the report
powerbi/         generated Power BI project (not committed)
```

Brand assets (backgrounds, guidelines) are not included in this repository.
