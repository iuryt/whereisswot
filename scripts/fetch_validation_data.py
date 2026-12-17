"""
Builds the real-SWOT validation fixtures used by the tests in tests/.

Outputs (small CSVs, committed to the repo):
  tests/data/swot_pass_starts.csv   real start time of science passes, from the names of
                                    PO.DAAC nadir-altimeter granules (CMR, no login)
  tests/data/swot_calval_pass_starts.csv  the same for the calval orbit (Jan - Jul 2023)
  tests/data/swot_nadir_points.csv  real nadir time/lat/lon (every 10th ~1 Hz sample) of a
                                    few passes in different cycles, from the granule files
                                    (needs an Earthdata login in ~/.netrc)
  tests/data/swot_calval_nadir_points.csv  the same for calval passes (held-out cycles)
  tests/data/swot_nadir_granules.csv  the granules those points come from

App data (also committed):
  data/external/swot_swath/swot_calval_nadir_real.csv  real calval nadir track: every
                                    30th sample of all 28 passes in two calval cycles (the calval
                                    orbit repeats the same ground track every day)

Run with:  pixi run -e fetch fetch-validation-data [--cycles 2 16 33 46 59]
"""
import argparse
import os
import re
from datetime import date, datetime, timedelta

import earthaccess
import pandas as pd
import requests
import xarray as xr

CMR = "https://cmr.earthdata.nasa.gov/search/granules.json"
# Final (GDR) products first, then interim (IGDR) for recent passes without a GDR yet
COLLECTIONS = ["SWOT_L2_NALT_GDR_SSHA_D", "SWOT_L2_NALT_IGDR_SSHA_D"]
NAME = re.compile(r"_2PsP(\d{3})_(\d{3})_")
ROOT = os.path.join(os.path.dirname(__file__), "..")
OUT_DIR = os.path.join(ROOT, "tests", "data")
CALVAL_TRACK = os.path.join(ROOT, "data", "external", "swot_swath", "swot_calval_nadir_real.csv")


def pass_starts(first=date(2023, 7, 26), last=None, every_days=17, hours=12):
    """Real pass start times: one `hours`-long window every `every_days` days."""
    last = last or date.today()
    rows, d = {}, first
    while d < last:
        for coll in COLLECTIONS:
            feed = requests.get(CMR, timeout=60, params={
                "short_name": coll, "page_size": 100,
                "temporal": f"{d}T00:00:00Z,{(datetime(d.year, d.month, d.day) + timedelta(hours=hours)):%Y-%m-%dT%H:%M:%SZ}"}).json()["feed"]["entry"]
            for g in feed:
                m = NAME.search(g["title"])
                if m:
                    rows.setdefault((int(m[1]), int(m[2])), dict(
                        cycle=int(m[1]), pass_=int(m[2]), time_start=g["time_start"], granule=g["title"]))
            if feed:
                break
        d += timedelta(days=every_days)
    df = pd.DataFrame(rows.values()).rename(columns={"pass_": "pass"})
    return df.sort_values(["cycle", "pass"]).reset_index(drop=True)


def read_granule(path, every=10):
    """Every `every`-th (~1 Hz) nadir sample of a granule: time (UTC), lat, lon."""
    ds = xr.open_dataset(path, group="data_01")
    df = pd.DataFrame({"time": ds["time"].values, "lat": ds["latitude"].values,
                       "lon": ds["longitude"].values}).iloc[::every]
    df["time"] = df.time.dt.round("ms")
    df["lat"], df["lon"] = df.lat.round(5), df.lon.round(5)
    return df


def calval_track(cycles, cache_dir, every=30):
    """All 28 calval passes of the given cycles (final GDR products)."""
    earthaccess.login(strategy="netrc")
    out = []
    for c in cycles:
        found = earthaccess.search_data(short_name=COLLECTIONS[0], granule_name=f"SWOT_GPR_2PsP{c:03d}_*")
        for path in sorted(earthaccess.download(found, local_path=cache_dir)):
            m = NAME.search(os.path.basename(path))
            df = read_granule(path, every)
            df.insert(0, "pass", int(m[2]))
            df.insert(0, "cycle", int(m[1]))
            out.append(df)
    return pd.concat(out, ignore_index=True).sort_values(["pass", "cycle", "time"])


def nadir_points(starts, cycles, cache_dir, every=10):
    """Real nadir time/lat/lon for one ascending and one descending pass per cycle."""
    picks = []
    for c in cycles:
        sub = starts[starts.cycle == c]
        for parity in (1, 0):  # odd passes ascend, even passes descend
            cand = sub[sub["pass"] % 2 == parity]
            if len(cand):
                picks.append(cand.iloc[0])
    earthaccess.login(strategy="netrc")
    out = []
    for r in picks:
        coll = COLLECTIONS[0] if "_GPR_" in r.granule else COLLECTIONS[1]
        found = earthaccess.search_data(short_name=coll, granule_name=r.granule + "*")
        path = earthaccess.download(found, local_path=cache_dir)[0]
        df = read_granule(path, every)
        df.insert(0, "pass", int(r["pass"]))
        df.insert(0, "cycle", int(r.cycle))
        out.append(df)
    pts = pd.concat(out, ignore_index=True)
    granules = pd.DataFrame([dict(cycle=int(r.cycle), **{"pass": int(r["pass"])}, granule=r.granule) for r in picks])
    return pts, granules


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cycles", type=int, nargs="+", default=[2, 16, 33, 46, 59],
                    help="cycles to take nadir points from (default: %(default)s)")
    ap.add_argument("--calval-cycles", type=int, nargs="+", default=[409, 443, 480, 577],
                    help="calval cycles to take test nadir points from (default: %(default)s)")
    ap.add_argument("--calval-track-cycles", type=int, nargs="+", default=[520, 560],
                    help="calval cycles the app's calval nadir track is built from (default: %(default)s)")
    ap.add_argument("--cache-dir", default=os.path.join(os.path.dirname(__file__), "..", ".validation_cache"),
                    help="where downloaded granules are kept (not committed)")
    args = ap.parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)

    starts = pass_starts()
    starts.to_csv(os.path.join(OUT_DIR, "swot_pass_starts.csv"), index=False)
    print(f"{len(starts)} pass start times, cycles {starts.cycle.min()}-{starts.cycle.max()}")

    calval = pass_starts(first=date(2023, 1, 16), last=date(2023, 7, 12), every_days=7, hours=24)
    calval.to_csv(os.path.join(OUT_DIR, "swot_calval_pass_starts.csv"), index=False)
    print(f"{len(calval)} calval pass start times, cycles {calval.cycle.min()}-{calval.cycle.max()}")

    pts, granules = nadir_points(starts, args.cycles, args.cache_dir)
    pts.to_csv(os.path.join(OUT_DIR, "swot_nadir_points.csv"), index=False)
    print(f"{len(pts)} nadir points from {len(granules)} granules")

    cv_pts, cv_granules = nadir_points(calval, args.calval_cycles, args.cache_dir)
    cv_pts.to_csv(os.path.join(OUT_DIR, "swot_calval_nadir_points.csv"), index=False)
    print(f"{len(cv_pts)} calval nadir points from {len(cv_granules)} granules")
    pd.concat([granules, cv_granules]).to_csv(os.path.join(OUT_DIR, "swot_nadir_granules.csv"), index=False)

    track = calval_track(args.calval_track_cycles, args.cache_dir)
    track.to_csv(CALVAL_TRACK, index=False)
    print(f"calval nadir track: {len(track)} points, cycles {args.calval_track_cycles}")


if __name__ == "__main__":
    main()
