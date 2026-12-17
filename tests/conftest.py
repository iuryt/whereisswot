import os
import sys

import pandas as pd
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "tests", "data")
sys.path.insert(0, ROOT)
os.chdir(ROOT)  # tools.py loads shapefiles with paths relative to the repo root

import tools  # noqa: E402


@pytest.fixture(scope="session")
def orbit_data():
    return tools.process_orbit_data()


@pytest.fixture(scope="session")
def science_starts(orbit_data):
    """Predicted pass start, indexed by (CYCLE, PASS)."""
    sci = orbit_data[orbit_data.ORBIT == "science"]
    return sci.drop_duplicates(["CYCLE", "PASS"]).set_index(["CYCLE", "PASS"]).TIME


@pytest.fixture(scope="session")
def calval_starts(orbit_data):
    """Predicted calval pass start, indexed by (CYCLE, PASS)."""
    cv = orbit_data[orbit_data.ORBIT == "calval"]
    return cv.drop_duplicates(["CYCLE", "PASS"]).set_index(["CYCLE", "PASS"]).TIME


@pytest.fixture(scope="session")
def nadir():
    return tools.load_nadir_tracks()


@pytest.fixture(scope="session")
def calval_nadir():
    return tools.load_calval_nadir_tracks()


@pytest.fixture(scope="session")
def real_pass_starts():
    df = pd.read_csv(os.path.join(DATA, "swot_pass_starts.csv"))
    df["time_start"] = pd.to_datetime(df.time_start).dt.tz_localize(None)
    return df


@pytest.fixture(scope="session")
def real_calval_pass_starts():
    df = pd.read_csv(os.path.join(DATA, "swot_calval_pass_starts.csv"))
    df["time_start"] = pd.to_datetime(df.time_start).dt.tz_localize(None)
    return df


@pytest.fixture(scope="session")
def real_nadir_points():
    return pd.read_csv(os.path.join(DATA, "swot_nadir_points.csv"), parse_dates=["time"])


@pytest.fixture(scope="session")
def real_calval_nadir_points():
    return pd.read_csv(os.path.join(DATA, "swot_calval_nadir_points.csv"), parse_dates=["time"])
