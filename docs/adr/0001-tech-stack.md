# ADR-0001: Tech stack

- Status: Accepted
- Date: 2026-12-05
- Deciders: Sekhar (owner), TPM, SDE

## Context

myBalance MLP is a single-user app that runs locally on Sekhar's MacBook. It imports Apple Health
exports, calendar (.ics) files and food logs, stores a few years of daily data, charts trends,
and runs statistical pattern detection (day-of-week, calendar load, diff-in-diff experiments).
Sekhar sets up the environment and runs the app himself, so setup must be plain Python.

## Decision

- **Python 3.12** for everything.
- **SQLite** (standard library `sqlite3`) for local storage in `data/`.
- **Streamlit** for the UI, with **Plotly** for interactive trend charts.
- **pandas** for data wrangling.
- **pytest** for tests, Streamlit **AppTest** for UI tests (Playwright later for e2e if needed).
- **ruff** for lint/format, **mypy** for type checks on the core package.
- Core logic lives in the `mybalance/` package, which must not import Streamlit, so the engine
  can be tested on its own and the UI could be swapped later. Enforced by ruff (TID251) and a test.
- Plain `venv` + `pip` with pinned `requirements.txt`. No Makefile, uv, Poetry or Docker.
- GitHub Actions runs the privacy guard, lint and pytest on Ubuntu and macOS.

## Alternatives considered

| Option | Why not (for the MLP) |
|---|---|
| Native Swift/SwiftUI Mac app with HealthKit | Best long-term for live Health data, but much slower to build and iterate; HealthKit is not on macOS for most data, and the MLP uses exports anyway. |
| React/Next.js front end + FastAPI back end | More polished UI, but two stacks to build and run; overkill for one local user. |
| Jupyter notebooks | Fast for analysis, but not an app a non-developer would use daily. |
| Dash (Plotly) instead of Streamlit | Similar fit; Streamlit is quicker to build with and has a built-in test harness (AppTest). |
| DuckDB or Postgres instead of SQLite | Not needed at this data size; SQLite needs no setup. |

## Consequences

- Very fast iteration and easy local setup.
- Streamlit limits custom UI; acceptable for the MLP, revisit for a public release.
- No live sync from Apple Health; data arrives through manual exports (a known MLP limit).
