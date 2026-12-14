"""Which build of Huddle this is.

  leagues  Huddle Leagues: the stats database and fantasy tools, plus Huddle-hosted leagues
           (accounts, draft, lineups, trades, waivers, matchups, playoffs, the in-season tournament).
  stats    Huddle Stats: the stats database and fantasy tools only. tools/build.py makes this build
           without the league code, so it can't be switched on there.

The repository itself is the Leagues build; `python3 huddle.py --edition stats` runs it as Huddle Stats.
"""
import os

# The files only the Leagues build has (the Stats build is packaged without them).
LEAGUE_FILES = ("core/hosted.py", "core/hosted_api.py", "core/hosted_import.py", "core/tournament.py", "core/accounts.py")
LEAGUE_WEB = ("web/js/views/hl.js", "web/js/views/hleague.js", "web/js/views/hl_team.js", "web/js/views/hl_players.js",
              "web/js/views/hl_trades.js", "web/js/views/hl_draft.js")

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AVAILABLE = all(os.path.exists(os.path.join(_ROOT, f)) for f in LEAGUE_FILES)
LEAGUES = AVAILABLE
EXPLICIT = False  # True when chosen with --edition rather than detected


def use(name):
    """Pick the build for this run: "stats" or "leagues"."""
    global LEAGUES, EXPLICIT
    if name == "leagues" and not AVAILABLE:
        raise SystemExit("This is Huddle Stats, which doesn't include hosted leagues. Download Huddle Leagues for those.")
    LEAGUES = name == "leagues"
    EXPLICIT = True


def key():
    return "leagues" if LEAGUES else "stats"


def name():
    return "Huddle Leagues" if LEAGUES else "Huddle Stats"


def default_port():
    """Different ports, so both builds can be installed and running at the same time."""
    return 8765 if LEAGUES else 8766
