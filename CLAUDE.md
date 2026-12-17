# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Where is SWOT?** is a Flask web app that visualizes the orbit of the SWOT (Surface Water and Ocean Topography) satellite. Users select a date range and the app generates an interactive Folium map showing predicted satellite swath passes.

Hosted on Hugging Face Spaces: https://huggingface.co/spaces/iuryt/whereisswot
Redirects: `whereisswot.onrender.com` and `iuryt.github.io/whereisswot` both redirect to the HF Space.

## Running the App

Local development uses pixi:

```bash
pixi install
pixi run start                   # runs on http://0.0.0.0:4242
```

## Deployment

The app runs on **Hugging Face Spaces** (Docker SDK). The `Dockerfile` uses a pixi multi-stage build — dependencies come from `pyproject.toml` + `pixi.lock` (single source of truth). Gunicorn serves on port 7860. To deploy, push to the HF Space git remote. This is manual: merging to `main` on GitHub does not update the Space.

Render (free tier) serves a redirect only — preserves the old `whereisswot.onrender.com` URL.

## Tests

```bash
pixi run -e test test            # pytest (+ Node for the JS tooltip parity test)
```

`tests/test_orbit_times.py` checks the predicted science timing against real SWOT data in `tests/data/` (science and calval pass start times, nadir time/lat/lon from 10 granules) and checks the nadir-time model for internal consistency. The fixtures are regenerated with `pixi run -e fetch fetch-validation-data` (needs an Earthdata login in `~/.netrc`); see `tests/data/README.md`. No linter is configured.

The `test` and `fetch` pixi environments are not installed in the Docker image (it runs `pixi install --locked` for the default environment only), but `pixi.lock` must stay in sync after changing them.

## Architecture

The app has two Python files:

- **`tools.py`** — Data processing and map creation:
  - `process_orbit_data()` — Loads calval and science orbit shapefiles from `data/external/swot_swath/`, then generates predicted pass times for many cycles. Pass starts are `EPOCH + n * PASS_SECONDS` (n = global pass index) for each orbit, with constants fitted to real pass times. Returns a single concatenated DataFrame with columns: TIME, CYCLE, ORBIT ("calval"/"science"), PASS, and geometry.
  - `load_nadir_tracks()` / `load_calval_nadir_tracks()` — Load the science / calval nadir ground track with a time offset (seconds after pass start) for every vertex.
  - `nadir_offset()` / `NADIR_JS` — The same nadir-time lookup in Python (reference, tests) and JavaScript (map tooltip): snap a point onto the pass's nadir track and interpolate the time.
  - `create_map()` — Filters the pre-computed orbit data by a date range, groups passes by geometry, builds a Folium map colored by "days from start", optionally overlays EEZ boundaries, and adds a layer control + mouse position plugin. With `nadir={"science": ..., "calval": ...}`, the swath tooltip shows the predicted nadir time under the cursor (`NadirTimeTooltip`).

- **`app.py`** — Flask routes:
  - `process_orbit_data()`, the nadir tracks and the EEZ shapefile are loaded **once at module level** (expensive startup).
  - `POST /` validates form input, calls `create_map()`, saves the resulting Folium map to a temp file, stores the path in the session, and renders `index.html` with an iframe pointing to `/show_map`.
  - `GET /show_map` serves the temp map HTML file and deletes it after reading.

## Key Data Dependencies

- **Orbit shapefiles** (`data/external/swot_swath/`, Git LFS): calval and science orbit swath geometries, and the science nadir track. Plus `swot_calval_nadir_real.csv` (plain CSV, real calval nadir samples). These are the source for all pass predictions.
- **EEZ boundaries** (`data/external/eez/eez_boundaries_v12.shp`): Exclusive Economic Zone boundaries displayed as an optional map layer. The `DOC_DATE` column is dropped during loading.
- **Processed data** (`data/processed/`): Contains exported KML files (not used by the app itself).

## Domain Concepts

- **Calval orbit**: Calibration/validation orbit phase (Jan – Jul 2023, cycles 401–578), 28 passes per cycle. Pass starts are `CALVAL_EPOCH + n * CALVAL_PASS_SECONDS` (3065.6358 s/pass, 0.993493-day cycle), fitted to 706 real passes (max error ~5 s). There is no calval nadir file: `load_calval_nadir_tracks()` builds the calval nadir track from real nadir-altimeter samples of all 28 passes in two calval cycles (`data/external/swot_swath/swot_calval_nadir_real.csv`; the calval orbit repeats its ground track daily). Calval nadir times match held-out real data within ~4 s.
- **Science orbit**: Science phase, 584 passes per cycle. The nominal 20.864549-day period drifts ~7.7 s/cycle from reality; the app uses 3086.8232 s/pass (20.864638-day cycle) fitted to real data (max error ~3 s through Dec 2026). Passes are dissolved by ID_PASS.
- **Nadir time**: nadir-track vertices are samples of a continuous 30 s grid (on the file's nominal clock, 3086.8105 s/pass); grid sample 0 is reached `NADIR_TIME_SHIFT` (28.9 s) after the real pass start. Predicted nadir times match real nadir-altimeter times within ~2.5 s.
- Opacity values in the map depend on the number of days selected (<=4 days: higher opacity).
- Maximum user-selectable range is 100 days.

## Contributions

Parts of this project were developed with the help of Claude Code (Anthropic). Commits do not carry co-author trailers.
