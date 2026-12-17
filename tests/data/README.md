# Real SWOT validation data

Small extracts of real SWOT observations used by `tests/test_orbit_times.py` to check
the predicted pass and nadir times against what the satellite actually did. Tests run
offline from these files.

| File | Content |
|---|---|
| `swot_pass_starts.csv` | Start time of 1089 science passes (cycles 1–59, Jul 2023 – Dec 2026), parsed from the names/metadata of the nadir-altimeter granules in NASA CMR. |
| `swot_calval_pass_starts.csv` | Start time of 706 calval passes (cycles 402–578, Jan – Jul 2023), from the same source. |
| `swot_nadir_points.csv` | Real nadir `time` (UTC), `latitude`, `longitude` from 10 granules (one ascending and one descending pass in cycles 2, 16, 33, 46, 59), every 10th ~1 Hz sample. |
| `swot_calval_nadir_points.csv` | The same for calval passes in cycles 409, 443, 480, 577 (not used to build the app's calval track). |
| `swot_nadir_granules.csv` | The granules the nadir points come from. |

The same script also writes the app's calval nadir track,
`data/external/swot_swath/swot_calval_nadir_real.csv`: every 30th sample of all 28 passes in
calval cycles 520 and 560.

Downloaded on 2026-12-17.

## Source

- SWOT Level 2 Nadir Altimeter Geophysical Data Record with Waveforms – SSHA, Version D.
  `SWOT_L2_NALT_GDR_SSHA_D`, PO.DAAC. https://doi.org/10.5067/SWOT-NALT-GDR-D
- SWOT Level 2 Nadir Altimeter Interim Geophysical Data Record with Waveforms – SSHA, Version D.
  `SWOT_L2_NALT_IGDR_SSHA_D`, PO.DAAC. https://doi.org/10.5067/SWOT-NALT-IGDR-D

NASA Earth science data are openly available without restriction; please cite the
datasets above when reusing these files.

## Updating

```bash
pixi run -e fetch fetch-validation-data              # default cycles 2 16 33 46 59
pixi run -e fetch fetch-validation-data --cycles 2 16 33 46 59 62
```

Pass start times need no login. The nadir points need an Earthdata login in `~/.netrc`
(`machine urs.earthdata.nasa.gov login ... password ...`). Downloaded granules are kept in
`.validation_cache/` (git-ignored).

After adding new cycles, run `pixi run -e test test`. If the timing tests fail, the orbit
has drifted from the linear model in `tools.py` (e.g. after a manoeuvre) and
`SCIENCE_EPOCH` / `SCIENCE_PASS_SECONDS` / `NADIR_TIME_SHIFT` need to be refitted
(`CALVAL_EPOCH` / `CALVAL_PASS_SECONDS` for the calval orbit).
