"""
Checks of the predicted science-orbit timing: against real SWOT data (tests/data) and
for internal consistency of the nadir-time model used by the map tooltip.
"""
import json
import re
import shutil
import subprocess

import numpy as np
import pandas as pd
import pytest
from pyproj import Geod

import tools

GEOD = Geod(ellps="WGS84")


def seconds(td):
    return np.asarray(td / pd.Timedelta("1s"), dtype=float)


# --- against real SWOT data ----------------------------------------------------------

def test_pass_starts_match_real_data(science_starts, real_pass_starts):
    """Predicted pass start vs the start of the real granule for the same cycle/pass."""
    real = real_pass_starts.set_index(["cycle", "pass"]).time_start
    missing = real.index.difference(science_starts.index)
    assert missing.empty, f"cycles/passes not predicted: {list(missing[:5])}"
    err = seconds(science_starts.loc[real.index].values - real.values)
    assert np.abs(err).max() < 5, f"max |error| {np.abs(err).max():.1f} s"
    assert abs(err.mean()) < 1, f"bias {err.mean():.2f} s"


def test_calval_pass_starts_match_real_data(calval_starts, real_calval_pass_starts):
    """Same as above for the calval orbit (Jan - Jul 2023)."""
    real = real_calval_pass_starts.set_index(["cycle", "pass"]).time_start
    missing = real.index.difference(calval_starts.index)
    assert missing.empty, f"cycles/passes not predicted: {list(missing[:5])}"
    err = seconds(calval_starts.loc[real.index].values - real.values)
    assert np.abs(err).max() < 6, f"max |error| {np.abs(err).max():.1f} s"
    assert abs(err.mean()) < 1, f"bias {err.mean():.2f} s"


def test_nadir_time_matches_real_data(science_starts, nadir, real_nadir_points):
    """Predicted nadir time at each real nadir position vs the real measurement time."""
    errors = []
    for (cycle, pass_id), g in real_nadir_points.groupby(["cycle", "pass"]):
        off = tools.nadir_offset(nadir[pass_id], g.lat.values, g.lon.values)
        pred = science_starts[(cycle, pass_id)] + pd.to_timedelta(off, unit="s")
        err = seconds(pred - g.time.values)
        assert np.abs(err).max() < 4, f"cycle {cycle} pass {pass_id}: max |error| {np.abs(err).max():.1f} s"
        # within a pass the error is a constant offset: the along-track timing is right
        assert np.ptp(err) < 1, f"cycle {cycle} pass {pass_id}: error spread {np.ptp(err):.2f} s"
        errors.append(err)
    errors = np.concatenate(errors)
    assert abs(errors.mean()) < 1, f"bias {errors.mean():.2f} s"


def test_calval_nadir_time_matches_real_data(calval_starts, calval_nadir, real_calval_nadir_points):
    """Calval nadir track (built from cycles 520 and 560) vs real nadir data of other cycles."""
    errors = []
    for (cycle, pass_id), g in real_calval_nadir_points.groupby(["cycle", "pass"]):
        off = tools.nadir_offset(calval_nadir[pass_id], g.lat.values, g.lon.values)
        pred = calval_starts[(cycle, pass_id)] + pd.to_timedelta(off, unit="s")
        err = seconds(pred - g.time.values)
        assert np.abs(err).max() < 6, f"cycle {cycle} pass {pass_id}: max |error| {np.abs(err).max():.1f} s"
        assert np.ptp(err) < 1, f"cycle {cycle} pass {pass_id}: error spread {np.ptp(err):.2f} s"
        errors.append(err)
    errors = np.concatenate(errors)
    assert abs(errors.mean()) < 1, f"bias {errors.mean():.2f} s"


def test_every_pass_has_a_nadir_track(orbit_data, nadir, calval_nadir):
    """The tooltip falls back to the pass start only if a pass has no nadir track."""
    tracks = {"science": nadir, "calval": calval_nadir}
    assert set(orbit_data.ORBIT.unique()) == set(tracks)
    for orbit, tr in tracks.items():
        passes = set(orbit_data[orbit_data.ORBIT == orbit].PASS.astype(int))
        assert passes <= set(tr), f"{orbit} passes without nadir track: {sorted(passes - set(tr))}"


# --- internal consistency --------------------------------------------------------------

def points_along(track, per_segment=8):
    """Points along the nadir track (geodesic interpolation between vertices)."""
    c = np.asarray(track["c"])
    pts = []
    for (x1, y1), (x2, y2) in zip(c[:-1], c[1:]):
        az, _, dist = GEOD.inv(x1, y1, x2, y2)
        for f in np.linspace(0, 1, per_segment, endpoint=False):
            lon, lat, _ = GEOD.fwd(x1, y1, az, f * dist)
            pts.append((lon, lat, az))
    return np.array(pts)


@pytest.mark.parametrize("pass_id", [1, 2, 3, 100, 291, 292, 415, 416, 583, 584])
def test_nadir_time_increases_along_track(nadir, pass_id):
    pts = points_along(nadir[pass_id])
    off = tools.nadir_offset(nadir[pass_id], pts[:, 1], pts[:, 0])
    assert np.all(np.diff(off) > 0), "time must increase along the track"
    # ascending (odd) passes move north, descending (even) passes move south
    lat = pts[:, 1]
    core = np.abs(lat[:-1]) < 70
    direction = np.sign(np.diff(lat))[core]
    assert np.all(direction == (1 if pass_id % 2 else -1))


@pytest.mark.parametrize("pass_id", range(1, 29))
def test_calval_nadir_time_increases_along_track(calval_nadir, pass_id):
    track = calval_nadir[pass_id]
    assert np.all(np.diff(track["t"]) > 0)
    pts = points_along(track, per_segment=4)
    off = tools.nadir_offset(track, pts[:, 1], pts[:, 0])
    assert np.all(np.diff(off) > 0), "time must increase along the track"
    lat = pts[:, 1]
    core = np.abs(lat[:-1]) < 70
    assert np.all(np.sign(np.diff(lat))[core] == (1 if pass_id % 2 else -1))
    # the real track covers the whole pass, pole to pole. The altimeter loses lock over some
    # land in every cycle (pass 6 has a 140 s hole over Australia); bridging a 140 s hole
    # costs < 0.25 s, so allow up to 180 s.
    assert track["t"][0] < 60 and np.max(np.diff(track["t"])) < 180


@pytest.mark.parametrize("pass_id", [3, 100, 415])
def test_nadir_time_constant_across_track(nadir, pass_id):
    """A point 60 km off the nadir track is measured at (almost) the same time."""
    pts = points_along(nadir[pass_id], per_segment=2)
    pts = pts[np.abs(pts[:, 1]) < 70][::5]
    base = tools.nadir_offset(nadir[pass_id], pts[:, 1], pts[:, 0])
    for side in (90, -90):
        lon, lat, _ = GEOD.fwd(pts[:, 0], pts[:, 1], pts[:, 2] + side, np.full(len(pts), 60e3))
        assert np.abs(tools.nadir_offset(nadir[pass_id], lat, lon) - base).max() < 1


def ground_speed(track):
    c = np.asarray(track["c"][-3:])
    return GEOD.line_lengths(c[:, 0], c[:, 1]).mean() / tools.NADIR_STEP_SECONDS


@pytest.mark.parametrize("cycle", [2, 30, 59])
def test_nadir_time_continuous_between_passes(nadir, science_starts, cycle):
    """End of pass p and start of the next pass (including pass 584 -> next cycle's
    pass 1): the time jump matches distance / ground speed."""
    pairs = [((cycle, p), (cycle, p + 1)) for p in range(1, 584)] + [((cycle, 584), (cycle + 1, 1))]
    for (c1, p1), (c2, p2) in pairs:
        a, b = nadir[p1], nadir[p2]
        t_end = science_starts[(c1, p1)] + pd.Timedelta(seconds=a["t"][-1])
        t_start = science_starts[(c2, p2)] + pd.Timedelta(seconds=b["t"][0])
        (x1, y1), (x2, y2) = a["c"][-1], b["c"][0]
        dist = GEOD.inv(x1, y1, x2, y2)[2]
        jump = (t_start - t_end).total_seconds()
        assert abs(jump - dist / ground_speed(a)) < 1, \
            f"cycle {c1} pass {p1} -> cycle {c2} pass {p2}: jump {jump:.1f} s over {dist / 1e3:.0f} km"


# --- the browser code ------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed (pixi run -e test test)")
def test_javascript_matches_python(nadir, real_nadir_points, tmp_path):
    """The JS used by the tooltip gives the same offsets as tools.nadir_offset."""
    rng = np.random.default_rng(0)
    pts = real_nadir_points.sample(300, random_state=0)
    cases = [(int(r["pass"]), r.lat, r.lon) for _, r in pts.iterrows()]
    # plus random points near arbitrary passes, including beyond the track ends
    for pass_id in rng.integers(1, 585, 50):
        c = np.asarray(nadir[int(pass_id)]["c"])
        k = rng.integers(0, len(c))
        cases.append((int(pass_id), c[k, 1] + rng.normal(0, 0.5), c[k, 0] + rng.normal(0, 0.5)))
    tracks = {p: nadir[p] for p in {c[0] for c in cases}}
    script = tmp_path / "check.js"
    script.write_text(tools.NADIR_JS + f"""
var f = nadirTimeFinder({json.dumps(tracks)});
var cases = {json.dumps(cases)};
console.log(JSON.stringify(cases.map(function (c) {{ return f(c[0], c[1], c[2]); }})));
""")
    js = np.array(json.loads(subprocess.run(["node", str(script)], check=True, capture_output=True, text=True).stdout))
    py = np.array([tools.nadir_offset(nadir[p], lat, lon)[0] for p, lat, lon in cases])
    assert np.abs(js - py).max() < 1e-6


@pytest.mark.parametrize("start, orbit", [("2026-12-17", "science"), ("2023-03-01", "calval")])
def test_map_has_nadir_tooltip(orbit_data, nadir, calval_nadir, start, orbit):
    start = pd.Timestamp(start)
    m, selected = tools.create_map(start, start + pd.Timedelta(days=2), orbit_data,
                                   nadir={"science": nadir, "calval": calval_nadir})
    html = m.get_root().render()
    assert "nadirTimeFinder" in html and "setTooltipContent" in html
    assert re.search(rf'"{orbit}:\d+":', html), f"no {orbit} nadir track embedded in the map"
    assert "_T0" in selected.columns
