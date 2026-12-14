"""In-season tournament for Huddle-hosted leagues.

A side competition that runs during the regular season using the same weekly lineups. The winner
earns a bonus pick at the end of a round of next season's draft (by default round 2: the "2.11"
in a 10-team league).

Formats
  knockout  every team in a single-elimination bracket, one round per week (top seeds get byes
            when the field isn't a power of two). Higher score that week advances.
  groups    a group stage first: each week you play everyone in your group at once (all-play), for
            a few weeks. Group winners, plus the best runners-up when needed, go to a short knockout.

Ties in a knockout game go to the better seed.
"""
import random
import time

from . import hosted as H

DEFAULT = {"name": "In-season tournament", "format": "knockout", "group_weeks": 3, "seeding": "standings", "prize_round": 2}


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


def weeks(lg, t):
    """The weeks the tournament uses, in order, with what happens in each."""
    out = []
    w = t["start_week"]
    if t["format"] == "groups":
        for i in range(t["group_weeks"]):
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
    return dict({k: t[k] for k in ("name", "format", "group_weeks", "seeding", "prize_round", "start_week") if k in t}, status="scheduled")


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
        t["group_weeks"] = max(1, min(6, int(p.get("group_weeks") or t["group_weeks"])))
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
        t["group_scores"] = {}
    else:
        _start_knockout(lg, t, rids)


def _start_knockout(lg, t, seeds):
    size = 2 ** H.playoff_rounds(len(seeds))
    t["bracket"] = {"seeds": seeds, "path": [seeds[i - 1] if i <= len(seeds) else None for i in H._bracket_positions(size)],
                    "rounds": []}
    _schedule_round(lg, t)


def _schedule_round(lg, t):
    br = t["bracket"]
    ko = [w for w in weeks(lg, t) if w["stage"] == "knockout"]
    spec = ko[len(br["rounds"])]
    path = br["path"]
    games = [{"teams": [path[i], path[i + 1]], "points": None, "winner": None}
             for i in range(0, len(path), 2) if path[i] and path[i + 1]]
    byes = [path[i] or path[i + 1] for i in range(0, len(path), 2) if not (path[i] and path[i + 1]) and (path[i] or path[i + 1])]
    br["rounds"].append({"week": spec["week"], "label": spec["label"], "games": games, "byes": byes})


# ---------------------------------------------------------------------- results
def group_table(t):
    """Each group's standings so far: all-play wins and losses within the group, and points."""
    out = []
    for grp in t.get("groups") or []:
        rows = {rid: {"roster_id": rid, "wins": 0, "losses": 0, "ties": 0, "pf": 0.0} for rid in grp}
        for wk, sc in (t.get("group_scores") or {}).items():
            for a in grp:
                pa = sc.get(str(a), 0.0)
                rows[a]["pf"] = round(rows[a]["pf"] + pa, 2)
                for b in grp:
                    if a == b:
                        continue
                    pb = sc.get(str(b), 0.0)
                    rows[a]["wins" if pa > pb else "losses" if pa < pb else "ties"] += 1
        ranked = sorted(rows.values(), key=lambda r: (-(r["wins"] + 0.5 * r["ties"]), -r["pf"]))
        out.append(ranked)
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
        if week in gw:
            t["group_scores"][str(week)] = {str(rid): pts for rid, pts in points.items()}
        if week == gw[-1]:
            tables = group_table(t)
            winners = sorted([g[0] for g in tables], key=lambda r: (-(r["wins"] + 0.5 * r["ties"]), -r["pf"]))
            rest = sorted([r for g in tables for r in g[1:]], key=lambda r: (-(r["wins"] + 0.5 * r["ties"]), -r["pf"]))
            k = _ko_size(lg, t)
            seeds = [r["roster_id"] for r in (winners + rest)][:k] if len(winners) < k else [r["roster_id"] for r in winners[:k]]
            t["status"] = "knockout"
            _start_knockout(lg, t, seeds)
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
        _schedule_round(lg, t)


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
           "length": {f: len(weeks(lg, dict(DEFAULT, format=f, start_week=1, group_weeks=g)))
                      for f, g in (("knockout", 1), ("groups", 0))},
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
    tables = group_table(t) if t.get("groups") else []
    if live_pts and t["status"] == "groups":
        t2 = dict(t, group_scores=dict(t.get("group_scores") or {}, **{str(cur): {str(k): v for k, v in live_pts.items()}}))
        tables = group_table(t2)
    rounds = []
    for r in (t.get("bracket") or {}).get("rounds", []):
        games = []
        for g in r["games"]:
            pts = g["points"] or ([live_pts.get(g["teams"][0]), live_pts.get(g["teams"][1])] if r["week"] == cur and live_pts else None)
            games.append(dict(g, points=pts, live=g["points"] is None and bool(live_pts) and r["week"] == cur))
        rounds.append(dict(r, games=games))
    out["tournament"] = dict(t, weeks=plan, groups_table=tables, rounds=rounds, prize=prize_label(lg, t),
                             prize_season=int(lg["season"]) + 1, current_week=cur, live=bool(live_pts),
                             champion_name=t.get("champion_name"))
    return out
