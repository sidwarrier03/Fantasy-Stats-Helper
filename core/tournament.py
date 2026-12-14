"""In-season tournament for Huddle-hosted leagues.

Runs inside the regular season, like the NBA Cup: a tournament game IS that week's regular-season
game, so it counts in the standings. Teams that aren't playing a tournament game that week (byes,
knocked out) keep their scheduled opponent when they can; teams whose scheduled opponent is in a
tournament game play each other. The winner earns a bonus pick at the end of a round of next
season's draft (by default round 2: the "2.11" in a 10-team league).

Formats
  knockout  every team in a single-elimination bracket, one round per week (top seeds get byes
            when the field isn't a power of two). Higher score that week advances.
  groups    a group stage first: everyone plays each team in their group once, head to head.
            Group winners, plus the best runners-up when needed, go to a short knockout.

Ties in a knockout game go to the better seed (and count as a tie in the standings).
"""
import random
import time

from . import hosted as H

DEFAULT = {"name": "In-season tournament", "format": "knockout", "seeding": "standings", "prize_round": 2}
GROUP_NAMES = "ABCDEFGH"


def get(lg):
    return lg["huddle"].get("tournament")


def _n(lg):
    return lg["total_rosters"]


def _ko_size(lg, t):
    if t["format"] == "knockout":
        return _n(lg)
    return 2 if _group_count(_n(lg)) == 1 else 4


def _group_count(n):
    return max(1, round(n / 4))


def _group_sizes(n):
    g = _group_count(n)
    return [n // g + (1 if i < n % g else 0) for i in range(g)]


def _rr_weeks(size):
    """Weeks a group needs so everyone plays everyone once (odd groups: one team sits out each week)."""
    return size - 1 if size % 2 == 0 else size


def group_week_count(lg, t):
    sizes = [len(g) for g in t["groups"]] if t.get("groups") else _group_sizes(_n(lg))
    return max(_rr_weeks(x) for x in sizes)


def weeks(lg, t):
    """The weeks the tournament uses, in order, with what happens in each."""
    out = []
    w = t["start_week"]
    if t["format"] == "groups":
        for i in range(group_week_count(lg, t)):
            out.append({"week": w, "stage": "groups", "label": f"Group week {i + 1}"})
            w += 1
    size = _ko_size(lg, t)
    rounds = H.playoff_rounds(size)
    for i in range(rounds):
        left = 2 ** (rounds - i)
        label = "Final" if left == 2 else "Semifinals" if left == 4 else "Quarterfinals" if left == 8 else f"Round of {left}"
        if i == 0 and left != size:
            label = "Opening round"  # top seeds have byes
        out.append({"week": w, "stage": "knockout", "label": label})
        w += 1
    return out


def prize_label(lg, t):
    return H.pick_label(int(t["prize_round"]), _n(lg) + 1)


def fresh_copy(t):
    """The same tournament for next season (settings only)."""
    return dict({k: t[k] for k in ("name", "format", "seeding", "prize_round", "start_week") if k in t}, status="scheduled")


# ---------------------------------------------------------------------- setup
def setup(conn, lg, user, p):
    """Create, change or cancel the tournament (commissioner). Changes are allowed until it's seeded."""
    if not H.is_commish(lg, user):
        raise H.GameError("Only the commissioner can set up the tournament.")
    with H.LOCK:
        lg = H.get_league(conn, lg["league_id"])
        cur = get(lg)
        if p.get("cancel"):
            if cur and cur.get("status") == "complete":
                raise H.GameError("The tournament is already over.")
            _restore_schedule(conn, lg, cur or {})
            lg["huddle"].pop("tournament", None)
            H._save_league(conn, lg)
            conn.commit()
            return None
        if cur and cur.get("status") not in (None, "scheduled"):
            raise H.GameError("The tournament has already started, so it can't be changed. You can cancel it.")
        if lg["status"] == "complete":
            raise H.GameError("The season is over.")
        if _n(lg) < 4:
            raise H.GameError("A tournament needs at least 4 teams.")
        t = dict(DEFAULT, **(cur or {}))
        for k in ("name", "format", "seeding"):
            if p.get(k):
                t[k] = str(p[k])[:60]
        if t["format"] not in ("knockout", "groups"):
            raise H.GameError("Pick a knockout or a group-stage tournament.")
        if t["seeding"] not in ("standings", "random"):
            t["seeding"] = "standings"
        t["prize_round"] = max(1, min(10, int(p.get("prize_round") or t["prize_round"])))
        reg = H.reg_weeks(lg)
        done = lg["huddle"].get("finalized_week") or (lg["settings"]["start_week"] - 1)
        earliest = earliest_start(conn, lg)
        t["start_week"] = int(p.get("start_week") or t.get("start_week") or earliest)
        if t["start_week"] < earliest:
            raise H.GameError(f"The tournament can start in week {earliest} at the earliest.")
        plan = weeks(lg, t)
        if plan[-1]["week"] > reg[-1]:
            need = len(plan)
            raise H.GameError(f"This tournament takes {need} weeks, so it has to start by week {reg[-1] - need + 1} to finish "
                              f"before the playoffs (week {reg[-1]} is the last regular-season week).")
        t["status"] = "scheduled"
        lg["huddle"]["tournament"] = t
        if t["start_week"] - 1 <= done:  # the week before it is already in the books: seed now
            _seed(conn, lg, t)
        H._save_league(conn, lg)
        conn.commit()
        return t


def earliest_start(conn, lg):
    """The first week a tournament could start: the next week that hasn't kicked off."""
    reg = H.reg_weeks(lg)
    done = lg["huddle"].get("finalized_week") or (lg["settings"]["start_week"] - 1)
    earliest = max(reg[0], done + 1, H.current_week(conn, lg) if lg["status"] == "in_season" else reg[0])
    if lg["huddle"]["mode"] == "live" and lg["status"] == "in_season":
        kicks = H.kickoffs(conn, int(lg["season"]), earliest)
        if kicks and min(kicks.values()) <= time.time():
            earliest += 1  # that week's games have begun
    return earliest


def _seed(conn, lg, t):
    rids = [x["roster_id"] for x in H.standings(conn, lg)]
    played = any(x["wins"] + x["losses"] + x["ties"] for x in H.standings(conn, lg))
    if t["seeding"] == "random" or not played:
        random.shuffle(rids)
    t["seeds"] = rids
    t["status"] = "groups" if t["format"] == "groups" else "knockout"
    if t["format"] == "groups":
        g = _group_count(len(rids))
        groups = [[] for _ in range(g)]
        for i, rid in enumerate(rids):  # snake: group A gets seeds 1, 2g, 2g+1...
            k = i % g if (i // g) % 2 == 0 else g - 1 - i % g
            groups[k].append(rid)
        t["groups"] = groups
        gweeks = [w["week"] for w in weeks(lg, t) if w["stage"] == "groups"]
        games = []
        for gi, grp in enumerate(groups):  # round robin inside each group, one game a week
            rr = H._round_robin(grp + ([None] if len(grp) % 2 else []))
            for i, wk in enumerate(gweeks[:len(rr)]):
                games += [{"week": wk, "group": gi, "teams": [a, b], "points": None} for a, b in rr[i] if a and b]
        t["group_games"] = games
        for wk in gweeks:
            _apply_week(conn, lg, t, wk, [x["teams"] for x in games if x["week"] == wk])
    else:
        _start_knockout(conn, lg, t, rids)


def _start_knockout(conn, lg, t, seeds):
    size = 2 ** H.playoff_rounds(len(seeds))
    t["bracket"] = {"seeds": seeds, "path": [seeds[i - 1] if i <= len(seeds) else None for i in H._bracket_positions(size)],
                    "rounds": []}
    _schedule_round(conn, lg, t)


def _schedule_round(conn, lg, t):
    br = t["bracket"]
    ko = [w for w in weeks(lg, t) if w["stage"] == "knockout"]
    spec = ko[len(br["rounds"])]
    path = br["path"]
    games = [{"teams": [path[i], path[i + 1]], "points": None, "winner": None}
             for i in range(0, len(path), 2) if path[i] and path[i + 1]]
    byes = [path[i] or path[i + 1] for i in range(0, len(path), 2) if not (path[i] and path[i + 1]) and (path[i] or path[i + 1])]
    br["rounds"].append({"week": spec["week"], "label": spec["label"], "games": games, "byes": byes})
    _apply_week(conn, lg, t, spec["week"], [g["teams"] for g in games])


# ---------------------------------------------------------------------- the regular-season schedule
def _apply_week(conn, lg, t, week, pairs):
    """Make the tournament games that week's regular-season games. Everyone else keeps their scheduled
    opponent when both are free; teams whose opponent is in a tournament game play each other."""
    lid = lg["league_id"]
    cur = {r["roster_id"]: r["matchup_id"] for r in conn.execute(
        "SELECT roster_id, matchup_id FROM hl_schedule WHERE league_id=? AND week=?", (lid, week))}
    t.setdefault("original_schedule", {}).setdefault(str(week), [[rid, mid] for rid, mid in sorted(cur.items())])
    busy = {x for p in pairs for x in p}
    games = [list(p) for p in pairs]
    by_mid = {}
    for rid, mid in sorted(cur.items()):
        by_mid.setdefault(mid, []).append(rid)
    orphans = []
    for mid in sorted(by_mid):
        free = [x for x in by_mid[mid] if x not in busy]
        if len(free) == 2:
            games.append(free)
        else:
            orphans += free
    orphans += [r["roster_id"] for r in H.get_rosters(conn, lid) if r["roster_id"] not in cur and r["roster_id"] not in busy]
    games += [[orphans[i], orphans[i + 1]] for i in range(0, len(orphans) - 1, 2)]  # an odd one out has a bye
    conn.execute("DELETE FROM hl_schedule WHERE league_id=? AND week=?", (lid, week))
    for mid, (a, b) in enumerate(games, start=1):
        conn.executemany("INSERT INTO hl_schedule VALUES(?,?,?,?)", [(lid, week, a, mid), (lid, week, b, mid)])


def _restore_schedule(conn, lg, t):
    """Cancelled: weeks that haven't kicked off go back to their original matchups."""
    first = earliest_start(conn, lg)
    for wk, rows in (t.get("original_schedule") or {}).items():
        if int(wk) < first:
            continue
        conn.execute("DELETE FROM hl_schedule WHERE league_id=? AND week=?", (lg["league_id"], int(wk)))
        conn.executemany("INSERT INTO hl_schedule VALUES(?,?,?,?)", [(lg["league_id"], int(wk), rid, mid) for rid, mid in rows])


def week_games(lg, week):
    """{frozenset of the two roster ids: stage label} for the tournament games in a week."""
    t = get(lg)
    out = {}
    if not t:
        return out
    for g in t.get("group_games") or []:
        if g["week"] == week:
            out[frozenset(g["teams"])] = f"Group {GROUP_NAMES[g['group']]}"
    for r in (t.get("bracket") or {}).get("rounds", []):
        if r["week"] == week:
            for g in r["games"]:
                out[frozenset(g["teams"])] = r["label"]
    return out


# ---------------------------------------------------------------------- results
def _pct(r):
    return (r["wins"] + 0.5 * r["ties"]) / r["games"] if r["games"] else 0.0


def group_table(t, live=None, live_week=None):
    """Each group's standings: head-to-head record against groupmates, and points (per game for ranking)."""
    out = []
    for gi, grp in enumerate(t.get("groups") or []):
        rows = {rid: {"roster_id": rid, "wins": 0, "losses": 0, "ties": 0, "pf": 0.0, "games": 0} for rid in grp}
        for g in t.get("group_games") or []:
            if g["group"] != gi:
                continue
            pts = g["points"] or ([live.get(g["teams"][0], 0.0), live.get(g["teams"][1], 0.0)] if live and g["week"] == live_week else None)
            if not pts:
                continue
            for (a, pa), (b, pb) in (((g["teams"][0], pts[0]), (g["teams"][1], pts[1])), ((g["teams"][1], pts[1]), (g["teams"][0], pts[0]))):
                rows[a]["pf"] = round(rows[a]["pf"] + pa, 2)
                rows[a]["games"] += 1
                rows[a]["wins" if pa > pb else "losses" if pa < pb else "ties"] += 1
        out.append(sorted(rows.values(), key=lambda r: (-_pct(r), -(r["pf"] / r["games"] if r["games"] else 0))))
    return out


def on_week_final(conn, lg, week, points):
    """Called when a week's results are final. `points` is roster_id -> that week's score. Saves into lg."""
    t = get(lg)
    if not t or t.get("status") == "complete":
        return
    if t.get("status") == "scheduled":
        if week == t["start_week"] - 1:  # seeded from the standings as they stand going into its first week
            _seed(conn, lg, t)
        return
    if t["status"] == "groups":
        gw = [w["week"] for w in weeks(lg, t) if w["stage"] == "groups"]
        for g in t["group_games"]:
            if g["week"] == week:
                g["points"] = [points.get(g["teams"][0], 0.0), points.get(g["teams"][1], 0.0)]
        if week == gw[-1]:
            rank = lambda r: (-_pct(r), -(r["pf"] / r["games"] if r["games"] else 0))
            tables = group_table(t)
            winners = sorted([g[0] for g in tables], key=rank)
            rest = sorted([r for g in tables for r in g[1:]], key=rank)
            k = _ko_size(lg, t)
            seeds = [r["roster_id"] for r in (winners + rest)][:k] if len(winners) < k else [r["roster_id"] for r in winners[:k]]
            t["status"] = "knockout"
            _start_knockout(conn, lg, t, seeds)
        return
    br = t["bracket"]
    rnd = next((r for r in br["rounds"] if r["week"] == week), None)
    if not rnd:
        return
    seeds = br["seeds"]
    for g in rnd["games"]:
        a, b = g["teams"]
        pa, pb = points.get(a, 0.0), points.get(b, 0.0)
        g["points"] = [pa, pb]
        g["winner"] = a if pa > pb or (pa == pb and seeds.index(a) < seeds.index(b)) else b
    won = set(rnd["byes"]) | {g["winner"] for g in rnd["games"]}
    path = br["path"]
    br["path"] = [next((x for x in (path[i], path[i + 1]) if x in won), None) for i in range(0, len(path), 2)]
    if len(won) == 1:
        _crown(conn, lg, t, next(iter(won)))
    else:
        _schedule_round(conn, lg, t)


def _crown(conn, lg, t, rid):
    t["status"] = "complete"
    t["champion"] = rid
    r = H.get_roster(conn, lg["league_id"], rid)
    t["champion_name"] = H.team_name(r)
    nxt = str(int(lg["season"]) + 1)
    bonus = [b for b in lg["huddle"].get("bonus_picks") or [] if not (b.get("source") == "tournament" and b["season"] == lg["season"])]
    bonus.append({"season": nxt, "round": int(t["prize_round"]), "roster_id": rid, "source": "tournament", "won_in": lg["season"],
                  "label": prize_label(lg, t), "reason": f"{t['name']} champion ({lg['season']})"})
    lg["huddle"]["bonus_picks"] = bonus
    H._txn(conn, lg, "commissioner", "complete", {"roster_ids": [rid], "adds": None, "drops": None,
                                                  "metadata": {"notes": f"{H.team_name(r)} won the {t['name']} and earned the "
                                                                        f"{nxt} {prize_label(lg, t)} pick"}},
           week=lg["huddle"].get("finalized_week"))


# ---------------------------------------------------------------------- view
def view(conn, lg, user):
    t = get(lg)
    names = {r["roster_id"]: H.team_name(r) for r in H.get_rosters(conn, lg["league_id"])}
    me = H.roster_of(conn, lg, user)
    out = {"tournament": None, "commissioner": H.is_commish(lg, user), "names": names, "me": me and me["roster_id"],
           "teams": _n(lg), "reg_weeks": H.reg_weeks(lg), "defaults": DEFAULT,
           "earliest": earliest_start(conn, lg), "prize_default": prize_label(lg, DEFAULT),
           "length": {f: len(weeks(lg, dict(DEFAULT, format=f, start_week=1))) for f in ("knockout", "groups")},
           "bonus_picks": [dict(b, team_name=names.get(int(b["roster_id"]))) for b in lg["huddle"].get("bonus_picks") or []]}
    if not t:
        return out
    cur = H.current_week(conn, lg)
    plan = weeks(lg, t)
    live_pts = {}
    if t.get("status") in ("groups", "knockout") and lg["status"] == "in_season" and lg["huddle"]["mode"] == "live":
        tw = [w["week"] for w in plan]
        if cur in tw and cur > (lg["huddle"].get("finalized_week") or 0):
            live_pts = {m["roster_id"]: m["points"] for m in H.matchups(conn, lg, cur)}
    tables = group_table(t, live_pts, cur) if t.get("groups") else []
    ggames = []
    for g in t.get("group_games") or []:
        live_now = g["points"] is None and bool(live_pts) and g["week"] == cur
        ggames.append(dict(g, points=g["points"] or ([live_pts.get(g["teams"][0]), live_pts.get(g["teams"][1])] if live_now else None),
                           live=live_now))
    rounds = []
    for r in (t.get("bracket") or {}).get("rounds", []):
        games = []
        for g in r["games"]:
            pts = g["points"] or ([live_pts.get(g["teams"][0]), live_pts.get(g["teams"][1])] if r["week"] == cur and live_pts else None)
            games.append(dict(g, points=pts, live=g["points"] is None and bool(live_pts) and r["week"] == cur))
        rounds.append(dict(r, games=games))
    out["tournament"] = dict({k: v for k, v in t.items() if k != "original_schedule"}, weeks=plan, groups_table=tables, rounds=rounds,
                             group_games=ggames, prize=prize_label(lg, t),
                             prize_season=int(lg["season"]) + 1, current_week=cur, live=bool(live_pts),
                             champion_name=t.get("champion_name"))
    return out
