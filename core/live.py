"""Live scoring: while NFL games are on, re-download this week's box scores about once a minute.

Only the basic box score (yards, touchdowns, catches, kicks, defense) comes in live, because that is
all fantasy scoring needs and Sleeper serves it in one small request. The heavier advanced data
(play-by-play EPA, Pro-Football-Reference, Next Gen Stats) waits until games are over: nflverse
publishes those files after games, and Huddle checks hourly whether a new version is out.
"""
import threading
import time
import traceback

from . import db

HOUR = 3600
LIVE_EVERY = 60          # seconds between box-score refreshes while games are on
IDLE_CHECK = 300         # seconds between checks for a game starting
GAME_LENGTH = 4.5 * HOUR  # a game counts as "on" from kickoff until 4.5 hours later (overtime, late stat fixes)


def _season_week(conn):
    st = db.meta_get(conn, "nfl_state", {}) or {}
    try:
        return int(st.get("season")), int(st.get("week"))
    except (TypeError, ValueError):
        return None, None


def games_live(conn):
    """(season, week) while any game of the current NFL week is in progress, else None."""
    from . import hosted
    season, week = _season_week(conn)
    if not season:
        return None
    now = time.time()
    if any(k <= now <= k + GAME_LENGTH for k in hosted.kickoffs(conn, season, week).values()):
        return season, week
    return None


def next_kickoff(conn):
    """Unix time of the next kickoff this week (None if there isn't one)."""
    from . import hosted
    season, week = _season_week(conn)
    if not season:
        return None
    now = time.time()
    upcoming = [k for k in hosted.kickoffs(conn, season, week).values() if k > now]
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
