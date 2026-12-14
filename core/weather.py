"""Game venues, Vegas lines and weather.

- Venue, roof type, kickoff time and Vegas spread/total come from nflverse's games file.
- Past weather comes from nflverse play-by-play (see advanced.py, table game_weather).
- Upcoming weather is an hourly forecast from Open-Meteo (free, no key) at the stadium for the
  three hours after kickoff. Domes and closed roofs are treated as weather-proof; retractable roofs
  are assumed closed in bad weather, which is what teams usually do.
"""
import csv
import datetime as dt
import io
import json
import time
import urllib.parse

from . import db
from .net import get_bytes, get_json

GAMES_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TEAM_FIX = {"LA": "LAR", "OAK": "LV", "SD": "LAC", "STL": "LAR"}
HOUR = 3600

# Stadium coordinates (lat, lon) keyed by nflverse stadium_id.
STADIUMS = {
    "ATL97": (33.7554, -84.4008), "BAL00": (39.2780, -76.6227), "BOS00": (42.0909, -71.2643),
    "BUF00": (42.7738, -78.7870), "BUF01": (42.7738, -78.7870), "CAR00": (35.2258, -80.8528),
    "CHI98": (41.8623, -87.6167), "CIN00": (39.0955, -84.5161), "CLE00": (41.5061, -81.6995),
    "DAL00": (32.7473, -97.0945), "DEN00": (39.7439, -105.0201), "DET00": (42.3400, -83.0456),
    "GNB00": (44.5013, -88.0622), "HOU00": (29.6847, -95.4107), "IND00": (39.7601, -86.1639),
    "JAX00": (30.3239, -81.6373), "KAN00": (39.0489, -94.4839), "LAX01": (33.9535, -118.3392),
    "MIA00": (25.9580, -80.2389), "MIN01": (44.9737, -93.2581), "NAS00": (36.1665, -86.7713),
    "NOR00": (29.9511, -90.0812), "NYC01": (40.8135, -74.0745), "PHI00": (39.9008, -75.1675),
    "PHO00": (33.5276, -112.2626), "PIT00": (40.4468, -80.0158), "SEA00": (47.5952, -122.3316),
    "SFO01": (37.4030, -121.9700), "TAM00": (27.9759, -82.5033), "VEG00": (36.0909, -115.1833),
    "WAS00": (38.9078, -76.8645),
    # International and neutral sites
    "LON00": (51.5560, -0.2796), "LON01": (51.5560, -0.2796), "LON02": (51.6043, -0.0664),
    "MUN01": (48.2188, 11.6247), "FRA00": (50.0686, 8.6455), "BER00": (52.5147, 13.2395),
    "MAD01": (40.4531, -3.6883), "PAR00": (48.9245, 2.3602), "MEX00": (19.3029, -99.1505),
    "SAO00": (-23.5453, -46.4742), "RIO00": (-22.9122, -43.2302), "MEL00": (-37.8200, 144.9834),
    "DUB00": (53.3607, -6.2512),
}
# Usual home stadium, used when a game's stadium id is unknown.
HOME_STADIUM = {
    "ATL": "ATL97", "BAL": "BAL00", "NE": "BOS00", "BUF": "BUF00", "CAR": "CAR00", "CHI": "CHI98",
    "CIN": "CIN00", "CLE": "CLE00", "DAL": "DAL00", "DEN": "DEN00", "DET": "DET00", "GB": "GNB00",
    "HOU": "HOU00", "IND": "IND00", "JAX": "JAX00", "KC": "KAN00", "LAR": "LAX01", "LAC": "LAX01",
    "MIA": "MIA00", "MIN": "MIN01", "TEN": "NAS00", "NO": "NOR00", "NYG": "NYC01", "NYJ": "NYC01",
    "PHI": "PHI00", "ARI": "PHO00", "PIT": "PIT00", "SEA": "SEA00", "SF": "SFO01", "TB": "TAM00",
    "LV": "VEG00", "WAS": "WAS00",
}
INDOOR = {"dome", "closed"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS game_info(
  game_id TEXT PRIMARY KEY, season INTEGER, week INTEGER, gameday TEXT, gametime TEXT,
  home TEXT, away TEXT, roof TEXT, stadium_id TEXT, stadium TEXT, spread REAL, total REAL);
CREATE INDEX IF NOT EXISTS game_info_week ON game_info(season, week);
CREATE TABLE IF NOT EXISTS game_forecast(
  game_id TEXT PRIMARY KEY, fetched_at REAL, temp REAL, wind REAL, gust REAL,
  precip_prob REAL, precip_in REAL, snow_in REAL);
"""


def ensure_schema(conn):
    conn.executescript(SCHEMA)


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def sync_games(conn, seasons, note, force=False):
    """Venue, roof, kickoff time and Vegas lines for every game."""
    last = float(db.meta_get(conn, "last:games_info", 0) or 0)
    if not force and time.time() - last < 6 * HOUR:
        return
    note("Game venues and Vegas lines (nflverse)")
    data = get_bytes(GAMES_URL)
    if not data:
        return
    keep = {str(s) for s in seasons}
    rows = []
    for r in csv.DictReader(io.StringIO(data.decode("utf-8", "replace"))):
        if r["season"] not in keep or r["game_type"] != "REG":
            continue
        rows.append((r["game_id"], int(r["season"]), int(r["week"]), r["gameday"], r["gametime"],
                     TEAM_FIX.get(r["home_team"], r["home_team"]), TEAM_FIX.get(r["away_team"], r["away_team"]),
                     r["roof"], r["stadium_id"], r["stadium"], _f(r["spread_line"]), _f(r["total_line"])))
    conn.executemany("INSERT OR REPLACE INTO game_info VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    db.meta_set(conn, "last:games_info", time.time())
    conn.commit()


def sync_forecasts(conn, note, force=False):
    """Hourly forecast at kickoff for outdoor games in the next 8 days."""
    last = float(db.meta_get(conn, "last:forecast", 0) or 0)
    if not force and time.time() - last < 2 * HOUR:
        return
    today = dt.date.today()
    games = [dict(g) for g in conn.execute(
        "SELECT * FROM game_info WHERE gameday >= ? AND gameday <= ?",
        (today.isoformat(), (today + dt.timedelta(days=8)).isoformat()))]
    games = [g for g in games if (g["roof"] or "") not in INDOOR]
    if not games:
        db.meta_set(conn, "last:forecast", time.time())
        conn.commit()
        return
    note(f"Weather forecasts for {len(games)} outdoor games (Open-Meteo)")
    locs = []
    for g in games:
        sid = g["stadium_id"] if g["stadium_id"] in STADIUMS else HOME_STADIUM.get(g["home"])
        locs.append(STADIUMS.get(sid))
    games = [g for g, loc in zip(games, locs) if loc]
    locs = [loc for loc in locs if loc]
    params = {
        "latitude": ",".join(f"{a:.4f}" for a, _ in locs), "longitude": ",".join(f"{b:.4f}" for _, b in locs),
        "hourly": "temperature_2m,precipitation_probability,precipitation,snowfall,wind_speed_10m,wind_gusts_10m",
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch",
        "timezone": "America/New_York",  # nflverse kickoff times are US Eastern
        "start_date": min(g["gameday"] for g in games), "end_date": max(g["gameday"] for g in games),
    }
    try:
        data = get_json(f"{FORECAST_URL}?{urllib.parse.urlencode(params)}", timeout=40, retries=2)
    except Exception as e:  # the forecast service is busy or unreachable: keep the last forecast, retry in ~30 minutes
        note(f"Weather forecast unavailable right now ({e.__class__.__name__}); will retry")
        db.meta_set(conn, "last:forecast", time.time() - 1.5 * HOUR)
        conn.commit()
        return
    data = data if isinstance(data, list) else [data]
    out = []
    for g, loc in zip(games, data):
        h = (loc or {}).get("hourly") or {}
        times = h.get("time") or []
        hour = (g["gametime"] or "13:00").split(":")[0].zfill(2)
        key = f"{g['gameday']}T{hour}:00"
        if key not in times:
            continue
        i = times.index(key)
        win = range(i, min(i + 3, len(times)))  # kickoff + the next two hours
        val = lambda k: [h[k][j] for j in win if h.get(k) and h[k][j] is not None]
        avg = lambda xs: sum(xs) / len(xs) if xs else None
        out.append((g["game_id"], time.time(), (val("temperature_2m") or [None])[0], avg(val("wind_speed_10m")),
                    max(val("wind_gusts_10m") or [0]), max(val("precipitation_probability") or [0]),
                    sum(val("precipitation")), sum(val("snowfall"))))
    conn.executemany("INSERT OR REPLACE INTO game_forecast VALUES(?,?,?,?,?,?,?,?)", out)
    db.meta_set(conn, "last:forecast", time.time())
    conn.commit()


def conditions(conn, season, week):
    """team -> playing conditions for that week's game (actual weather if played, else the forecast)."""
    out = {}
    hist = {r["game_id"]: dict(r) for r in conn.execute(
        "SELECT * FROM game_weather WHERE season=? AND week=?", (season, week))}
    for g in conn.execute("SELECT i.*, f.temp AS f_temp, f.wind AS f_wind, f.gust, f.precip_prob, f.precip_in, f.snow_in, "
                          "f.fetched_at FROM game_info i LEFT JOIN game_forecast f USING(game_id) "
                          "WHERE i.season=? AND i.week=?", (season, week)):
        g = dict(g)
        roof = g["roof"] or "retractable"
        c = {"game_id": g["game_id"], "roof": roof, "stadium": g["stadium"], "gameday": g["gameday"],
             "gametime": g["gametime"], "exposed": roof in ("outdoors", "open"), "source": None,
             "temp": None, "wind": None, "rain": False, "snow": False}
        h = hist.get(g["game_id"])
        if h:
            c.update(source="actual", temp=h["temp"], wind=h["wind"], rain=bool(h["precip"]), snow=bool(h["snow"]),
                     exposed=h["roof"] in ("outdoors", "open"), text=h["text"])
        elif g["fetched_at"]:
            c.update(source="forecast", temp=g["f_temp"], wind=g["f_wind"], gust=g["gust"],
                     precip_prob=g["precip_prob"], rain=(g["precip_prob"] or 0) >= 50 and (g["precip_in"] or 0) >= 0.03,
                     snow=(g["snow_in"] or 0) >= 0.1)
        # Spread is from the home team's point of view (positive = home favored).
        tot, spr = g["total"], g["spread"]
        for team, sign in ((g["home"], 1), (g["away"], -1)):
            cc = dict(c, home=sign > 0, opp=g["away"] if sign > 0 else g["home"])
            if tot is not None and spr is not None:
                cc["implied"] = round(tot / 2 + sign * spr / 2, 1)
                cc["total"], cc["spread"] = tot, sign * spr
            out[team] = cc
    return out


def flags(c):
    """Weather conditions that matter, for an exposed game: wind, precip, cold."""
    if not c or not c.get("exposed") or c.get("source") is None:
        return {"wind": False, "precip": False, "cold": False}
    return {"wind": (c.get("wind") or 0) >= 15, "precip": bool(c.get("rain") or c.get("snow")),
            "cold": c.get("temp") is not None and c["temp"] <= 25}
