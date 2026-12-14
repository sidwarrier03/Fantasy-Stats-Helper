"""Live scoring: while NFL games are on, re-download this week's box scores about once a minute.

Only the basic box score (yards, touchdowns, catches, kicks, defense) comes in live, because that is
all fantasy scoring needs and Sleeper serves it in one small request. The heavier advanced data
(play-by-play EPA, Pro-Football-Reference, Next Gen Stats) waits until games are over: nflverse
publishes those files after games, and Huddle checks hourly whether a new version is out.
"""
import datetime as dt
import threading
import time
import traceback

from . import db

HOUR = 3600
LIVE_EVERY = 60          # seconds between box-score refreshes while games are on
IDLE_CHECK = 300         # seconds between checks for a game starting
GAME_LENGTH = 4.5 * HOUR  # a game counts as "on" from kickoff until 4.5 hours later (overtime, late stat fixes)


def _et_offset_hours(d):
    """US Eastern offset from UTC on a date (DST: 2nd Sunday of March to 1st Sunday of November)."""
    mar = dt.date(d.year, 3, 1)
    dst_start = mar + dt.timedelta(days=(6 - mar.weekday()) % 7 + 7)
    nov = dt.date(d.year, 11, 1)
    dst_end = nov + dt.timedelta(days=(6 - nov.weekday()) % 7)
    return -4 if dst_start <= d < dst_end else -5


def kickoffs(conn, season, week):
    """team -> kickoff time (unix seconds) for that week. nflverse kickoff times are US Eastern."""
    out = {}
    for g in conn.execute("SELECT home, away, gameday, gametime FROM game_info WHERE season=? AND week=?", (season, week)):
        try:
            day = dt.date.fromisoformat(g["gameday"])
            hh, mm = (g["gametime"] or "13:00").split(":")[:2]
            local = dt.datetime(day.year, day.month, day.day, int(hh), int(mm))
            ts = (local - dt.timedelta(hours=_et_offset_hours(day))).replace(tzinfo=dt.timezone.utc).timestamp()
        except (TypeError, ValueError):
            continue
        out[g["home"]] = out[g["away"]] = ts
    if not out:  # fall back to Sleeper's schedule dates at 1pm Eastern
        for g in conn.execute("SELECT home, away, date FROM schedule WHERE season=? AND week=?", (season, week)):
            try:
                day = dt.date.fromisoformat(g["date"])
                ts = dt.datetime(day.year, day.month, day.day, 13 - _et_offset_hours(day), tzinfo=dt.timezone.utc).timestamp()
                out[g["home"]] = out[g["away"]] = ts
            except (TypeError, ValueError):
                pass
    return out


def _season_week(conn):
    st = db.meta_get(conn, "nfl_state", {}) or {}
    try:
        return int(st.get("season")), int(st.get("week"))
    except (TypeError, ValueError):
        return None, None


def games_live(conn):
    """(season, week) while any game of the current NFL week is in progress, else None."""
    season, week = _season_week(conn)
    if not season:
        return None
    now = time.time()
    if any(k <= now <= k + GAME_LENGTH for k in kickoffs(conn, season, week).values()):
        return season, week
    return None


def next_kickoff(conn):
    """Unix time of the next kickoff this week (None if there isn't one)."""
    season, week = _season_week(conn)
    if not season:
        return None
    now = time.time()
    upcoming = [k for k in kickoffs(conn, season, week).values() if k > now]
    return min(upcoming) if upcoming else None


def bump_live(conn):
    """New live numbers: clear cached results without telling open pages that a full update happened."""
    db.meta_set(conn, "live_version", time.time())
    conn.commit()


class LiveTicker(threading.Thread):
    """Runs beside the regular updater. Sleeps until kickoff, then refreshes box scores every minute."""

    def __init__(self, updater, every=LIVE_EVERY):
        super().__init__(daemon=True)
        self.updater = updater
        self.every = max(20, every)
        self.status = {"live": False, "last": None, "error": None, "week": None, "next_kickoff": None}
        self.stop = threading.Event()

    def tick(self):
        """One check. Returns the number of seconds to wait before the next one."""
        conn = db.connect(self.updater.db_path)
        try:
            live = games_live(conn)
            self.status["live"] = bool(live)
            self.status["next_kickoff"] = next_kickoff(conn)
            if not live:
                nk = self.status["next_kickoff"]
                return max(20, min(IDLE_CHECK, (nk - time.time()) if nk else IDLE_CHECK))
            season, week = live
            self.status["week"] = {"season": season, "week": week}
            n = self.updater.sync_live_week(conn, season, week)
            bump_live(conn)
            self.status.update(last=time.time(), error=None, rows=n)
            return self.every
        except Exception as e:  # a blip must never stop live scoring for the rest of the day
            self.status["error"] = str(e)
            traceback.print_exc()
            return self.every
        finally:
            conn.close()

    def run(self):
        while not self.stop.is_set():
            self.stop.wait(self.tick())
