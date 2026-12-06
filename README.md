# myBalance

myBalance brings your health data (sleep, heart rate, VO2 max, blood sugar, blood pressure,
steps), your food log and your calendar into one place, shows how they trend over time, and
points out patterns such as how a busy meeting week affects your sleep.

It runs locally on your Mac. Your data stays on your machine in the git-ignored `data/` folder.

> **Not medical advice.** myBalance is a personal wellness tool, not a medical device.
> Talk to your doctor before making changes based on what you see here.

## Setup (once)

Needs Python 3.12 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

For running tests and lint, also install the dev requirements:

```bash
pip install -r requirements-dev.txt
```

## Run the app

```bash
source .venv/bin/activate
streamlit run app/Home.py
```

The app opens at http://localhost:8501.

## Other commands

| What | Command |
|---|---|
| Run all tests | `pytest` |
| Lint | `ruff check .` |
| Format | `ruff format .` |
| Type check | `mypy mybalance/` |
| Privacy guard | `python scripts/check_no_data_files.py` |
| Print the metric registry and a sample query | `python -m mybalance.demo` |
| Generate sample data (all scenarios) | `python -m mybalance.generator` |
| One scenario, with a summary | `python -m mybalance.generator --scenario persona --summary` |
| Run the insight engine on sample data | `python -m mybalance.insights --scenario persona` |
| Insight engine validation report | `python -m mybalance.insights --validate` |

## Sample data

`python -m mybalance.generator` writes a year of fabricated data to `data/sample/<scenario>/`
for a professional whose meetings run on Korea business hours (8:00 AM to 6:30 PM KST) while
working ~2 months a quarter from Seattle, ~2 weeks from Korea and ~2 weeks from India. Food is
logged sporadically. Scenarios: `persona`, `control` (same life, no planted effects),
`exp_real_effect`, `exp_no_effect`, `exp_low_adherence`. Each folder has `observations.csv`,
`locations.csv`, `calendar.csv`, `calendar.ics`, `mfp_nutrition.csv` and `ground_truth.json`
(every planted pattern and the dates it affects). Same `--seed` gives identical files.

## Layout

```
mybalance/        core package: data model, import, insight engine (never imports Streamlit)
app/Home.py       Streamlit entry point
app/pages/        Streamlit pages
config/           metric registry (metrics.yaml): add a metric here, no code change needed
scripts/          repo checks
tests/            unit, validation, simulation, ui, e2e
docs/             ADRs, data contract, release notes
data/             your local data (git-ignored, never committed)
```

## Privacy

`.zip`, `.xml`, `.ics` and `.csv` files cannot be committed outside `tests/fixtures/`. CI fails if
one is. Apple Health exports and calendar files belong in `data/`.
