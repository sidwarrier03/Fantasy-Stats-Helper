"""Huddle-hosted fantasy leagues: the game engine.

Data follows Sleeper's model (league, rosters, users, matchups, transactions, drafts, picks), so the
same objects are served through a Sleeper-compatible API and every Huddle tool built for Sleeper
leagues (power rankings, Start/Sit, trade finder, waiver wire) works on hosted leagues too.

Modes
  live    plays the current NFL season: players lock at kickoff, points update as stats sync.
  replay  plays a past season one week at a time: the commissioner advances the week, and that
          week's real results are revealed. Good for the offseason and for testing.
"""
import datetime as dt
import json
import random
import secrets
import threading
import time

from . import accounts

LOCK = threading.RLock()  # serializes every change to hosted leagues (the server is multi-threaded)

FANTASY_POS = ("QB", "RB", "WR", "TE", "K", "DEF")
SLOT_ELIGIBLE = {
    "QB": {"QB"}, "RB": {"RB"}, "WR": {"WR"}, "TE": {"TE"}, "K": {"K"}, "DEF": {"DEF"},
    "FLEX": {"RB", "WR", "TE"}, "WRRB_FLEX": {"RB", "WR"}, "REC_FLEX": {"WR", "TE"},
    "SUPER_FLEX": {"QB", "RB", "WR", "TE"},
}
SLOT_ORDER = ["QB", "RB", "WR", "TE", "K", "DEF", "REC_FLEX", "WRRB_FLEX", "FLEX", "SUPER_FLEX"]
RESERVE_OK = {"IR", "Out", "PUP", "Sus", "NA", "COV", "DNR"}

_BASE_SCORING = {
    "pass_yd": 0.04, "pass_td": 4, "pass_int": -1, "pass_2pt": 2,
    "rush_yd": 0.1, "rush_td": 6, "rush_2pt": 2,
    "rec": 1, "rec_yd": 0.1, "rec_td": 6, "rec_2pt": 2,
    "fum_lost": -2, "fum_rec_td": 6,
    "fgm_0_19": 3, "fgm_20_29": 3, "fgm_30_39": 3, "fgm_40_49": 4, "fgm_50p": 5, "fgmiss": -1, "xpm": 1, "xpmiss": -1,
    "def_td": 6, "sack": 1, "int": 2, "fum_rec": 2, "safe": 2, "ff": 1, "blk_kick": 2,
    "def_st_td": 6, "def_st_ff": 1, "def_st_fum_rec": 1, "st_td": 6, "st_ff": 1, "st_fum_rec": 1,
    "pts_allow_0": 10, "pts_allow_1_6": 7, "pts_allow_7_13": 4, "pts_allow_14_20": 1, "pts_allow_21_27": 0,
    "pts_allow_28_34": -1, "pts_allow_35p": -4,
}
SCORING_PRESETS = {"ppr": dict(_BASE_SCORING), "half": dict(_BASE_SCORING, rec=0.5), "std": dict(_BASE_SCORING, rec=0)}
ROSTER_PRESETS = {
    "standard": ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "K", "DEF"] + ["BN"] * 6 + ["IR"],
    "3wr": ["QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "K", "DEF"] + ["BN"] * 6 + ["IR"],
    "superflex": ["QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "FLEX", "SUPER_FLEX"] + ["BN"] * 8 + ["IR", "IR"],
    "nokdef": ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "FLEX"] + ["BN"] * 6 + ["IR"],
}


def playoff_rounds(n):
    """Rounds needed for an n-team bracket (top seeds get byes when n isn't a power of two)."""
    n = int(n or 0)
    return 0 if n < 2 else (n - 1).bit_length()

SCHEMA = """
CREATE TABLE IF NOT EXISTS hl_leagues(league_id TEXT PRIMARY KEY, data TEXT, created REAL);
CREATE TABLE IF NOT EXISTS hl_rosters(league_id TEXT, roster_id INTEGER, data TEXT, PRIMARY KEY(league_id, roster_id));
CREATE TABLE IF NOT EXISTS hl_lineups(league_id TEXT, roster_id INTEGER, week INTEGER, starters TEXT,
  PRIMARY KEY(league_id, roster_id, week));
CREATE TABLE IF NOT EXISTS hl_schedule(league_id TEXT, week INTEGER, roster_id INTEGER, matchup_id INTEGER,
  PRIMARY KEY(league_id, week, roster_id));
CREATE TABLE IF NOT EXISTS hl_transactions(txn_id TEXT PRIMARY KEY, league_id TEXT, week INTEGER, type TEXT,
  status TEXT, created REAL, data TEXT);
CREATE INDEX IF NOT EXISTS hl_txn_league ON hl_transactions(league_id, created);
CREATE TABLE IF NOT EXISTS hl_drafts(draft_id TEXT PRIMARY KEY, league_id TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS hl_picks(draft_id TEXT, pick_no INTEGER, data TEXT, PRIMARY KEY(draft_id, pick_no));
CREATE TABLE IF NOT EXISTS hl_waivers(league_id TEXT, player_id TEXT, since REAL, PRIMARY KEY(league_id, player_id));
"""


class GameError(ValueError):
    """A rule of the game was broken; the message is shown to the player."""


def ensure_schema(conn):
    conn.executescript(SCHEMA)


def is_hosted(league_id):
    return str(league_id or "").startswith("hl")


def _id(prefix):
    return prefix + "".join(random.choice("0123456789") for _ in range(12))


# ---------------------------------------------------------------------- storage
def get_league(conn, lid):
    r = conn.execute("SELECT data FROM hl_leagues WHERE league_id=?", (lid,)).fetchone()
    return json.loads(r[0]) if r else None


def _save_league(conn, lg):
    conn.execute("INSERT OR REPLACE INTO hl_leagues VALUES(?,?,COALESCE((SELECT created FROM hl_leagues WHERE league_id=?),?))",
                 (lg["league_id"], json.dumps(lg), lg["league_id"], time.time()))


def get_rosters(conn, lid):
    return [json.loads(r[0]) for r in conn.execute(
        "SELECT data FROM hl_rosters WHERE league_id=? ORDER BY roster_id", (lid,))]


def get_roster(conn, lid, rid):
    r = conn.execute("SELECT data FROM hl_rosters WHERE league_id=? AND roster_id=?", (lid, int(rid))).fetchone()
    return json.loads(r[0]) if r else None


def _save_roster(conn, r):
    conn.execute("INSERT OR REPLACE INTO hl_rosters VALUES(?,?,?)", (r["league_id"], r["roster_id"], json.dumps(r)))


def _txn(conn, lg, typ, status, data, week=None):
    tid = _id("ht")
    now = time.time()
    data = dict(data, transaction_id=tid, type=typ, status=status, created=int(now * 1000),
                status_updated=int(now * 1000), leg=week or current_week(conn, lg))
    conn.execute("INSERT INTO hl_transactions VALUES(?,?,?,?,?,?,?)",
                 (tid, lg["league_id"], data["leg"], typ, status, now, json.dumps(data)))
    return data


def _update_txn(conn, t):
    t["status_updated"] = int(time.time() * 1000)
    conn.execute("UPDATE hl_transactions SET status=?, data=? WHERE txn_id=?", (t["status"], json.dumps(t), t["transaction_id"]))


def transactions(conn, lid, status=None, typ=None, limit=200):
    q = "SELECT data FROM hl_transactions WHERE league_id=?"
    args = [lid]
    if status:
        q += " AND status=?"
        args.append(status)
    if typ:
        q += " AND type=?"
        args.append(typ)
    q += " ORDER BY created DESC LIMIT ?"
    args.append(limit)
    return [json.loads(r[0]) for r in conn.execute(q, args)]


# ---------------------------------------------------------------------- league basics
def starter_slots(lg):
    return [s for s in lg["roster_positions"] if s not in ("BN", "IR", "TAXI")]


def max_active(lg):
    return sum(1 for s in lg["roster_positions"] if s not in ("IR", "TAXI"))


def taxi_slots(lg):
    return int(lg["settings"].get("taxi_slots") or 0)


def active_players(roster):
    """Players who count against the roster limit and can start (not on IR or the taxi squad)."""
    held = set(roster.get("reserve") or []) | set(roster.get("taxi") or [])
    return [p for p in roster["players"] if p not in held]


def reserve_slots(lg):
    return lg["roster_positions"].count("IR")


def is_commish(lg, user):
    return bool(user) and (lg["huddle"]["commissioner_id"] == user["user_id"])


def roster_of(conn, lg, user):
    if not user:
        return None
    for r in get_rosters(conn, lg["league_id"]):
        if r.get("owner_id") == user["user_id"] or user["user_id"] in (r.get("co_owners") or []):
            return r
    return None


def owns(roster, user):
    return bool(user and roster) and (roster.get("owner_id") == user["user_id"] or user["user_id"] in (roster.get("co_owners") or []))


def auto_managed(roster):
    """Computer teams, and imported teams nobody has claimed yet, get their lineups set for them."""
    return bool(roster.get("cpu") or roster.get("unclaimed"))


def can_manage(conn, lg, user, roster):
    """Owners manage their own team; the commissioner also manages computer-run and open teams."""
    if not user or not roster:
        return False
    return owns(roster, user) or (is_commish(lg, user) and (roster.get("cpu") or not roster.get("owner_id")))


def team_name(r):
    return (r.get("metadata") or {}).get("team_name") or f"Team {r['roster_id']}"


def _player_info(conn, pids):
    if not pids:
        return {}
    marks = ",".join("?" * len(pids))
    return {r["player_id"]: dict(r) for r in conn.execute(
        f"SELECT player_id, full_name, pos, team, injury_status, injury_body_part, age, years_exp FROM players "
        f"WHERE player_id IN ({marks})", list(pids))}


# ---------------------------------------------------------------------- weeks and time
def reg_weeks(lg):
    s = lg["settings"]
    return list(range(s["start_week"], s["playoff_week_start"]))


def playoff_weeks(lg):
    s = lg["settings"]
    n = playoff_rounds(s["playoff_teams"])
    return list(range(s["playoff_week_start"], s["playoff_week_start"] + n))


def last_week(lg):
    pw = playoff_weeks(lg)
    return pw[-1] if pw else reg_weeks(lg)[-1]


def current_week(conn, lg):
    if lg["huddle"]["mode"] == "replay":
        return lg["huddle"]["week"]
    from . import queries
    wi = queries.week_info(conn)
    if int(lg["season"]) > int(wi["season"] or 0):  # next season's league, before that season starts
        return lg["settings"]["start_week"]
    if int(lg["season"]) < int(wi["season"] or 0):
        return last_week(lg)
    w = wi["upcoming"] or wi["week"] or lg["settings"]["start_week"]
    return max(lg["settings"]["start_week"], min(w, last_week(lg)))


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


def player_locked(conn, lg, pid, week, team=None, kicks=None):
    """In live leagues a player locks when his game kicks off. Replay weeks only lock once played."""
    if lg["huddle"]["mode"] == "replay":
        return week < current_week(conn, lg)
    if week < current_week(conn, lg):
        return True
    if week > current_week(conn, lg):
        return False
    if team is None:
        r = conn.execute("SELECT team FROM players WHERE player_id=?", (pid,)).fetchone()
        team = r[0] if r else None
    kicks = kicks if kicks is not None else kickoffs(conn, int(lg["season"]), week)
    k = kicks.get(team)
    return bool(k and time.time() >= k)


def week_final(conn, lg, week):
    if lg["huddle"]["mode"] == "replay":
        return week < lg["huddle"]["week"]
    games = conn.execute("SELECT status, date FROM schedule WHERE season=? AND week=?", (int(lg["season"]), week)).fetchall()
    if not games:
        return False
    if all(g["status"] == "complete" for g in games):
        return True
    # Sleeper's schedule status can lag; treat a week as final 36 hours after its last game day.
    last = max(dt.date.fromisoformat(g["date"]) for g in games if g["date"])
    return dt.date.today() > last + dt.timedelta(days=1)


# ---------------------------------------------------------------------- scoring
def week_points(conn, lg, week):
    """pid -> fantasy points that week under this league's scoring (hidden for replay weeks not yet played)."""
    if lg["huddle"]["mode"] == "replay" and week >= lg["huddle"]["week"]:
        return {}
    from . import queries
    ss = {k: v for k, v in lg["scoring_settings"].items() if isinstance(v, (int, float)) and v}
    key = ("hlpts", int(lg["season"]), week, json.dumps(ss, sort_keys=True))

    def build():
        out = {}
        for r in conn.execute("SELECT player_id, raw FROM stats WHERE season=? AND week=?", (int(lg["season"]), week)):
            raw = json.loads(r["raw"]) if r["raw"] else {}
            out[r["player_id"]] = round(sum(raw.get(k, 0) * v for k, v in ss.items()), 2)
        return out
    return queries.memo(conn, key, build)


def week_projections(conn, lg, week):
    """pid -> projected points that week under this league's scoring."""
    from . import queries
    return {pid: p["pts"] for pid, p in queries.proj_rows(conn, int(lg["season"]), week, f"league:{lg['league_id']}").items()}


# ---------------------------------------------------------------------- lineups
def lineup_for(conn, lg, roster, week):
    r = conn.execute("SELECT starters FROM hl_lineups WHERE league_id=? AND roster_id=? AND week=?",
                     (lg["league_id"], roster["roster_id"], week)).fetchone()
    if r:
        return json.loads(r[0])
    return list(roster.get("starters") or [])


def _fit_starters(lg, starters):
    n = len(starter_slots(lg))
    s = [p for p in (starters or [])][:n]
    return s + ["0"] * (n - len(s))


def set_lineup(conn, lg, user, rid, starters):
    with LOCK:
        roster = get_roster(conn, lg["league_id"], rid)
        if not can_manage(conn, lg, user, roster):
            raise GameError("You can only set your own lineup.")
        week = current_week(conn, lg)
        slots = starter_slots(lg)
        new = _fit_starters(lg, [str(p) if p else "0" for p in starters])
        old = _fit_starters(lg, roster.get("starters"))
        info = _player_info(conn, [p for p in new + old if p != "0"])
        kicks = kickoffs(conn, int(lg["season"]), week)
        active = set(active_players(roster))
        seen = set()
        for i, (slot, pid) in enumerate(zip(slots, new)):
            o = old[i]
            o_locked = o != "0" and player_locked(conn, lg, o, week, (info.get(o) or {}).get("team"), kicks)
            if o_locked and pid != o:
                raise GameError(f"{(info.get(o) or {}).get('full_name', o)}'s game has started, so he can't be moved.")
            if pid == "0":
                continue
            if pid in seen:
                raise GameError("A player can only fill one spot.")
            seen.add(pid)
            if pid not in active:
                raise GameError("That player isn't on your active roster.")
            p = info.get(pid) or {}
            if p.get("pos") not in SLOT_ELIGIBLE.get(slot, set()):
                raise GameError(f"{p.get('full_name', pid)} can't play {slot.replace('_', ' ')}.")
            if pid != o and player_locked(conn, lg, pid, week, p.get("team"), kicks):
                raise GameError(f"{p.get('full_name', pid)}'s game has started, so he can't be moved into your lineup.")
        roster["starters"] = new
        _save_roster(conn, roster)
        conn.commit()
        return roster


def best_lineup(conn, lg, roster, week, values=None):
    """Highest-projected legal lineup, keeping any locked starters where they are."""
    values = values if values is not None else week_projections(conn, lg, week)
    slots = starter_slots(lg)
    cur = _fit_starters(lg, roster.get("starters"))
    active = active_players(roster)
    info = _player_info(conn, active + [p for p in cur if p != "0"])
    kicks = kickoffs(conn, int(lg["season"]), week)
    out = ["0"] * len(slots)
    used = set()
    for i, p in enumerate(cur):  # locked players stay put
        if p != "0" and player_locked(conn, lg, p, week, (info.get(p) or {}).get("team"), kicks):
            out[i] = p
            used.add(p)
    pool = sorted([p for p in active if p not in used and not player_locked(conn, lg, p, week, (info.get(p) or {}).get("team"), kicks)],
                  key=lambda p: -(values.get(p) or 0))
    for i in sorted(range(len(slots)), key=lambda i: SLOT_ORDER.index(slots[i]) if slots[i] in SLOT_ORDER else 99):
        if out[i] != "0":
            continue
        pick = next((p for p in pool if p not in used and (info.get(p) or {}).get("pos") in SLOT_ELIGIBLE.get(slots[i], set())), None)
        if pick:
            out[i] = pick
            used.add(pick)
    return out


def optimize(conn, lg, user, rid, values=None):
    with LOCK:
        roster = get_roster(conn, lg["league_id"], rid)
        if not can_manage(conn, lg, user, roster):
            raise GameError("You can only set your own lineup.")
        roster["starters"] = best_lineup(conn, lg, roster, current_week(conn, lg), values)
        _save_roster(conn, roster)
        conn.commit()
        return roster


def _clean_lineup(lg, roster):
    """Remove anyone who is no longer on the active roster from the starting lineup."""
    active = set(active_players(roster))
    roster["starters"] = [p if p in active else "0" for p in _fit_starters(lg, roster.get("starters"))]


# ---------------------------------------------------------------------- schedule, matchups, standings
def _round_robin(ids):
    ids = list(ids)
    n = len(ids)
    rounds = []
    for _ in range(n - 1):
        rounds.append([(ids[i], ids[n - 1 - i]) for i in range(n // 2)])
        ids = [ids[0], ids[-1]] + ids[1:-1]
    return rounds


def _make_schedule(conn, lg):
    rids = [r["roster_id"] for r in get_rosters(conn, lg["league_id"])]
    random.shuffle(rids)
    if len(rids) % 2:
        rids.append(None)  # odd number of teams: one team has a bye each week
    rounds = _round_robin(rids)
    conn.execute("DELETE FROM hl_schedule WHERE league_id=?", (lg["league_id"],))
    for i, w in enumerate(reg_weeks(lg)):
        for mid, (a, b) in enumerate([x for x in rounds[i % len(rounds)] if None not in x], start=1):
            conn.executemany("INSERT INTO hl_schedule VALUES(?,?,?,?)", [(lg["league_id"], w, a, mid), (lg["league_id"], w, b, mid)])


def roster_week(conn, lg, roster, week, pts=None, proj=None):
    """A roster's lineup and points for one week, in Sleeper's matchup shape."""
    pts = pts if pts is not None else week_points(conn, lg, week)
    starters = _fit_starters(lg, lineup_for(conn, lg, roster, week))
    sp = [round(pts.get(p, 0.0), 2) if p != "0" else 0.0 for p in starters]
    out = {"roster_id": roster["roster_id"], "starters": starters, "starters_points": sp,
           "players": list(roster["players"]), "players_points": {p: pts.get(p, 0.0) for p in roster["players"] if p in pts},
           "points": round(sum(sp), 2)}
    if proj is not None:
        out["projected"] = round(sum((proj.get(p) or 0) for p in starters if p != "0"), 2)
    return out


def matchups(conn, lg, week, with_proj=False):
    sched = {r["roster_id"]: r["matchup_id"] for r in conn.execute(
        "SELECT roster_id, matchup_id FROM hl_schedule WHERE league_id=? AND week=?", (lg["league_id"], week))}
    pts = week_points(conn, lg, week)
    proj = week_projections(conn, lg, week) if with_proj else None
    out = []
    for r in get_rosters(conn, lg["league_id"]):
        m = roster_week(conn, lg, r, week, pts, proj)
        m["matchup_id"] = sched.get(r["roster_id"])
        out.append(m)
    return out


def standings(conn, lg):
    rows = []
    for r in get_rosters(conn, lg["league_id"]):
        s = r["settings"]
        rows.append({"roster_id": r["roster_id"], "team_name": team_name(r), "owner_id": r.get("owner_id"),
                     "cpu": r.get("cpu", False), "wins": s["wins"], "losses": s["losses"], "ties": s["ties"],
                     "pf": round(s["fpts"] + s["fpts_decimal"] / 100, 2),
                     "pa": round(s["fpts_against"] + s["fpts_against_decimal"] / 100, 2),
                     "waiver_position": s.get("waiver_position"), "waiver_budget_used": s.get("waiver_budget_used", 0)})
    rows.sort(key=lambda x: (-(x["wins"] + 0.5 * x["ties"]), -x["pf"]))
    for i, x in enumerate(rows):
        x["rank"] = i + 1
    return rows


def _add_wlt(r, outcome):
    r["settings"][{"W": "wins", "L": "losses", "T": "ties"}[outcome]] += 1


def _add_result(r, pf, pa, outcome):
    s = r["settings"]
    tot = round(s["fpts"] + s["fpts_decimal"] / 100 + pf, 2)
    s["fpts"], s["fpts_decimal"] = int(tot), int(round((tot - int(tot)) * 100))
    tot = round(s["fpts_against"] + s["fpts_against_decimal"] / 100 + pa, 2)
    s["fpts_against"], s["fpts_against_decimal"] = int(tot), int(round((tot - int(tot)) * 100))
    s[{"W": "wins", "L": "losses", "T": "ties"}[outcome]] += 1


def _bracket_positions(size):
    """Seed numbers in standard bracket order, e.g. 8 -> [1, 8, 4, 5, 2, 7, 3, 6]."""
    order = [1]
    while len(order) < size:
        m = len(order) * 2 + 1
        order = [x for seed in order for x in (seed, m - seed)]
    return order


def fixed_bracket(lg):
    """Sleeper's default keeps the bracket fixed; 'Re-seed' pairs the best seed left with the worst each round."""
    return lg["settings"].get("playoff_seed_type", 1) == 0


def _seed_playoffs(conn, lg, seeds=None):
    n = lg["settings"]["playoff_teams"]
    seeds = seeds or [x["roster_id"] for x in standings(conn, lg)][:n]
    br = lg["huddle"]["bracket"] = {"seeds": seeds, "rounds": [], "fixed": fixed_bracket(lg)}
    if br["fixed"]:
        size = 2 ** playoff_rounds(len(seeds))
        br["path"] = [seeds[i - 1] if i <= len(seeds) else None for i in _bracket_positions(size)]
    _schedule_playoff_round(conn, lg, seeds, first=True)


def _schedule_playoff_round(conn, lg, alive, first=False):
    br = lg["huddle"]["bracket"]
    seeds = br["seeds"]
    if br.get("fixed"):
        path = br["path"]
        pairs = [(path[i], path[i + 1]) for i in range(0, len(path), 2) if path[i] and path[i + 1]]
        byes = [path[i] or path[i + 1] for i in range(0, len(path), 2) if not (path[i] and path[i + 1])]
    else:
        order = sorted(alive, key=seeds.index)
        nbye = 2 ** playoff_rounds(len(order)) - len(order)  # top seeds sit out until the field is a power of two
        byes, playing = order[:nbye], order[nbye:]
        pairs = [(playing[i], playing[-1 - i]) for i in range(len(playing) // 2)]
    week = playoff_weeks(lg)[len(br["rounds"])]
    rnd = {"week": week, "byes": byes, "games": [{"matchup_id": i + 1, "teams": list(p), "winner": None} for i, p in enumerate(pairs)]}
    lg["huddle"]["bracket"]["rounds"].append(rnd)
    conn.execute("DELETE FROM hl_schedule WHERE league_id=? AND week=?", (lg["league_id"], week))
    for g in rnd["games"]:
        for rid in g["teams"]:
            conn.execute("INSERT INTO hl_schedule VALUES(?,?,?,?)", (lg["league_id"], week, rid, g["matchup_id"]))


def _finalize_week(conn, lg, week):
    rosters = {r["roster_id"]: r for r in get_rosters(conn, lg["league_id"])}
    for r in rosters.values():  # snapshot lineups as they stood
        conn.execute("INSERT OR IGNORE INTO hl_lineups VALUES(?,?,?,?)",
                     (lg["league_id"], r["roster_id"], week, json.dumps(_fit_starters(lg, r.get("starters")))))
    res = {m["roster_id"]: m for m in matchups(conn, lg, week)}
    pairs = {}
    for m in res.values():
        if m["matchup_id"]:
            pairs.setdefault(m["matchup_id"], []).append(m)
    if week in reg_weeks(lg):
        for side in pairs.values():
            if len(side) != 2:
                continue
            a, b = side
            out = "T" if a["points"] == b["points"] else ("W" if a["points"] > b["points"] else "L")
            _add_result(rosters[a["roster_id"]], a["points"], b["points"], out)
            _add_result(rosters[b["roster_id"]], b["points"], a["points"], {"W": "L", "L": "W", "T": "T"}[out])
        if lg["settings"].get("league_average_match"):  # everyone also plays the league median each week
            scores = sorted(m["points"] for m in res.values() if m["matchup_id"])
            if scores:
                k = len(scores)
                median = scores[k // 2] if k % 2 else (scores[k // 2 - 1] + scores[k // 2]) / 2
                for m in res.values():
                    if m["matchup_id"]:
                        _add_wlt(rosters[m["roster_id"]], "T" if m["points"] == median else ("W" if m["points"] > median else "L"))
        for r in rosters.values():
            _save_roster(conn, r)
        if week == reg_weeks(lg)[-1] and playoff_weeks(lg):
            _seed_playoffs(conn, lg)
    elif week in playoff_weeks(lg):
        br = lg["huddle"]["bracket"]
        rnd = next((x for x in br["rounds"] if x["week"] == week), None)
        if rnd:
            seeds = br["seeds"]
            for g in rnd["games"]:
                a, b = g["teams"]
                pa, pb = res[a]["points"], res[b]["points"]
                g["points"] = [pa, pb]
                g["winner"] = a if pa > pb or (pa == pb and seeds.index(a) < seeds.index(b)) else b
            alive = rnd["byes"] + [g["winner"] for g in rnd["games"]]
            if br.get("fixed"):  # winners move along their side of the bracket
                won = {x for x in alive}
                path = br["path"]
                br["path"] = [next((x for x in (path[i], path[i + 1]) if x in won), None) for i in range(0, len(path), 2)]
            if len(alive) == 1:
                lg["huddle"]["champion"] = alive[0]
                lg["status"] = "complete"
            elif week < playoff_weeks(lg)[-1]:
                _schedule_playoff_round(conn, lg, alive)
    lg["huddle"]["finalized_week"] = week
    from . import tournament
    tournament.on_week_final(conn, lg, week, {rid: m["points"] for rid, m in res.items()})


def tick(conn, lg):
    """Bring a league up to date: finalize finished weeks, run waivers when due, set CPU lineups."""
    if lg["status"] not in ("in_season",):
        return lg
    with LOCK:
        lg = get_league(conn, lg["league_id"])
        changed = False
        w = lg["huddle"].get("finalized_week") or (lg["settings"]["start_week"] - 1)
        while w + 1 <= last_week(lg) and week_final(conn, lg, w + 1) and lg["status"] == "in_season":
            _finalize_week(conn, lg, w + 1)
            w += 1
            changed = True
        if lg["huddle"]["mode"] == "live" and _waivers_due(lg):
            _process_waivers(conn, lg)
            changed = True
        week = current_week(conn, lg)
        if lg["huddle"].get("cpu_lineup_week") != week and lg["status"] == "in_season":
            for r in get_rosters(conn, lg["league_id"]):
                if auto_managed(r):
                    r["starters"] = best_lineup(conn, lg, r, week)
                    _save_roster(conn, r)
            lg["huddle"]["cpu_lineup_week"] = week
            changed = True
        if changed:
            _save_league(conn, lg)
            conn.commit()
        return lg


def advance_week(conn, lg, user):
    """Replay leagues: the commissioner plays the current week and moves to the next."""
    if lg["huddle"]["mode"] != "replay":
        raise GameError("Only replay leagues advance by hand; live leagues follow the NFL calendar.")
    if not is_commish(lg, user):
        raise GameError("Only the commissioner can advance the week.")
    if lg["status"] != "in_season":
        raise GameError("Finish the draft first." if lg["status"] in ("pre_draft", "drafting") else "The season is over.")
    if lg["huddle"]["week"] > last_week(lg):
        raise GameError("The season is over.")
    with LOCK:
        lg = get_league(conn, lg["league_id"])
        lg["huddle"]["week"] += 1
        _save_league(conn, lg)
        conn.commit()
        lg = tick(conn, lg)
        lg = get_league(conn, lg["league_id"])
        _process_waivers(conn, lg)  # waivers clear between weeks
        lg["huddle"]["cpu_lineup_week"] = None
        _save_league(conn, lg)
        conn.commit()
        return tick(conn, lg)


# ---------------------------------------------------------------------- players: availability, add/drop, waivers
def owners(conn, lid):
    """pid -> roster_id for every rostered player in the league."""
    out = {}
    for r in get_rosters(conn, lid):
        for p in r["players"]:
            out[p] = r["roster_id"]
    return out


def on_waivers(conn, lg, pid, team=None, week=None, kicks=None):
    if conn.execute("SELECT 1 FROM hl_waivers WHERE league_id=? AND player_id=?", (lg["league_id"], pid)).fetchone():
        return True
    if lg["huddle"]["mode"] == "live":  # free agents lock at kickoff and clear on the next waiver run
        week = week or current_week(conn, lg)
        return player_locked(conn, lg, pid, week, team, kicks)
    return False


def _check_drop(conn, lg, roster, drop, week):
    if not drop:
        return
    if drop not in roster["players"]:
        raise GameError("You can only drop players on your roster.")
    if drop in _fit_starters(lg, roster.get("starters")) and player_locked(conn, lg, drop, week):
        raise GameError("That player's game has started, so he can't be dropped this week.")


def _room(lg, roster, add_n=1, drop_n=0):
    return len(active_players(roster)) + add_n - drop_n <= max_active(lg)


def _do_drop(conn, lg, roster, pid):
    roster["players"] = [p for p in roster["players"] if p != pid]
    roster["reserve"] = [p for p in (roster.get("reserve") or []) if p != pid]
    roster["taxi"] = [p for p in (roster.get("taxi") or []) if p != pid]
    _clean_lineup(lg, roster)
    conn.execute("INSERT OR REPLACE INTO hl_waivers VALUES(?,?,?)", (lg["league_id"], pid, time.time()))


def add_free_agent(conn, lg, user, rid, add, drop=None):
    with LOCK:
        if lg["status"] != "in_season":
            raise GameError("Adds open once the draft is done.")
        roster = get_roster(conn, lg["league_id"], rid)
        if not can_manage(conn, lg, user, roster):
            raise GameError("You can only change your own roster.")
        week = current_week(conn, lg)
        if add in owners(conn, lg["league_id"]):
            raise GameError("That player is already on a team.")
        if on_waivers(conn, lg, add):
            raise GameError("That player is on waivers. Put in a claim instead.")
        _check_drop(conn, lg, roster, drop, week)
        if not _room(lg, roster, 1, 1 if drop else 0):
            raise GameError("Your roster is full. Choose a player to drop.")
        if drop:
            _do_drop(conn, lg, roster, drop)
        roster["players"].append(add)
        roster["settings"]["total_moves"] = roster["settings"].get("total_moves", 0) + 1
        _save_roster(conn, roster)
        t = _txn(conn, lg, "free_agent", "complete", {"roster_ids": [roster["roster_id"]], "adds": {add: roster["roster_id"]},
                                                       "drops": {drop: roster["roster_id"]} if drop else None,
                                                       "creator": user["user_id"]}, week)
        conn.commit()
        return t


def drop_player(conn, lg, user, rid, pid):
    with LOCK:
        roster = get_roster(conn, lg["league_id"], rid)
        if not can_manage(conn, lg, user, roster):
            raise GameError("You can only change your own roster.")
        week = current_week(conn, lg)
        _check_drop(conn, lg, roster, pid, week)
        _do_drop(conn, lg, roster, pid)
        _save_roster(conn, roster)
        t = _txn(conn, lg, "free_agent", "complete", {"roster_ids": [roster["roster_id"]], "adds": None,
                                                       "drops": {pid: roster["roster_id"]}, "creator": user["user_id"]}, week)
        conn.commit()
        return t


def set_reserve(conn, lg, user, rid, pid, on):
    with LOCK:
        roster = get_roster(conn, lg["league_id"], rid)
        if not can_manage(conn, lg, user, roster):
            raise GameError("You can only change your own roster.")
        res = roster.setdefault("reserve", [])
        if on:
            if lg["huddle"]["mode"] == "replay":  # replays: anyone who wasn't projected to play this week
                if week_projections(conn, lg, current_week(conn, lg)).get(pid):
                    raise GameError("Only players who aren't expected to play this week can go on IR.")
            elif (_player_info(conn, [pid]).get(pid) or {}).get("injury_status") not in RESERVE_OK:
                raise GameError("Only players listed as Out, IR, PUP or suspended can go on IR.")
            if len(res) >= reserve_slots(lg):
                raise GameError("Your IR spots are full.")
            if pid not in roster["players"] or pid in res:
                raise GameError("That player isn't on your active roster.")
            res.append(pid)
            _clean_lineup(lg, roster)
        else:
            if pid not in res:
                raise GameError("That player isn't on IR.")
            if not _room(lg, roster, 1):
                raise GameError("Make room on your roster before activating him.")
            res.remove(pid)
        _save_roster(conn, roster)
        conn.commit()
        return roster


def years_in_league(conn, lg, pid):
    """Seasons of NFL experience the player had in this league's season (replays count back in time)."""
    from . import db
    r = conn.execute("SELECT years_exp FROM players WHERE player_id=?", (pid,)).fetchone()
    if not r or r[0] is None:
        return None
    ref = int((db.meta_get(conn, "nfl_state", {}) or {}).get("season") or lg["season"])
    return r[0] - (ref - int(lg["season"]))


def set_taxi(conn, lg, user, rid, pid, on):
    """Dynasty taxi squad: young players stashed off the active roster (they can't start until promoted)."""
    with LOCK:
        roster = get_roster(conn, lg["league_id"], rid)
        if not can_manage(conn, lg, user, roster):
            raise GameError("You can only change your own roster.")
        taxi = roster.setdefault("taxi", [])
        if on:
            if not taxi_slots(lg):
                raise GameError("This league doesn't have a taxi squad.")
            if len(taxi) >= taxi_slots(lg):
                raise GameError("Your taxi squad is full.")
            if pid not in active_players(roster):
                raise GameError("That player isn't on your bench.")
            limit = int(lg["settings"].get("taxi_years") or 1)
            yrs = years_in_league(conn, lg, pid)
            if yrs is None or yrs >= limit:
                raise GameError(f"Only players in their first {'season' if limit == 1 else f'{limit} seasons'} can go on the taxi squad.")
            week = current_week(conn, lg)
            if pid in _fit_starters(lg, roster.get("starters")) and player_locked(conn, lg, pid, week):
                raise GameError("His game has started, so he can't be moved this week.")
            taxi.append(pid)
            _clean_lineup(lg, roster)
        else:
            if pid not in taxi:
                raise GameError("That player isn't on your taxi squad.")
            if not _room(lg, roster, 1):
                raise GameError("Make room on your active roster before promoting him.")
            taxi.remove(pid)
        _save_roster(conn, roster)
        conn.commit()
        return roster


def claim(conn, lg, user, rid, add, drop=None, bid=0):
    with LOCK:
        roster = get_roster(conn, lg["league_id"], rid)
        if not can_manage(conn, lg, user, roster):
            raise GameError("You can only claim for your own team.")
        if add in owners(conn, lg["league_id"]):
            raise GameError("That player is already on a team.")
        if not on_waivers(conn, lg, add):
            raise GameError("That player is a free agent. Add him directly.")
        if drop and drop not in roster["players"]:
            raise GameError("You can only drop players on your roster.")
        bid = int(bid or 0)
        if lg["settings"]["waiver_type"] == 2:
            left = lg["settings"]["waiver_budget"] - roster["settings"].get("waiver_budget_used", 0)
            if bid < 0 or bid > left:
                raise GameError(f"Bids must be between $0 and your remaining ${left}.")
        t = _txn(conn, lg, "waiver", "pending", {"roster_ids": [roster["roster_id"]], "adds": {add: roster["roster_id"]},
                                                  "drops": {drop: roster["roster_id"]} if drop else None,
                                                  "settings": {"waiver_bid": bid}, "creator": user["user_id"]})
        conn.commit()
        return t


def cancel_transaction(conn, lg, user, txn_id):
    with LOCK:
        r = conn.execute("SELECT data FROM hl_transactions WHERE txn_id=? AND league_id=?", (txn_id, lg["league_id"])).fetchone()
        if not r:
            raise GameError("Transaction not found.")
        t = json.loads(r[0])
        if t["status"] not in ("pending", "proposed"):
            raise GameError("That transaction is already settled.")
        mine = roster_of(conn, lg, user)
        if not (is_commish(lg, user) or (mine and t["roster_ids"][0] == mine["roster_id"])):
            raise GameError("You can only cancel your own transactions.")
        t["status"] = "cancelled"
        _update_txn(conn, t)
        conn.commit()
        return t


def _waivers_due(lg):
    """Live leagues run waivers every Wednesday at 3am Eastern (08:00 UTC)."""
    now = dt.datetime.now(dt.timezone.utc)
    wed = now - dt.timedelta(days=(now.weekday() - 2) % 7)
    run_at = wed.replace(hour=8, minute=0, second=0, microsecond=0)
    if run_at > now:
        run_at -= dt.timedelta(days=7)
    return (lg["huddle"].get("last_waivers") or 0) < run_at.timestamp()


def _process_waivers(conn, lg):
    """Award claims. Rolling: best waiver priority wins and goes to the back. FAAB: highest bid wins."""
    faab = lg["settings"]["waiver_type"] == 2
    reverse = lg["settings"]["waiver_type"] == 1
    rosters = {r["roster_id"]: r for r in get_rosters(conn, lg["league_id"])}
    if reverse:  # reverse standings: the worst record picks first, every week
        for i, x in enumerate(reversed(standings(conn, lg))):
            rosters[x["roster_id"]]["settings"]["waiver_position"] = i + 1
    pending = sorted(transactions(conn, lg["league_id"], status="pending", typ="waiver"), key=lambda t: t["created"])
    week = current_week(conn, lg)
    taken = owners(conn, lg["league_id"])
    while pending:
        def prio(t):
            r = rosters[t["roster_ids"][0]]
            return r["settings"].get("waiver_position") or 99
        if faab:
            best = min(pending, key=lambda t: (-(t["settings"] or {}).get("waiver_bid", 0), prio(t), t["created"]))
        else:
            best = min(pending, key=lambda t: (prio(t), t["created"]))
        pending.remove(best)
        r = rosters[best["roster_ids"][0]]
        add = next(iter(best["adds"]))
        drop = next(iter(best["drops"])) if best.get("drops") else None
        bid = (best.get("settings") or {}).get("waiver_bid", 0)
        reason = None
        if add in taken:
            reason = "Another team got him first."
        elif drop and drop not in r["players"]:
            reason = "The player you chose to drop is no longer on your roster."
        elif not _room(lg, r, 1, 1 if drop else 0):
            reason = "Roster full."
        elif faab and bid > lg["settings"]["waiver_budget"] - r["settings"].get("waiver_budget_used", 0):
            reason = "Not enough budget left."
        if reason:
            best["status"] = "failed"
            best.setdefault("metadata", {})["notes"] = reason
            _update_txn(conn, best)
            continue
        if drop:
            _do_drop(conn, lg, r, drop)
            taken.pop(drop, None)
        r["players"].append(add)
        taken[add] = r["roster_id"]
        r["settings"]["total_moves"] = r["settings"].get("total_moves", 0) + 1
        if faab:
            r["settings"]["waiver_budget_used"] = r["settings"].get("waiver_budget_used", 0) + bid
        elif not reverse:  # rolling: the winner moves to the back of the line
            p = r["settings"]["waiver_position"]
            for x in rosters.values():
                if (x["settings"].get("waiver_position") or 0) > p:
                    x["settings"]["waiver_position"] -= 1
            r["settings"]["waiver_position"] = len(rosters)
        best["status"] = "complete"
        best["leg"] = week
        _update_txn(conn, best)
    for r in rosters.values():
        _save_roster(conn, r)
    conn.execute("DELETE FROM hl_waivers WHERE league_id=?", (lg["league_id"],))
    lg["huddle"]["last_waivers"] = time.time()
    _save_league(conn, lg)
    conn.commit()


def process_waivers(conn, lg, user):
    if not is_commish(lg, user):
        raise GameError("Only the commissioner can run waivers early.")
    with LOCK:
        lg = get_league(conn, lg["league_id"])
        _process_waivers(conn, lg)
        return get_league(conn, lg["league_id"])


# ---------------------------------------------------------------------- trades
def ros_values(conn, lg):
    """pid -> projected points for the rest of this league's season (league scoring)."""
    from . import queries
    cur = current_week(conn, lg)
    out = {}
    for w in range(cur, last_week(lg) + 1):
        for pid, p in queries.proj_rows(conn, int(lg["season"]), w, f"league:{lg['league_id']}").items():
            out[pid] = out.get(pid, 0) + p["pts"]
    return out


def _adjusted(vals, p=1.3):
    return sum(max(0.0, v) ** p for v in vals) ** (1 / p) if vals else 0.0


def propose_trade(conn, lg, user, rid, to_rid, give, get):
    with LOCK:
        if lg["status"] != "in_season":
            raise GameError("Trades are open during the season, after the draft.")
        week = current_week(conn, lg)
        if week > lg["settings"]["trade_deadline"]:
            raise GameError(f"The trade deadline (week {lg['settings']['trade_deadline']}) has passed.")
        mine, theirs = get_roster(conn, lg["league_id"], rid), get_roster(conn, lg["league_id"], to_rid)
        if not can_manage(conn, lg, user, mine) or not theirs or mine["roster_id"] == theirs["roster_id"]:
            raise GameError("Pick one of your teams and a different team to trade with.")
        if theirs.get("unclaimed"):
            raise GameError("That team hasn't been claimed yet. Trades with it open once its owner joins.")
        give, get = [str(p) for p in give], [str(p) for p in get]
        if not give and not get:
            raise GameError("Add at least one player to the trade.")
        if any(p not in mine["players"] for p in give) or any(p not in theirs["players"] for p in get):
            raise GameError("Every player must be on the right team.")
        t = _txn(conn, lg, "trade", "proposed", {
            "roster_ids": [mine["roster_id"], theirs["roster_id"]],
            "adds": {**{p: theirs["roster_id"] for p in give}, **{p: mine["roster_id"] for p in get}},
            "drops": {**{p: mine["roster_id"] for p in give}, **{p: theirs["roster_id"] for p in get}},
            "draft_picks": [], "creator": user["user_id"]}, week)
        conn.commit()
        if theirs.get("cpu"):  # computer teams answer right away
            vals = ros_values(conn, lg)
            gain = _adjusted([vals.get(p, 0) for p in give])
            loss = _adjusted([vals.get(p, 0) for p in get])
            return respond_trade(conn, lg, None, t["transaction_id"], "accept" if gain >= loss * 1.05 else "reject", cpu=True)
        return t


def respond_trade(conn, lg, user, txn_id, action, cpu=False):
    with LOCK:
        r = conn.execute("SELECT data FROM hl_transactions WHERE txn_id=? AND league_id=?", (txn_id, lg["league_id"])).fetchone()
        if not r:
            raise GameError("Trade not found.")
        t = json.loads(r[0])
        if t["type"] != "trade" or t["status"] != "proposed":
            raise GameError("That trade is no longer open.")
        a, b = (get_roster(conn, lg["league_id"], x) for x in t["roster_ids"])
        if not cpu and not owns(b, user):
            raise GameError("Only the team receiving the offer can answer it.")
        if action == "reject":
            t["status"] = "rejected"
            t.setdefault("metadata", {})["notes"] = "Rejected by the computer" if cpu else "Rejected"
            _update_txn(conn, t)
            conn.commit()
            return t
        week = current_week(conn, lg)
        give = [p for p, to in t["adds"].items() if to == b["roster_id"]]
        get = [p for p, to in t["adds"].items() if to == a["roster_id"]]
        problem = None
        if any(p not in a["players"] for p in give) or any(p not in b["players"] for p in get):
            problem = "A player in this trade has changed teams since it was offered."
        elif week > lg["settings"]["trade_deadline"]:
            problem = "The trade deadline has passed."
        elif not _room(lg, a, len(get), len(give)) or not _room(lg, b, len(give), len(get)):
            problem = "One of the teams would have too many players. Drop someone first."
        if problem:
            t["status"] = "failed"
            t.setdefault("metadata", {})["notes"] = problem
            _update_txn(conn, t)
            conn.commit()
            raise GameError(problem)
        for p in give:
            a["players"].remove(p)
            b["players"].append(p)
        for p in get:
            b["players"].remove(p)
            a["players"].append(p)
        for x in (a, b):
            x["reserve"] = [p for p in (x.get("reserve") or []) if p in x["players"]]
            x["taxi"] = [p for p in (x.get("taxi") or []) if p in x["players"]]
            _clean_lineup(lg, x)
            _save_roster(conn, x)
        t["status"] = "complete"
        t["leg"] = week
        if cpu:
            t.setdefault("metadata", {})["notes"] = "Accepted by the computer"
        _update_txn(conn, t)
        conn.commit()
        return t


# ---------------------------------------------------------------------- draft
def get_draft(conn, lg):
    r = conn.execute("SELECT data FROM hl_drafts WHERE draft_id=?", (lg.get("draft_id"),)).fetchone()
    return json.loads(r[0]) if r else None


def _save_draft(conn, d):
    conn.execute("INSERT OR REPLACE INTO hl_drafts VALUES(?,?,?)", (d["draft_id"], d["league_id"], json.dumps(d)))


def draft_picks(conn, draft_id):
    return [json.loads(r[0]) for r in conn.execute("SELECT data FROM hl_picks WHERE draft_id=? ORDER BY pick_no", (draft_id,))]


def pick_label(rnd, n):
    return f"{rnd}.{n:02d}"


def build_order(lg, d):
    """Every pick of a draft in order. Uses traded picks (a pick keeps its original slot but belongs to
    the new owner) and bonus picks, which come at the end of their round (e.g. the 2.11 in a 10-team
    league, won in the in-season tournament)."""
    teams = d["settings"]["teams"]
    season = str(d.get("season") or lg["season"])
    traded = {(int(t["round"]), int(t["roster_id"])): int(t["owner_id"])
              for t in lg["huddle"].get("traded_picks") or [] if str(t["season"]) == season}
    bonus = [b for b in lg["huddle"].get("bonus_picks") or [] if str(b["season"]) == season]
    order = []
    for rnd in range(1, d["settings"]["rounds"] + 1):
        slots = list(range(1, teams + 1))
        if d["type"] == "snake" and rnd % 2 == 0:
            slots.reverse()
        for i, slot in enumerate(slots, start=1):
            orig = int(d["slot_to_roster_id"][str(slot)])
            order.append({"round": rnd, "slot": slot, "roster_id": traded.get((rnd, orig), orig),
                          "original_roster_id": orig, "label": pick_label(rnd, i)})
        for k, b in enumerate(x for x in bonus if int(x["round"]) == rnd):
            order.append({"round": rnd, "slot": teams + 1 + k, "roster_id": int(b["roster_id"]),
                          "original_roster_id": int(b["roster_id"]), "label": pick_label(rnd, teams + 1 + k),
                          "bonus": b.get("reason") or "Bonus pick"})
    return order


def pick_order(d):
    if d.get("order"):
        return d["order"]
    teams = d["settings"]["teams"]  # drafts made before pick orders were stored
    out = []
    for n in range(teams * d["settings"]["rounds"]):
        rnd, idx = n // teams + 1, n % teams
        slot = idx + 1 if (rnd % 2 == 1 or d["type"] != "snake") else teams - idx
        rid = d["slot_to_roster_id"][str(slot)]
        out.append({"round": rnd, "slot": slot, "roster_id": rid, "original_roster_id": rid, "label": pick_label(rnd, idx + 1)})
    return out


def _slot_for(d, pick_no):
    x = pick_order(d)[pick_no - 1]
    return x["round"], x["slot"], x["roster_id"]


def rookie_ids(conn, season):
    """Players whose first NFL season is `season` (Sleeper counts years of experience from its current season)."""
    from . import db
    st = db.meta_get(conn, "nfl_state", {}) or {}
    ref = int(st.get("season") or season)
    return {r[0] for r in conn.execute("SELECT player_id FROM players WHERE years_exp = ? AND pos IN ('QB','RB','WR','TE','K')",
                                       (ref - int(season),))}


def draft_rankings(conn, lg, d=None):
    """Players ranked for this league's draft by value over replacement, using projections in league scoring.
    Rookie drafts only include that season's rookies. Before projections exist, trade values rank players."""
    from . import queries
    season = int(lg["season"])
    d = d or get_draft(conn, lg) or {}
    rookies = rookie_ids(conn, season) if d.get("pool") == "rookies" else None
    ranked = _rank_by_projection(conn, lg, season, rookies)
    if len(ranked) < 2 * lg["total_rosters"] and lg["huddle"]["mode"] == "live":  # (replays never use today's values)
        ranked = _rank_by_value(conn, lg, rookies) or ranked
    for i, x in enumerate(ranked):
        x["rank"] = i + 1
    return ranked


def _rank_by_value(conn, lg, rookies=None):
    from . import queries
    sf = "SUPER_FLEX" in lg["roster_positions"] or lg["roster_positions"].count("QB") > 1
    dyn = lg["settings"].get("type") == 2 or rookies is not None
    vals = queries.values_map(conn, queries.value_fmt("dynasty" if dyn else "redraft", 2 if sf else 1))
    info = _player_info(conn, [p for p in vals if not str(p).startswith("fc:")])
    out = []
    for pid, v in vals.items():
        p = info.get(pid) or {}
        if p.get("pos") not in FANTASY_POS or (rookies is not None and pid not in rookies) or not v.get("value"):
            continue
        out.append({"id": pid, "name": p.get("full_name") or pid, "pos": p["pos"], "team": p.get("team"),
                    "proj": None, "value": v["value"], "vor": round(v["value"] / 40, 1), "inj": p.get("injury_status")})
    out.sort(key=lambda x: -x["value"])
    return out


def _rank_by_projection(conn, lg, season, rookies=None):
    from . import queries
    weeks = reg_weeks(lg) + playoff_weeks(lg)
    if lg["huddle"]["mode"] == "replay":
        # Only what was known before the season: the first week's projection, repeated for each week.
        base = week_projections(conn, lg, lg["settings"]["start_week"])
        totals = {p: v * len(weeks) for p, v in base.items()}
    else:
        totals = {}
        for w in range(current_week(conn, lg), last_week(lg) + 1):
            for p, v in week_projections(conn, lg, w).items():
                totals[p] = totals.get(p, 0) + v
    info = _player_info(conn, list(totals))
    replay = lg["huddle"]["mode"] == "replay"
    teams_then = ({pid: v["team"] for pid, v in queries.proj_rows(conn, season, lg["settings"]["start_week"], f"league:{lg['league_id']}").items()}
                  if replay else {})
    slots = starter_slots(lg)
    share = {"FLEX": {"RB": 0.45, "WR": 0.45, "TE": 0.1}, "WRRB_FLEX": {"RB": 0.5, "WR": 0.5},
             "REC_FLEX": {"WR": 0.75, "TE": 0.25}, "SUPER_FLEX": {"QB": 0.85, "RB": 0.05, "WR": 0.07, "TE": 0.03}}
    need = {p: slots.count(p) for p in FANTASY_POS}
    for s, sp in share.items():
        for p, f in sp.items():
            need[p] += slots.count(s) * f
    teams = lg["total_rosters"]
    by_pos = {}
    for pid, v in totals.items():
        pos = (info.get(pid) or {}).get("pos")
        if pos in FANTASY_POS:
            by_pos.setdefault(pos, []).append(v)
    repl = {}
    for pos, vals in by_pos.items():
        vals.sort(reverse=True)
        repl[pos] = vals[min(len(vals) - 1, max(0, round(teams * need.get(pos, 0))))] if vals and need.get(pos) else (vals[0] if vals else 0)
    out = []
    for pid, v in totals.items():
        p = info.get(pid) or {}
        if p.get("pos") not in FANTASY_POS or v <= 0 or (rookies is not None and pid not in rookies):
            continue
        vor = v - repl.get(p["pos"], 0)
        if p["pos"] in ("K", "DEF"):  # kickers and defenses are interchangeable week to week: draft them last
            vor = vor * 0.25 - 40
        out.append({"id": pid, "name": p.get("full_name") or pid, "pos": p["pos"],
                    "team": teams_then.get(pid) or p.get("team"), "proj": round(v, 1), "vor": round(vor, 1),
                    "inj": None if replay else p.get("injury_status")})
    out.sort(key=lambda x: -x["vor"])
    return out


def _auto_choice(lg, roster_players, avail, info, rnd, rounds, rookie=False):
    """Best value the team still needs: starters first, depth next, kicker and defense in the final rounds."""
    if rookie:  # rookie drafts: best player available, nudged toward positions the roster is thin at
        have = {}
        for p in roster_players:
            pos = (info.get(p) or {}).get("pos")
            have[pos] = have.get(pos, 0) + 1
        pool = [x for x in avail if x["pos"] not in ("K", "DEF")][:40] or avail[:40]  # nobody spends a rookie pick on a kicker
        scored = [(x["vor"] * (1.1 if have.get(x["pos"], 0) < 3 else 1.0) * random.uniform(0.97, 1.03), x) for x in pool]
        return max(scored, key=lambda t: t[0])[1] if scored else None
    slots = starter_slots(lg)
    counts = {}
    for p in roster_players:
        pos = (info.get(p) or {}).get("pos")
        counts[pos] = counts.get(pos, 0) + 1
    picks_left = rounds - rnd + 1  # including this one
    missing_kdef = [pos for pos in ("DEF", "K") if pos in slots and not counts.get(pos)]
    if missing_kdef and picks_left <= len(missing_kdef):
        pick = next((x for x in avail if x["pos"] == missing_kdef[0]), None)
        if pick:
            return pick
    sf = "SUPER_FLEX" in slots or slots.count("QB") > 1
    cap = {"QB": 4 if sf else 2, "TE": 2, "K": 1, "DEF": 1, "RB": 8, "WR": 8}
    best, best_score = None, None
    for x in avail[:80]:
        pos = x["pos"]
        have = counts.get(pos, 0)
        if have >= cap.get(pos, 8) or (pos in ("K", "DEF") and (pos not in slots or picks_left > 2)):
            continue
        need = slots.count(pos) + (1 if pos in ("RB", "WR") and "FLEX" in slots else 0) + (1 if pos == "QB" and sf else 0)
        mult = 1.0 if have < need else (0.7 if pos in ("RB", "WR") else 0.35)
        score = (x["vor"] + 50) * mult * random.uniform(0.95, 1.05)
        if best_score is None or score > best_score:
            best, best_score = x, score
    return best or (avail[0] if avail else None)


def _record_pick(conn, lg, d, pid, picked_by, auto=False):
    picks = draft_picks(conn, d["draft_id"])
    pick_no = len(picks) + 1
    spot = pick_order(d)[pick_no - 1]
    rnd, slot, rid = spot["round"], spot["slot"], spot["roster_id"]
    info = _player_info(conn, [pid]).get(pid) or {}
    data = {"draft_id": d["draft_id"], "pick_no": pick_no, "round": rnd, "draft_slot": slot, "roster_id": rid,
            "label": spot["label"], "original_roster_id": spot.get("original_roster_id", rid), "bonus": spot.get("bonus"),
            "player_id": pid, "picked_by": picked_by or "", "is_keeper": None, "auto": auto,
            "metadata": {"first_name": (info.get("full_name") or "").split(" ")[0],
                         "last_name": " ".join((info.get("full_name") or "").split(" ")[1:]),
                         "position": info.get("pos"), "team": info.get("team")}}
    conn.execute("INSERT INTO hl_picks VALUES(?,?,?)", (d["draft_id"], pick_no, json.dumps(data)))
    r = get_roster(conn, lg["league_id"], rid)
    r["players"].append(pid)
    _save_roster(conn, r)
    d["last_picked"] = int(time.time() * 1000)
    if pick_no >= len(pick_order(d)):
        _complete_draft(conn, lg, d)
    _save_draft(conn, d)
    return data


def _complete_draft(conn, lg, d):
    d["status"] = "complete"
    lg = get_league(conn, lg["league_id"])
    lg["status"] = "in_season"
    week = current_week(conn, lg)
    slot_of = {int(v): int(k) for k, v in d["slot_to_roster_id"].items()}
    n = len(slot_of)
    vals = None
    for r in get_rosters(conn, lg["league_id"]):
        r["settings"]["waiver_position"] = n - slot_of[r["roster_id"]] + 1  # reverse draft order
        if auto_managed(r) and not _room(lg, r, 0):  # computer teams cut down to the roster limit
            vals = vals if vals is not None else {x["id"]: x["vor"] for x in _rank_by_value(conn, lg) or []}
            while not _room(lg, r, 0):
                cut = min(active_players(r), key=lambda p: vals.get(p, -999))
                _do_drop(conn, lg, r, cut)
        r["starters"] = best_lineup(conn, lg, r, week)
        _save_roster(conn, r)
    lg["huddle"]["cpu_lineup_week"] = week
    lg["huddle"]["last_waivers"] = time.time()
    _save_league(conn, lg)


def _run_auto(conn, lg, d):
    """Let computer teams (and anyone with autopick on) pick until a person is on the clock."""
    ranked = None
    while d["status"] == "drafting":
        picks = draft_picks(conn, d["draft_id"])
        rnd, slot, rid = _slot_for(d, len(picks) + 1)
        r = get_roster(conn, lg["league_id"], rid)
        if not (r.get("cpu") or r.get("autopick")):
            return
        ranked = ranked or draft_rankings(conn, lg, d)
        taken = {p["player_id"] for p in picks} | set(owners(conn, lg["league_id"]))
        avail = [x for x in ranked if x["id"] not in taken]
        info = _player_info(conn, r["players"])
        choice = _auto_choice(lg, r["players"], avail, info, rnd, d["settings"]["rounds"], d.get("pool") == "rookies")
        if not choice:
            return
        _record_pick(conn, lg, d, choice["id"], None, auto=True)


def start_draft(conn, lg, user, randomize=True):
    if not is_commish(lg, user):
        raise GameError("Only the commissioner can start the draft.")
    with LOCK:
        lg = get_league(conn, lg["league_id"])
        if lg["status"] != "pre_draft":
            raise GameError("The draft has already started.")
        rosters = get_rosters(conn, lg["league_id"])
        for r in rosters:  # open seats become computer teams
            if not r.get("owner_id"):
                r["cpu"] = True
                r["metadata"]["team_name"] = r["metadata"].get("team_name") or f"CPU Team {r['roster_id']}"
                _save_roster(conn, r)
        d = get_draft(conn, lg)
        if d.get("order_set") and d.get("slot_to_roster_id"):  # next-season drafts: order already decided
            order = [int(d["slot_to_roster_id"][str(i + 1)]) for i in range(len(rosters))]
        else:
            order = [r["roster_id"] for r in rosters]
            if randomize:
                random.shuffle(order)
        d["slot_to_roster_id"] = {str(i + 1): rid for i, rid in enumerate(order)}
        d["order"] = build_order(lg, d)
        if d.get("pool") == "rookies" and not draft_rankings(conn, lg, d):
            raise GameError(f"The {lg['season']} rookies aren't in the player list yet. They're added after the NFL draft in late April.")
        d["draft_order"] = {(r.get("owner_id") or f"cpu{r['roster_id']}"): order.index(r["roster_id"]) + 1 for r in rosters}
        d["status"] = "drafting"
        d["start_time"] = int(time.time() * 1000)
        lg["status"] = "drafting"
        _save_league(conn, lg)
        _save_draft(conn, d)
        _run_auto(conn, lg, d)
        _save_draft(conn, d)
        conn.commit()
        return d


def on_the_clock(conn, lg, d):
    if d["status"] != "drafting":
        return None
    n = len(draft_picks(conn, d["draft_id"])) + 1
    x = pick_order(d)[n - 1]
    return {"pick_no": n, "round": x["round"], "slot": x["slot"], "roster_id": x["roster_id"], "label": x["label"],
            "bonus": x.get("bonus"), "original_roster_id": x.get("original_roster_id")}


def make_pick(conn, lg, user, pid=None, auto=False):
    with LOCK:
        lg = get_league(conn, lg["league_id"])
        d = get_draft(conn, lg)
        if not d or d["status"] != "drafting":
            raise GameError("The draft isn't running.")
        clock = on_the_clock(conn, lg, d)
        r = get_roster(conn, lg["league_id"], clock["roster_id"])
        if not (owns(r, user) or is_commish(lg, user)):  # the commissioner can pick for anyone
            raise GameError("It isn't your pick.")
        taken = {p["player_id"] for p in draft_picks(conn, d["draft_id"])} | set(owners(conn, lg["league_id"]))
        if auto or not pid:
            avail = [x for x in draft_rankings(conn, lg, d) if x["id"] not in taken]
            choice = _auto_choice(lg, r["players"], avail, _player_info(conn, r["players"]), clock["round"], d["settings"]["rounds"],
                                  d.get("pool") == "rookies")
            pid = choice["id"] if choice else None
        if not pid or pid in taken:
            raise GameError("That player has already been drafted.")
        if (_player_info(conn, [pid]).get(pid) or {}).get("pos") not in FANTASY_POS:
            raise GameError("Pick a QB, RB, WR, TE, K or DEF.")
        if d.get("pool") == "rookies" and pid not in rookie_ids(conn, int(lg["season"])):
            raise GameError("This is a rookie draft: only first-year players can be picked.")
        _record_pick(conn, lg, d, pid, user["user_id"], auto=auto)
        _run_auto(conn, lg, d)
        _save_draft(conn, d)
        conn.commit()
        return d


def set_autopick(conn, lg, user, rid, on):
    with LOCK:
        r = get_roster(conn, lg["league_id"], rid)
        if not can_manage(conn, lg, user, r):
            raise GameError("You can only change your own team.")
        r["autopick"] = bool(on)
        _save_roster(conn, r)
        d = get_draft(conn, lg)
        if on and d and d["status"] == "drafting":
            _run_auto(conn, get_league(conn, lg["league_id"]), d)
            _save_draft(conn, d)
        conn.commit()
        return r


# ---------------------------------------------------------------------- creating and joining
def create_league(conn, user, p):
    if not user:
        raise GameError("Sign in to create a league.")
    from . import queries
    wi = queries.week_info(conn)
    mode = "replay" if p.get("mode") == "replay" else "live"
    season = int(p.get("season") or wi["season"])
    if mode == "live":
        season = wi["season"]
    elif not conn.execute("SELECT 1 FROM stats WHERE season=? LIMIT 1", (season,)).fetchone():
        raise GameError(f"There are no stats for {season} to replay.")
    teams = int(p.get("teams") or 10)
    if teams < 2 or teams > 32:
        raise GameError("Leagues can have 2 to 32 teams.")
    positions = p.get("roster_positions") or ROSTER_PRESETS.get(p.get("roster_preset") or "standard")
    positions = [x for x in positions if x in SLOT_ELIGIBLE or x in ("BN", "IR")]
    if not [x for x in positions if x in SLOT_ELIGIBLE]:
        raise GameError("Add at least one starting spot.")
    scoring = dict(SCORING_PRESETS.get(p.get("scoring_preset") or "ppr", SCORING_PRESETS["ppr"]))
    for k, v in (p.get("scoring_overrides") or {}).items():
        try:
            scoring[k] = float(v)
        except (TypeError, ValueError):
            pass
    playoff_teams = int(p.get("playoff_teams") or (6 if teams >= 8 else 4 if teams >= 4 else 2))
    if playoff_teams < 2 or playoff_teams > teams:
        raise GameError("Playoffs need at least 2 teams, and no more than the league size.")
    if mode == "live":
        start = max(int(p.get("start_week") or 1), wi["upcoming"] or wi["week"] or 1)
        kicks = kickoffs(conn, season, start)
        if kicks and min(kicks.values()) <= time.time():  # this week's games have begun: start with next week
            start += 1
        if start > 17:
            raise GameError("The regular season is almost over. Try a replay of a past season instead.")
    else:
        start = int(p.get("start_week") or 1)
    rounds = playoff_rounds(playoff_teams)
    pws = int(p.get("playoff_week_start") or max(start + 1, 15))
    pws = min(pws, 18 - rounds + 1)
    if pws <= start:
        raise GameError(f"There isn't room for a regular season and {rounds} playoff week(s) after week {start}. "
                        f"Use fewer playoff teams, or play a replay season instead.")
    lid = _id("hl")
    did = _id("hd")
    lg = {
        "league_id": lid, "name": (p.get("name") or "Huddle League").strip()[:60], "season": str(season), "sport": "nfl",
        "season_type": "regular", "status": "pre_draft", "total_rosters": teams, "roster_positions": positions,
        "scoring_settings": scoring, "draft_id": did, "avatar": None, "previous_league_id": None,
        "settings": {"num_teams": teams, "playoff_teams": playoff_teams, "playoff_week_start": pws, "start_week": start,
                     "trade_deadline": int(p.get("trade_deadline") or max(start, pws - 2)),
                     "waiver_type": {"faab": 2, "reverse": 1}.get(p.get("waiver_type"), 0),
                     "waiver_budget": int(p.get("waiver_budget") or 100), "type": 2 if p.get("type") == "dynasty" else 0,
                     "draft_rounds": sum(1 for x in positions if x != "IR"), "reserve_slots": positions.count("IR"),
                     "playoff_seed_type": 0 if p.get("playoff_seeding") == "fixed" else 1,
                     "league_average_match": 1 if p.get("median") else 0,
                     "taxi_slots": max(0, min(10, int(p.get("taxi_slots") or 0))) if p.get("type") == "dynasty" else 0,
                     "taxi_years": 1, "rookie_rounds": max(1, min(10, int(p.get("rookie_rounds") or 4)))},
        "huddle": {"mode": mode, "week": start, "invite_code": secrets.token_hex(3).upper(), "commissioner_id": user["user_id"],
                   "finalized_week": start - 1, "bracket": None, "champion": None},
    }
    with LOCK:
        _save_league(conn, lg)
        for rid in range(1, teams + 1):
            mine = rid == 1
            _save_roster(conn, {
                "league_id": lid, "roster_id": rid, "owner_id": user["user_id"] if mine else None, "co_owners": [],
                "players": [], "starters": ["0"] * len(starter_slots(lg)), "reserve": [], "taxi": [], "cpu": False,
                "metadata": {"team_name": (p.get("team_name") or f"{user['display_name']}'s Team")[:40] if mine else ""},
                "settings": {"wins": 0, "losses": 0, "ties": 0, "fpts": 0, "fpts_decimal": 0, "fpts_against": 0,
                             "fpts_against_decimal": 0, "waiver_position": rid, "waiver_budget_used": 0, "total_moves": 0}})
        _save_draft(conn, {"draft_id": did, "league_id": lid, "season": str(season), "type": "snake", "status": "pre_draft",
                           "settings": {"rounds": lg["settings"]["draft_rounds"], "teams": teams}, "slot_to_roster_id": {},
                           "draft_order": {}, "start_time": None})
        _make_schedule(conn, lg)
        conn.commit()
    return lg


def league_by_code(conn, code):
    code = (code or "").strip().upper()
    for r in conn.execute("SELECT data FROM hl_leagues"):
        lg = json.loads(r[0])
        if code and lg["huddle"]["invite_code"] == code:
            return lg
    raise GameError("No league has that invite code.")


def seat_kind(r):
    return "taken" if r.get("owner_id") else "unclaimed" if r.get("unclaimed") else "cpu" if r.get("cpu") else "open"


def invite_info(conn, user, code):
    """What someone with an invite code sees before joining: the league and the teams they can take."""
    lg = league_by_code(conn, code)
    rosters = get_rosters(conn, lg["league_id"])
    return {"league": {"name": lg["name"], "season": lg["season"], "mode": lg["huddle"]["mode"], "status": lg["status"],
                       "teams": lg["total_rosters"], "imported": bool(lg["huddle"].get("imported_from"))},
            "already_in": any(owns(x, user) for x in rosters),
            "seats": [{"roster_id": x["roster_id"], "team_name": team_name(x), "kind": seat_kind(x),
                       "sleeper_owner": (x.get("metadata") or {}).get("sleeper_owner"), "players": len(x["players"])}
                      for x in rosters]}


def join_league(conn, user, code, name=None, roster_id=None):
    if not user:
        raise GameError("Sign in to join a league.")
    lg = league_by_code(conn, code)
    with LOCK:
        rosters = get_rosters(conn, lg["league_id"])
        if any(owns(x, user) for x in rosters):
            return lg
        if roster_id:
            seat = next((x for x in rosters if x["roster_id"] == int(roster_id)), None)
            if not seat or seat.get("owner_id"):
                raise GameError("Someone already has that team. Pick another one.")
        else:
            if any(x.get("unclaimed") for x in rosters):
                raise GameError("Pick which team is yours.")
            seat = next((x for x in rosters if seat_kind(x) == "open"), None) or next((x for x in rosters if x.get("cpu")), None)
            if not seat:
                raise GameError("That league is full.")
        claimed = seat.get("unclaimed")
        seat["owner_id"] = user["user_id"]
        seat["cpu"] = False
        seat.pop("unclaimed", None)
        seat["autopick"] = False
        if name or not claimed:  # imported teams keep their name unless you give a new one
            seat["metadata"]["team_name"] = (name or f"{user['display_name']}'s Team")[:40]
        _save_roster(conn, seat)
        conn.commit()
    return lg


def final_ranking(conn, lg):
    """Roster ids from first place to last: playoff results first, then regular-season standings."""
    st = [x["roster_id"] for x in standings(conn, lg)]
    br = lg["huddle"].get("bracket")
    if not br:
        return st
    seeds = br["seeds"]
    went_out = {}
    for i, rnd in enumerate(br["rounds"]):
        for g in rnd["games"]:
            if g.get("winner"):
                went_out[g["teams"][1] if g["winner"] == g["teams"][0] else g["teams"][0]] = i
    champ = lg["huddle"].get("champion")
    playoff = sorted(seeds, key=lambda r: (-(999 if r == champ else went_out.get(r, -1)), seeds.index(r)))
    return playoff + [r for r in st if r not in seeds]


def renew_league(conn, lg, user, p=None):
    """Start the league's next season: same teams, owners and settings. Dynasty rosters carry over and
    the draft is a rookie draft in reverse order of finish; redraft leagues draft from scratch.
    Picks traded for that season and bonus picks (like the tournament's 2.11) go into its draft."""
    p = p or {}
    if not is_commish(lg, user):
        raise GameError("Only the commissioner can start the next season.")
    if lg["status"] != "complete":
        raise GameError("You can start next season once this one is over.")
    nxt = lg["huddle"].get("next_league_id")
    if nxt and get_league(conn, nxt):
        return get_league(conn, nxt)
    from . import queries
    wi = queries.week_info(conn)
    season = int(lg["season"]) + 1
    mode = lg["huddle"]["mode"]
    if mode == "replay" and not conn.execute("SELECT 1 FROM stats WHERE season=? LIMIT 1", (season,)).fetchone():
        if season < int(wi["season"]):
            raise GameError(f"There are no {season} stats to replay.")
        mode = "live"  # the next season is the real one
    dynasty = lg["settings"].get("type") == 2
    old_start = lg["settings"]["start_week"]
    s = dict(lg["settings"], start_week=1)
    if old_start != 1:  # a league that started mid-season gets a full season next time
        s["playoff_week_start"] = min(15, 18 - playoff_rounds(s["playoff_teams"]) + 1)
        s["trade_deadline"] = max(1, s["playoff_week_start"] - 4)
    keep = lambda xs: [x for x in xs or [] if int(x["season"]) >= season]
    t = lg["huddle"].get("tournament")
    new = dict(lg, league_id=_id("hl"), draft_id=_id("hd"), season=str(season), status="pre_draft",
               previous_league_id=lg["league_id"], settings=s)
    new["huddle"] = {"mode": mode, "week": 1, "invite_code": secrets.token_hex(3).upper(),
                     "commissioner_id": lg["huddle"]["commissioner_id"], "finalized_week": 0, "bracket": None, "champion": None,
                     "traded_picks": keep(lg["huddle"].get("traded_picks")), "bonus_picks": keep(lg["huddle"].get("bonus_picks")),
                     "history": (lg["huddle"].get("history") or []) + [{
                         "season": lg["season"], "champion": team_name(get_roster(conn, lg["league_id"], lg["huddle"]["champion"]))
                         if lg["huddle"].get("champion") else None,
                         "tournament": (t or {}).get("champion_name")}]}
    if t:  # same tournament next year
        from . import tournament
        new["huddle"]["tournament"] = tournament.fresh_copy(t)
    ranking = final_ranking(conn, lg)
    if dynasty:
        draft = {"type": p.get("draft_type") or s.get("rookie_draft_type") or "linear", "pool": "rookies",
                 "rounds": int(s.get("rookie_rounds") or 4)}
        order = list(reversed(ranking))  # worst finish picks first
    else:
        draft = {"type": "snake", "pool": "all", "rounds": s["draft_rounds"]}
        order = list(reversed(ranking)) if p.get("order") == "reverse" else None
    with LOCK:
        _save_league(conn, new)
        for r in get_rosters(conn, lg["league_id"]):
            x = {"league_id": new["league_id"], "roster_id": r["roster_id"], "owner_id": r.get("owner_id"),
                 "co_owners": r.get("co_owners") or [], "cpu": r.get("cpu", False), "metadata": dict(r.get("metadata") or {}),
                 "players": list(r["players"]) if dynasty else [], "reserve": list(r.get("reserve") or []) if dynasty else [],
                 "taxi": list(r.get("taxi") or []) if dynasty else [], "starters": ["0"] * len(starter_slots(new)),
                 "settings": {"wins": 0, "losses": 0, "ties": 0, "fpts": 0, "fpts_decimal": 0, "fpts_against": 0,
                              "fpts_against_decimal": 0, "waiver_position": r["roster_id"], "waiver_budget_used": 0, "total_moves": 0}}
            if r.get("unclaimed"):
                x["unclaimed"] = True
            _save_roster(conn, x)
        _save_draft(conn, {"draft_id": new["draft_id"], "league_id": new["league_id"], "season": str(season), "type": draft["type"],
                           "pool": draft["pool"], "status": "pre_draft",
                           "settings": {"rounds": draft["rounds"], "teams": new["total_rosters"]},
                           "slot_to_roster_id": {str(i + 1): rid for i, rid in enumerate(order)} if order else {},
                           "order_set": bool(order), "draft_order": {}, "start_time": None})
        _make_schedule(conn, new)
        lg = get_league(conn, lg["league_id"])
        lg["huddle"]["next_league_id"] = new["league_id"]
        _save_league(conn, lg)
        conn.commit()
    return new


def my_leagues(conn, user):
    if not user:
        return []
    out = []
    for r in conn.execute("SELECT data FROM hl_leagues ORDER BY created DESC"):
        lg = json.loads(r[0])
        mine = next((x for x in get_rosters(conn, lg["league_id"]) if x.get("owner_id") == user["user_id"]), None)
        if mine or is_commish(lg, user):
            out.append({"league": lg, "roster": mine})
    return out


def update_settings(conn, lg, user, p):
    if not is_commish(lg, user):
        raise GameError("Only the commissioner can change settings.")
    with LOCK:
        lg = get_league(conn, lg["league_id"])
        if "name" in p:
            lg["name"] = (p["name"] or lg["name"]).strip()[:60]
        if "trade_deadline" in p:
            lg["settings"]["trade_deadline"] = int(p["trade_deadline"])
        if "scoring_settings" in p and isinstance(p["scoring_settings"], dict):
            for k, v in p["scoring_settings"].items():
                try:
                    lg["scoring_settings"][k] = float(v)
                except (TypeError, ValueError):
                    pass
            from . import db
            db.bump_version(conn)  # cached scores use the old settings
        if p.get("new_invite_code"):
            lg["huddle"]["invite_code"] = secrets.token_hex(3).upper()
        for t in p.get("teams") or []:  # rename teams, make a seat open or computer-run
            r = get_roster(conn, lg["league_id"], t.get("roster_id"))
            if not r:
                continue
            if "team_name" in t:
                r["metadata"]["team_name"] = (t["team_name"] or "")[:40]
            if t.get("make_cpu") and r.get("owner_id") != user["user_id"]:
                r["owner_id"], r["cpu"] = None, lg["status"] != "pre_draft"
            _save_roster(conn, r)
        _save_league(conn, lg)
        conn.commit()
        return lg


def delete_league(conn, lg, user):
    if not is_commish(lg, user):
        raise GameError("Only the commissioner can delete the league.")
    with LOCK:
        lid = lg["league_id"]
        for t in ("hl_rosters", "hl_lineups", "hl_schedule", "hl_transactions", "hl_waivers"):
            conn.execute(f"DELETE FROM {t} WHERE league_id=?", (lid,))
        conn.execute("DELETE FROM hl_picks WHERE draft_id=?", (lg.get("draft_id"),))
        conn.execute("DELETE FROM hl_drafts WHERE league_id=?", (lid,))
        conn.execute("DELETE FROM hl_leagues WHERE league_id=?", (lid,))
        conn.commit()


# ---------------------------------------------------------------------- Sleeper-compatible views
def users_view(conn, lg):
    """League members in Sleeper's /users shape (computer teams get stand-in users so names show up)."""
    out = []
    for r in get_rosters(conn, lg["league_id"]):
        if r.get("owner_id"):
            u = accounts.get_user(conn, r["owner_id"]) or {}
            out.append({"user_id": r["owner_id"], "username": u.get("username"), "display_name": u.get("display_name"),
                        "avatar": None, "is_owner": r["owner_id"] == lg["huddle"]["commissioner_id"],
                        "metadata": {"team_name": team_name(r)}, "league_id": lg["league_id"]})
        else:
            out.append({"user_id": f"cpu{r['roster_id']}", "username": None,
                        "display_name": f"Unclaimed ({(r.get('metadata') or {}).get('sleeper_owner') or 'imported'})" if r.get("unclaimed")
                        else "Computer" if r.get("cpu") else "Open seat",
                        "avatar": None, "is_owner": False, "is_bot": True, "metadata": {"team_name": team_name(r)},
                        "league_id": lg["league_id"]})
    return out


def rosters_view(conn, lg):
    out = []
    for r in get_rosters(conn, lg["league_id"]):
        x = {k: v for k, v in r.items() if k not in ("autopick",)}
        if not x.get("owner_id"):
            x["owner_id"] = f"cpu{r['roster_id']}"
        x["starters"] = _fit_starters(lg, r.get("starters"))
        out.append(x)
    return out


def league_view(lg):
    return {k: v for k, v in lg.items()}
