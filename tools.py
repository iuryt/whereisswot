import json
from datetime import datetime, timedelta
import numpy as np
import pandas as pd
import geopandas as gpd
import folium
from branca.element import MacroElement
from jinja2 import Template
from pyproj import Geod
from folium.plugins import MousePosition

# Science-orbit timeline, fitted to the start times of 1089 real SWOT passes (cycles 1-59,
# Jul 2023 - Dec 2026, from PO.DAAC NALT granule names): residual std 1.2 s, max 3.4 s.
# The nominal 20.864549-day cycle is ~7.7 s/cycle too short.
SCIENCE_EPOCH = pd.Timestamp("2023-07-21T05:33:48.14")  # start of cycle 1, pass 1 (UTC)
SCIENCE_PASS_SECONDS = 3086.8232                        # 584 passes -> 20.864638-day cycle

# Calval-orbit timeline (Jan - Jul 2023), fitted to the start times of 706 real calval passes
# (cycles 402-578, PO.DAAC NALT granule names): residual std 2.0 s, max 4.7 s.
CALVAL_EPOCH = pd.Timestamp("2023-01-15T09:26:08.50")  # start of cycle 401, pass 1 (UTC)
CALVAL_PASS_SECONDS = 3065.6358                        # 28 passes -> 0.993493-day cycle

# Nadir track vertices lie on a 30 s time grid that runs continuously through the cycle.
NADIR_STEP_SECONDS = 30
# Pass spacing on the nadir file's own clock (its nominal 20.864549-day cycle / 584).
NADIR_FILE_PASS_SECONDS = 20.864549 * 86400 / 584
# Grid sample 0 is reached this long after the real pass start. Fitted against real SWOT
# nadir altimeter positions/times (10 passes, cycles 2-59).
NADIR_TIME_SHIFT = 28.9


def load_nadir_tracks(path="data/external/swot_swath/swot_science_orbit_sept2015-v2_nadir.shp"):
    """
    Loads the science-orbit nadir ground track with a time for every vertex.

    The nadir vertices are samples of a single 30 s time grid that continues across
    passes (pass 1 vertex 0 = cycle start). A pass either starts on the previous
    pass's last grid vertex, or with an inserted off-grid vertex at the pass boundary
    followed by a short (10 or 20 s) first segment. Passes crossing the antimeridian
    are stored as two LineStrings with a synthetic vertex at +/-180 deg; those are dropped.

    Returns:
        dict: {pass_id (int): {"c": [[lon, lat], ...] rounded to 3 decimals,
                               "t": [seconds after the pass start used by
                                     process_orbit_data, one per vertex]}}
    """
    geod = Geod(ellps="WGS84")
    gdf = gpd.read_file(path)
    tracks = {}
    grid_t = 0.0  # cycle time of the last on-grid vertex of the previous pass
    for pass_id, rows in sorted(gdf.groupby("ID_PASS"), key=lambda x: x[0]):
        parts = [np.asarray(g.coords) for g in rows.geometry]
        if len(parts) == 1:
            coords = parts[0]
        else:
            # Order so the part ending at the antimeridian comes first
            if abs(parts[0][0, 0]) > 179.99:
                parts = parts[::-1]
            coords = np.vstack([parts[0][:-1], parts[1][1:]])

        seg = geod.line_lengths(coords[:, 0], coords[:, 1])
        ratio = seg[0] / seg[1]
        if ratio < 0.97:
            # vertex 0 is an inserted boundary point; vertex 1 is the next grid sample
            t1 = grid_t + NADIR_STEP_SECONDS
            times = np.concatenate([[t1 - ratio * NADIR_STEP_SECONDS],
                                    t1 + NADIR_STEP_SECONDS * np.arange(len(coords) - 1)])
        else:
            # vertex 0 is the previous pass's last grid sample
            times = grid_t + NADIR_STEP_SECONDS * np.arange(len(coords))
        grid_t = times[-1]

        pass_start = (int(pass_id) - 1) * NADIR_FILE_PASS_SECONDS
        tracks[int(pass_id)] = {
            "c": np.round(coords, 3).tolist(),
            "t": np.round(times - pass_start + NADIR_TIME_SHIFT, 1).tolist(),
        }
    return tracks


def calval_pass_start(cycle, pass_id):
    """Predicted start of a calval pass (same model as process_orbit_data)."""
    n = (cycle - 401) * 28 + (pass_id - 1)
    return CALVAL_EPOCH + pd.Timedelta(seconds=n * CALVAL_PASS_SECONDS)


def load_calval_nadir_tracks(path="data/external/swot_swath/swot_calval_nadir_real.csv", every=1, max_gap=15):
    """
    Builds the calval nadir track, in the same format as load_nadir_tracks(), from real
    nadir altimeter samples of all 28 passes in a few calval cycles. The calval orbit
    repeats its ground track every day, so one track serves every calval cycle.

    For each pass the cycle with the smallest data gap is used; gaps longer than
    `max_gap` seconds are filled with the other cycles' samples, shifted to agree with
    it where they overlap. The track is referenced to the mean of the cycles used.
    """
    df = pd.read_csv(path, parse_dates=["time"])
    tracks = {}
    for pass_id, g in df.groupby("pass"):
        parts = []
        for cycle, gc in g.groupby("cycle"):
            gc = gc.sort_values("time").iloc[::every]
            off = ((gc.time - calval_pass_start(cycle, pass_id)) / pd.Timedelta("1s")).values
            parts.append((np.diff(off).max(), off, gc.lon.values, gc.lat.values))
        parts.sort(key=lambda x: x[0])
        _, off, lon, lat = parts[0]
        shifts = [0.0]
        for _, o2, lon2, lat2 in parts[1:]:
            ref = {"c": np.column_stack([lon, lat]).tolist(), "t": off.tolist()}
            shift = float(np.median(nadir_offset(ref, lat2, lon2) - o2))
            shifts.append(shift)
            o2 = o2 + shift
            gaps = np.flatnonzero(np.diff(off) > max_gap)
            fill = np.zeros(len(o2), bool)
            for i in gaps:
                fill |= (o2 > off[i] + 1) & (o2 < off[i + 1] - 1)
            off = np.concatenate([off, o2[fill]])
            lon, lat = np.concatenate([lon, lon2[fill]]), np.concatenate([lat, lat2[fill]])
            order = np.argsort(off)
            off, lon, lat = off[order], lon[order], lat[order]
        off = off - np.mean(shifts)
        tracks[int(pass_id)] = {"c": np.round(np.column_stack([lon, lat]), 3).tolist(),
                                "t": np.round(off, 1).tolist()}
    return tracks


# Client-side nadir-time lookup. Kept as a standalone function so tests can run it in Node
# and compare it with nadir_offset() below.
NADIR_JS = """
function nadirTimeFinder(NADIR) {
    var D2R = Math.PI / 180;
    var cache = {};
    function vec(lon, lat) {
        var c = Math.cos(lat * D2R);
        return [c * Math.cos(lon * D2R), c * Math.sin(lon * D2R), Math.sin(lat * D2R)];
    }
    function track(pass) {
        if (!(pass in cache)) {
            var t = NADIR[pass];
            cache[pass] = t ? { v: t.c.map(function (p) { return vec(p[0], p[1]); }), t: t.t } : null;
        }
        return cache[pass];
    }
    // Seconds after pass start at the point on the pass's nadir track closest to (lat, lon)
    return function nadirOffset(pass, lat, lon) {
        var tr = track(pass);
        if (!tr || tr.v.length < 2) return null;
        var v = tr.v, q = vec(lon, lat), best = Infinity, off = null;
        for (var i = 0; i < v.length - 1; i++) {
            var a = v[i], b = v[i + 1];
            var ab = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
            var aq = [q[0] - a[0], q[1] - a[1], q[2] - a[2]];
            var L = ab[0] * ab[0] + ab[1] * ab[1] + ab[2] * ab[2];
            var tu = L > 0 ? (aq[0] * ab[0] + aq[1] * ab[1] + aq[2] * ab[2]) / L : 0;
            var t = Math.max(0, Math.min(1, tu));
            var dx = aq[0] - t * ab[0], dy = aq[1] - t * ab[1], dz = aq[2] - t * ab[2];
            var d = dx * dx + dy * dy + dz * dz;
            if (d < best) {
                best = d;
                // beyond the first/last vertex, extrapolate along the end segment
                var te = (i === 0 && tu < 0) || (i === v.length - 2 && tu > 1) ? tu : t;
                off = tr.t[i] + te * (tr.t[i + 1] - tr.t[i]);
            }
        }
        return off;
    };
}
"""


def _unit_vectors(lon, lat):
    lon, lat = np.radians(lon), np.radians(lat)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], -1)


def nadir_offset(track, lat, lon):
    """
    Python reference of the NADIR_JS lookup (same algorithm, vectorized over points).

    Args:
        track (dict): one entry of load_nadir_tracks(), {"c": [[lon, lat], ...], "t": [...]}.
        lat, lon (float or array): cursor position(s) in degrees.

    Returns:
        numpy.ndarray: seconds after the pass start (as in process_orbit_data) at which the
        satellite nadir is closest to each point.
    """
    c, tt = np.asarray(track["c"], float), np.asarray(track["t"], float)
    v = _unit_vectors(c[:, 0], c[:, 1])
    q = _unit_vectors(np.atleast_1d(lon), np.atleast_1d(lat))
    a, ab = v[:-1], v[1:] - v[:-1]
    aq = q[:, None, :] - a[None]
    tu = (aq * ab).sum(-1) / (ab * ab).sum(-1)
    t = np.clip(tu, 0, 1)
    d = ((aq - t[..., None] * ab) ** 2).sum(-1)
    i = d.argmin(1)
    rows = np.arange(len(i))
    tu, t = tu[rows, i], t[rows, i]
    ext = ((i == 0) & (tu < 0)) | ((i == len(c) - 2) & (tu > 1))
    te = np.where(ext, tu, t)
    return tt[i] + te * (tt[i + 1] - tt[i])


class NadirTimeTooltip(MacroElement):
    """
    Replaces the swath tooltip with one that, on mouse move, snaps the cursor onto
    the pass's nadir track and shows the predicted time the satellite is abeam.
    """
    _template = Template("""
    {% macro script(this, kwargs) %}
    (function () {
        {{ this.core }}
        var nadirOffset = nadirTimeFinder({{ this.tracks }});
        var DAYS_FIELD = {{ this.days_field }};

        function fmt(sec) {
            return new Date(sec * 1000).toISOString().slice(0, 19).replace("T", " ") + " UTC";
        }
        function split(s) { return String(s).split(", "); }
        function row(k, v) {
            return "<tr><th style='text-align:left;padding-right:8px'>" + k + "</th><td>" + v + "</td></tr>";
        }
        function html(p, latlng) {
            var orbits = split(p.ORBIT), cycles = split(p.CYCLE), starts = split(p._T0);
            var out = "<table>";
            var off = nadirOffset(orbits[0] + ":" + p.PASS, latlng.lat, latlng.lng);
            if (off !== null) {
                var lines = starts.map(function (s, j) {
                    var label = starts.length > 1 ? " <small>(cycle " + cycles[j] + ")</small>" : "";
                    return "<b>" + fmt(Number(s) + off) + "</b>" + label;
                });
                out += row("Nadir time<br><small>(predicted)</small>", lines.join("<br>"));
            } else {
                // no nadir track for this pass: fall back to the pass start time
                out += row("Pass start", p.TIME);
            }
            out += row(DAYS_FIELD, p[DAYS_FIELD]) +
                   row("PASS", p.PASS) + row("CYCLE", p.CYCLE) + row("ORBIT", p.ORBIT);
            return out + "</table>";
        }

        {{ this.layer_name }}.eachLayer(function (layer) {
            layer.bindTooltip(" ", { sticky: true });
            layer.on("mousemove", function (e) {
                layer.setTooltipContent(html(layer.feature.properties, e.latlng));
            });
        });
    })();
    {% endmacro %}
    """)

    def __init__(self, layer, tracks, days_field):
        super().__init__()
        self._name = "NadirTimeTooltip"
        self.layer_name = layer.get_name()
        self.core = NADIR_JS
        self.tracks = json.dumps(tracks, separators=(",", ":"))
        self.days_field = json.dumps(days_field)


def process_orbit_data(num_cycles_calval=178, num_cycles_science=65):
    """
    Processes orbit data for calval and science orbits, generating predicted 
    data for each based on input parameters and shapefiles.

    Args:
        num_cycles_calval (int, optional): Number of calval cycles to process. 
            Defaults to 178.
        num_cycles_science (int, optional): Number of science cycles to process. 
            Defaults to 65.

    Returns:
        pandas.DataFrame: A concatenated DataFrame containing predicted orbit 
        data for both calval and science orbits. The DataFrame includes the 
        following columns:
            - TIME: The predicted time for each orbit.
            - CYCLE: The cycle number for the orbit.
            - ORBIT: The type of orbit ("calval" or "science").
            - PASS: The pass ID (renamed from "ID_PASS").
    """
    # Load and preprocess calval shapefile
    gdf_calval = gpd.read_file("data/external/swot_swath/swot_calval_orbit_june2015-v2_swath.shp")
    gdf_calval = gdf_calval.drop(columns=["START_TIME"])
    calval_pass_index = gdf_calval["ID_PASS"].astype(int).values - 1

    # Generate predicted data for calval (cycles 401 .. 400 + num_cycles_calval)
    predicted_calval = []
    for cycle in range(401, 401 + num_cycles_calval):
        gdf_copy = gdf_calval.copy()
        n = (cycle - 401) * 28 + calval_pass_index
        gdf_copy["TIME"] = CALVAL_EPOCH + pd.to_timedelta(n * CALVAL_PASS_SECONDS, unit="s")
        gdf_copy["CYCLE"] = cycle
        predicted_calval.append(gdf_copy)
    predicted_calval = pd.concat(predicted_calval).reset_index(drop=True)
    predicted_calval["ORBIT"] = "calval"

    # Load and preprocess science shapefile
    gdf_science = (
        gpd.read_file("data/external/swot_swath/swot_science_orbit_sept2015-v2_swath.shp")
        .dissolve(by="ID_PASS")
        .reset_index()
    )
    gdf_science = gdf_science.drop(columns=["START_TIME"])
    pass_index = gdf_science["ID_PASS"].astype(int).values - 1

    # Generate predicted data for science (cycles 1 .. num_cycles_science + 1)
    predicted_science = []
    for cycle in range(1, num_cycles_science + 2):
        gdf_copy = gdf_science.copy()
        n = (cycle - 1) * 584 + pass_index
        gdf_copy["TIME"] = SCIENCE_EPOCH + pd.to_timedelta(n * SCIENCE_PASS_SECONDS, unit="s")
        gdf_copy["CYCLE"] = cycle
        predicted_science.append(gdf_copy)
    predicted_science = pd.concat(predicted_science).reset_index(drop=True)
    predicted_science["ORBIT"] = "science"

    # Concatenate calval and science data
    all_data = pd.concat([predicted_calval, predicted_science]).reset_index(drop=True).rename(columns={"ID_PASS": "PASS"})

    return all_data


def create_map(start_date, end_date, orbit_data, opacity=0.2, fill_opacity=0.1, eez=None, nadir=None):
    """
    Creates and returns a map object and the filtered data based on the date range.

    Parameters:
    - start_date (pd.Timestamp): The start date for filtering.
    - end_date (pd.Timestamp): The end date for filtering.
    - orbit_data (pd.DataFrame): The orbit data to filter and map.
    - nadir (dict, optional): {"science": load_nadir_tracks(), "calval":
      load_calval_nadir_tracks()} (either may be left out). When given, hovering a
      swath shows the predicted nadir time at the cursor.

    Returns:
    - tuple: (map_object, selected)
        - map_object: The folium map object returned from GeoDataFrame.explore().
        - selected: The filtered GeoDataFrame.
    """

    # Filter for the range provided by the user
    selected = orbit_data[(orbit_data["TIME"] >= start_date) & (orbit_data["TIME"] <= end_date)].copy()

    if len(selected) == 0:
        return None, None  # No data available for the selected date range

    # Calculate the days from the initial date
    init = f"{selected.TIME.min().round('D')}".split()[0]
    selected[f"DAYS from {init}"] = (selected.TIME - selected.TIME.min()).dt.days

    # Pass start as UNIX seconds, used client-side to compute nadir times
    selected["_T0"] = ((selected["TIME"] - pd.Timestamp("1970-01-01")) / pd.Timedelta("1s")).round(1)

    # Format TIME column to show only date and time
    selected["TIME"] = selected["TIME"].dt.strftime("%Y-%m-%d %H:%M")

    selected_days_since = selected.groupby(["PASS", "geometry"], as_index=False)[f"DAYS from {init}"].min()[f"DAYS from {init}"]

    selected = selected.groupby(["PASS", "geometry"], as_index=False).agg(lambda x: ', '.join(map(str, x)))
    selected = gpd.GeoDataFrame(selected, geometry="geometry")

    selected[f"DAYS from {init}"] = selected_days_since

    # Generate and return the map object dynamically
    map_object = selected.explore(
        column=f"DAYS from {init}",  # Color by the calculated days difference
        cmap="Spectral",             # Use a color map
        tooltip=False if nadir is not None else ["TIME", f"DAYS from {init}", "PASS", "CYCLE", "ORBIT"],
        zoom_start=3,
        style_kwds=dict(weight=1, opacity=opacity, fillOpacity=fill_opacity),  # Set polygon/line opacity
        control=True,
        name="SWOT Pass",
    )

    if nadir is not None:
        swath_layer = next(
            child for child in map_object._children.values()
            if isinstance(child, folium.GeoJson) and child.layer_name == "SWOT Pass"
        )
        tracks = {}
        for p, o in zip(selected["PASS"], selected["ORBIT"]):
            orbit = o.split(", ")[0]
            track = nadir.get(orbit, {}).get(int(p))
            if track is not None:
                tracks[f"{orbit}:{int(p)}"] = track
        NadirTimeTooltip(swath_layer, tracks, f"DAYS from {init}").add_to(map_object)

    if eez is not None:
        # map_object = eez.explore(m=map_object, color="gray", name="EEZ", style_kwds={"weight": 1.5}, tooltip=["LINE_NAME"], control=True)
        # Create the EEZ layer as a Folium GeoJson, not via .explore()
        folium.GeoJson(
            data=eez.to_json(),
            name="EEZ",
            tooltip=folium.GeoJsonTooltip(fields=["LINE_NAME"]),
            style_function=lambda x: {"color": "gray", "weight": 1.5},
            show=False  # 👈 Toggled OFF by default
        ).add_to(map_object)

    folium.LayerControl().add_to(map_object)

    # Show coordinates when hovering
    MousePosition(
        position="bottomright",
        separator=" | ",
        prefix="Lat/Lon:",
        num_digits=3,
    ).add_to(map_object)

    return map_object, selected


if __name__ == "__main__":
    create_map(datetime.now(), datetime.now()+timedelta(days=4))