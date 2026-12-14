"""Cached access to Sleeper user/league endpoints (used for league sync)."""
import json
import time
import urllib.parse

from . import edition
from .net import get_json

BASE = "https://api.sleeper.app/v1"


def cached(conn, path, ttl):
    url = BASE + path
    row = conn.execute("SELECT body, fetched_at FROM http_cache WHERE url=?", (url,)).fetchone()
    if row and time.time() - row["fetched_at"] < ttl:
        return json.loads(row["body"])
    try:
        data = get_json(url, timeout=30)
    except Exception:
        if row:  # serve stale data when offline
            return json.loads(row["body"])
        raise
    conn.execute("INSERT OR REPLACE INTO http_cache VALUES(?,?,?)", (url, json.dumps(data), time.time()))
    conn.commit()
    return data


def user(conn, username):
    return cached(conn, f"/user/{urllib.parse.quote(username.strip())}", 24 * 3600)


def leagues(conn, user_id, season):
    return cached(conn, f"/user/{user_id}/leagues/nfl/{season}", 3600) or []


# Huddle-hosted leagues (ids starting "hl") are served from the local database in the same shapes.
def _hosted(league_id):
    """The hosted-league engine when this is one of its leagues (Huddle Leagues build only), else None."""
    if not edition.LEAGUES or not str(league_id).startswith("hl"):
        return None
    from . import hosted
    return hosted if hosted.is_hosted(league_id) else None


def league(conn, league_id):
    hosted = _hosted(league_id)
    if hosted:
        return hosted.get_league(conn, league_id)
    return cached(conn, f"/league/{league_id}", 3600)


def rosters(conn, league_id):
    hosted = _hosted(league_id)
    if hosted:
        lg = hosted.get_league(conn, league_id)
        return hosted.rosters_view(conn, lg) if lg else []
    return cached(conn, f"/league/{league_id}/rosters", 600) or []


def users(conn, league_id):
    hosted = _hosted(league_id)
    if hosted:
        lg = hosted.get_league(conn, league_id)
        return hosted.users_view(conn, lg) if lg else []
    return cached(conn, f"/league/{league_id}/users", 3600) or []


def matchups(conn, league_id, week):
    hosted = _hosted(league_id)
    if hosted:
        lg = hosted.get_league(conn, league_id)
        return hosted.matchups(conn, lg, int(week)) if lg else []
    return cached(conn, f"/league/{league_id}/matchups/{week}", 300) or []


def traded_picks(conn, league_id):
    hosted = _hosted(league_id)
    if hosted:
        lg = hosted.get_league(conn, league_id)
        return (lg or {}).get("huddle", {}).get("traded_picks") or []
    return cached(conn, f"/league/{league_id}/traded_picks", 3600) or []
