"""HTTP routes for Huddle-hosted leagues.

/api/hl/...   what the Huddle screens use (league home, team, players, draft, trades, settings)
/api/v1/...   a Sleeper-compatible read API for hosted leagues (same paths and shapes as api.sleeper.app/v1)
"""
import json

from . import accounts, hosted as H, hosted_import, queries as Q, tournament


class AuthError(PermissionError):
    pass


def _need_user(user):
    if not user:
        raise AuthError("Sign in first.")
    return user


def _league_for(conn, user, lid, member=True):
    lg = H.get_league(conn, lid or "")
    if not lg:
        raise LookupError("League not found")
    if member and not (H.roster_of(conn, lg, user) or H.is_commish(lg, user)):
        raise AuthError("You're not in this league.")
    return H.tick(conn, lg)


def _names(conn, pids):
    return H._player_info(conn, [p for p in pids if p and p != "0"])


def _txn_view(t, info, teams):
    def plist(d):
        return [{"id": p, "name": (info.get(p) or {}).get("full_name") or p, "pos": (info.get(p) or {}).get("pos"),
                 "team_name": teams.get(rid)} for p, rid in (d or {}).items()]
    return {"id": t["transaction_id"], "type": t["type"], "status": t["status"], "week": t.get("leg"),
            "created": t["created"] / 1000, "rosters": [{"roster_id": r, "team_name": teams.get(r)} for r in t["roster_ids"]],
            "adds": plist(t.get("adds")), "drops": plist(t.get("drops")), "bid": (t.get("settings") or {}).get("waiver_bid"),
            "notes": (t.get("metadata") or {}).get("notes"), "creator": t.get("creator")}


def _txns_view(conn, lg, txns):
    pids = set()
    for t in txns:
        pids |= set((t.get("adds") or {}).keys()) | set((t.get("drops") or {}).keys())
    info = _names(conn, pids)
    teams = {r["roster_id"]: H.team_name(r) for r in H.get_rosters(conn, lg["league_id"])}
    return [_txn_view(t, info, teams) for t in txns]


def _summary(lg):
    s = lg["settings"]
    return {"id": lg["league_id"], "name": lg["name"], "season": int(lg["season"]), "mode": lg["huddle"]["mode"],
            "status": lg["status"], "teams": lg["total_rosters"], "settings": s, "roster_positions": lg["roster_positions"],
            "scoring_settings": lg["scoring_settings"], "reg_weeks": H.reg_weeks(lg), "playoff_weeks": H.playoff_weeks(lg),
            "champion": lg["huddle"].get("champion"), "bracket": lg["huddle"].get("bracket"),
            "dynasty": s.get("type") == 2, "faab": s.get("waiver_type") == 2, "waiver_kind": {0: "rolling", 1: "reverse", 2: "faab"}.get(s.get("waiver_type"), "rolling"),
            "taxi_slots": H.taxi_slots(lg), "median": bool(s.get("league_average_match")), "reseed": not H.fixed_bracket(lg),
            "imported_from": lg["huddle"].get("imported_from"), "previous_league_id": lg.get("previous_league_id"),
            "next_league_id": lg["huddle"].get("next_league_id"), "history": lg["huddle"].get("history") or [],
            "tournament": _tourney_brief(lg)}


def _tourney_brief(lg):
    t = tournament.get(lg)
    if not t:
        return None
    nxt = next((r for r in (t.get("bracket") or {}).get("rounds", []) if any(g["winner"] is None for g in r["games"])), None)
    return {"name": t["name"], "status": t.get("status"), "champion_name": t.get("champion_name"), "start_week": t["start_week"],
            "prize": tournament.prize_label(lg, t), "stage": nxt and nxt.get("label"), "stage_week": nxt and nxt.get("week")}


def _future_picks(lg, rid, names):
    """Dynasty: the draft picks a team owns over the next seasons (own, acquired, bonus), and the ones it traded away."""
    if lg["settings"].get("type") != 2:
        return []
    rounds = int(lg["settings"].get("rookie_rounds") or 4)
    first = int(lg["season"]) + (0 if lg["status"] == "pre_draft" else 1)
    traded = {(str(t["season"]), int(t["round"]), int(t["roster_id"])): int(t["owner_id"]) for t in lg["huddle"].get("traded_picks") or []}
    out = []
    for season in (str(first), str(first + 1), str(first + 2)):
        for rnd in range(1, rounds + 1):
            for orig in names:
                owner = traded.get((season, rnd, orig), orig)
                if owner == rid or orig == rid:
                    out.append({"season": int(season), "round": rnd, "from": None if orig == rid else names[orig],
                                "traded_to": names.get(owner) if owner != rid else None})
        for b in lg["huddle"].get("bonus_picks") or []:
            if str(b["season"]) == season and int(b["roster_id"]) == rid:
                out.append({"season": int(season), "round": int(b["round"]), "bonus": b.get("label"), "reason": b.get("reason")})
    return out


# ---------------------------------------------------------------------- views
def league_home(conn, lg, user):
    me = H.roster_of(conn, lg, user)
    week = H.current_week(conn, lg)
    show = week
    if lg["status"] == "complete":
        show = H.last_week(lg)
    rosters = H.get_rosters(conn, lg["league_id"])
    names = {r["roster_id"]: H.team_name(r) for r in rosters}
    owners = {u["user_id"]: u for u in H.users_view(conn, lg)}
    st = {x["roster_id"]: x for x in H.standings(conn, lg)}
    teams = []
    for r in rosters:
        x = st[r["roster_id"]]
        oid = r.get("owner_id") or f"cpu{r['roster_id']}"
        teams.append(dict(x, owner=(owners.get(oid) or {}).get("display_name"), you=bool(me and me["roster_id"] == r["roster_id"]),
                          budget_left=lg["settings"]["waiver_budget"] - x["waiver_budget_used"]))
    teams.sort(key=lambda t: t["rank"])
    ms = H.matchups(conn, lg, show, with_proj=True) if lg["status"] in ("in_season", "complete") else []
    pairs = {}
    for m in ms:
        if m.get("matchup_id"):
            pairs.setdefault(m["matchup_id"], []).append({"roster_id": m["roster_id"], "team_name": names[m["roster_id"]],
                                                         "points": m["points"], "projected": m.get("projected")})
    bracket = lg["huddle"].get("bracket")
    tgames = tournament.week_games(lg, show)
    d = H.get_draft(conn, lg)
    clock = H.on_the_clock(conn, lg, d) if d else None
    out = {"league": _summary(lg), "week": week, "shown_week": show, "commissioner": H.is_commish(lg, user),
           "invite_code": lg["huddle"]["invite_code"],
           "me": {"roster_id": me["roster_id"], "team_name": H.team_name(me)} if me else None,
           "teams": teams, "matchups": [{"matchup_id": k, "teams": v, "tournament": tgames.get(frozenset(x["roster_id"] for x in v))}
                                        for k, v in sorted(pairs.items())],
           "points_visible": bool(H.week_points(conn, lg, show)) or lg["huddle"]["mode"] == "live",
           "bracket": bracket, "names": names, "champion": names.get(lg["huddle"].get("champion")),
           "recent": _txns_view(conn, lg, [t for t in H.transactions(conn, lg["league_id"], limit=40)
                                           if t["status"] in ("complete", "failed")][:12]),
           "draft": {"status": d["status"] if d else None, "clock": clock,
                     "my_turn": bool(clock and me and clock["roster_id"] == me["roster_id"])}}
    return out


def _player_rows(conn, lg, pids, week, scoring, model=False):
    """Per-player stats for hosted-league screens: projection, points, season form, game status, Huddle model."""
    info = _names(conn, pids)
    prows = Q.proj_rows(conn, int(lg["season"]), week, scoring)
    proj = {p: v["pts"] for p, v in prows.items()}
    pts = H.week_points(conn, lg, week)
    season = int(lg["season"])
    replay = lg["huddle"]["mode"] == "replay"
    # Replays show the team a player was on that week, and hide today's injury tags (they'd be from the future).
    played = {r["player_id"]: r["team"] for r in conn.execute("SELECT player_id, team FROM stats WHERE season=? AND week=?", (season, week))} if replay else {}
    # Season form only counts games before this week, so replay leagues never see the future.
    form = Q.window_summaries(conn, season, scoring, 1, max(1, week - 1)) if week > 1 else {}
    kicks = H.kickoffs(conn, season, week)
    opps = Q.opponents(conn, season)
    sit = {}
    if model and lg["huddle"]["mode"] == "live" and pids:
        try:
            sit = {p["id"]: p for p in Q.start_sit(conn, list(pids), scoring, week)["players"]}
        except Exception:
            sit = {}
    out = {}
    for pid in pids:
        p = info.get(pid) or {}
        team = ((prows.get(pid) or {}).get("team") or played.get(pid) or p.get("team")) if replay else p.get("team")
        o = opps.get((week, team))
        f = form.get(pid) or {}
        m = sit.get(pid) or {}
        inj = None if replay else p.get("injury_status")
        out[pid] = {"id": pid, "name": p.get("full_name") or pid, "pos": p.get("pos"), "team": team,
                    "ir_ok": (pid not in proj) if replay else inj in H.RESERVE_OK,
                    "inj": inj, "opp": o[0] if o else None, "home": o[1] if o else None, "bye": not o,
                    "kickoff": kicks.get(p.get("team")), "locked": H.player_locked(conn, lg, pid, week, p.get("team"), kicks),
                    "proj": proj.get(pid), "pts": pts.get(pid) if pts else None,
                    "ppg": f.get("ppg"), "l3": f.get("l3"), "gp": f.get("gp"),
                    "huddle": m.get("score"), "floor": m.get("floor"), "ceiling": m.get("ceiling"),
                    "boom": m.get("boom"), "bust": m.get("bust"), "reasons": m.get("reasons")}
    return out


def _taxi_ok(conn, lg, pid):
    if lg["settings"].get("type") != 2 or not H.taxi_slots(lg):
        return False
    yrs = H.years_in_league(conn, lg, pid)
    return yrs is not None and yrs < int(lg["settings"].get("taxi_years") or 1)


def team_view(conn, lg, user, rid, week=None):
    r = H.get_roster(conn, lg["league_id"], rid)
    if not r:
        raise LookupError("Team not found")
    cur = H.current_week(conn, lg)
    week = int(week or cur)
    scoring = f"league:{lg['league_id']}"
    starters = H._fit_starters(lg, H.lineup_for(conn, lg, r, week) if week != cur else r.get("starters"))
    rows = _player_rows(conn, lg, set(r["players"]) | {p for p in starters if p != "0"}, week, scoring,
                        model=(week == cur and lg["status"] == "in_season"))
    slots = H.starter_slots(lg)
    res = set(r.get("reserve") or [])
    taxi = set(r.get("taxi") or [])
    bench = [p for p in r["players"] if p not in starters and p not in res and p not in taxi]
    names = {x["roster_id"]: H.team_name(x) for x in H.get_rosters(conn, lg["league_id"])}
    return {"league": _summary(lg), "week": week, "current_week": cur, "roster_id": r["roster_id"], "team_name": H.team_name(r),
            "can_edit": H.can_manage(conn, lg, user, r) and week == cur and lg["status"] in ("in_season", "pre_draft"),
            "yours": H.owns(r, user), "cpu": r.get("cpu", False), "autopick": r.get("autopick", False),
            "slots": [{"slot": s, "player": rows.get(p) if p != "0" else None} for s, p in zip(slots, starters)],
            "bench": [dict(rows[p], taxi_ok=_taxi_ok(conn, lg, p)) for p in bench if p in rows],
            "reserve": [rows[p] for p in r.get("reserve") or [] if p in rows],
            "taxi": [rows[p] for p in r.get("taxi") or [] if p in rows], "taxi_slots": H.taxi_slots(lg),
            "over_limit": max(0, len(H.active_players(r)) - H.max_active(lg)), "unclaimed": bool(r.get("unclaimed")),
            "sleeper_owner": (r.get("metadata") or {}).get("sleeper_owner"),
            "future_picks": _future_picks(lg, r["roster_id"], names),
            "ir_slots": H.reserve_slots(lg), "max_active": H.max_active(lg), "eligible": {k: sorted(v) for k, v in H.SLOT_ELIGIBLE.items()},
            "record": {k: r["settings"][k] for k in ("wins", "losses", "ties")},
            "points": round(sum((rows.get(p) or {}).get("pts") or 0 for p in starters if p != "0"), 2),
            "projected": round(sum((rows.get(p) or {}).get("proj") or 0 for p in starters if p != "0"), 2),
            "budget_left": lg["settings"]["waiver_budget"] - r["settings"].get("waiver_budget_used", 0),
            "waiver_position": r["settings"].get("waiver_position"),
            "pending": _txns_view(conn, lg, [t for t in H.transactions(conn, lg["league_id"], status="pending", typ="waiver")
                                             if t["roster_ids"][0] == r["roster_id"]]) if H.owns(r, user) or H.can_manage(conn, lg, user, r) else []}


def matchup_view(conn, lg, user, week=None, rid=None):
    week = int(week or (H.last_week(lg) if lg["status"] == "complete" else H.current_week(conn, lg)))
    sched = {x["roster_id"]: x["matchup_id"] for x in conn.execute(
        "SELECT roster_id, matchup_id FROM hl_schedule WHERE league_id=? AND week=?", (lg["league_id"], week))}
    me = H.roster_of(conn, lg, user)
    rid = int(rid) if rid else (me["roster_id"] if me and me["roster_id"] in sched else next(iter(sched), None))
    if rid is None:
        return {"week": week, "sides": [], "league": _summary(lg)}
    mid = sched.get(rid)
    ids = [x for x, m in sched.items() if m == mid] if mid else [rid]
    ids.sort(key=lambda x: (x != rid, x))
    sides = [team_view(conn, lg, user, x, week) for x in ids]
    tg = tournament.get(lg)
    stage = tournament.week_games(lg, week).get(frozenset(ids))
    return {"week": week, "league": _summary(lg), "sides": sides, "playoff": week in H.playoff_weeks(lg),
            "tournament": stage and {"name": tg["name"], "stage": stage},
            "final": H.week_final(conn, lg, week), "weeks": H.reg_weeks(lg) + H.playoff_weeks(lg)}


def players_view(conn, lg, user, pos=None, q=None, avail="available", limit=300):
    """League player pool with status (free agent, waivers, rostered) and stats in this league's scoring."""
    season = int(lg["season"])
    week = H.current_week(conn, lg)
    scoring = f"league:{lg['league_id']}"
    owners = H.owners(conn, lg["league_id"])
    names = {r["roster_id"]: H.team_name(r) for r in H.get_rosters(conn, lg["league_id"])}
    pool = {r[0] for r in conn.execute("SELECT DISTINCT player_id FROM projections WHERE season=?", (season,))}
    pool |= {r[0] for r in conn.execute("SELECT DISTINCT player_id FROM stats WHERE season=? AND week < ?", (season, week))}
    info = _names(conn, pool)
    ros = H.ros_values(conn, lg)
    waived = {r[0] for r in conn.execute("SELECT player_id FROM hl_waivers WHERE league_id=?", (lg["league_id"],))}
    kicks = H.kickoffs(conn, season, week)
    rows = []
    for pid in pool:
        p = info.get(pid) or {}
        if p.get("pos") not in H.FANTASY_POS or (pos and pos != "ALL" and p["pos"] != pos):
            continue
        if q and q.lower() not in (p.get("full_name") or "").lower():
            continue
        owner = owners.get(pid)
        if avail == "available" and owner:
            continue
        status = "rostered" if owner else ("waivers" if pid in waived or (lg["huddle"]["mode"] == "live" and
                                                                          H.player_locked(conn, lg, pid, week, p.get("team"), kicks)) else "free_agent")
        rows.append({"id": pid, "status": status, "owner": names.get(owner), "owner_roster": owner, "ros": round(ros.get(pid, 0), 1)})
    rows.sort(key=lambda x: -x["ros"])
    rows = rows[:limit]
    stats = _player_rows(conn, lg, [x["id"] for x in rows], week, scoring)
    trend = {r[0]: r[1] for r in conn.execute("SELECT player_id, count FROM trending WHERE kind='add'")} if lg["huddle"]["mode"] == "live" else {}
    me = H.roster_of(conn, lg, user)
    for x in rows:
        x.update(stats.get(x["id"]) or {})
        x["adds_24h"] = trend.get(x["id"])
    mine = None
    if me:
        mi = _names(conn, me["players"])
        mine = {"roster_id": me["roster_id"], "full": not H._room(lg, me),
                "players": [{"id": p, "name": (mi.get(p) or {}).get("full_name") or p, "pos": (mi.get(p) or {}).get("pos")}
                            for p in H.active_players(me)],
                "budget_left": lg["settings"]["waiver_budget"] - me["settings"].get("waiver_budget_used", 0)}
    return {"league": _summary(lg), "week": week, "rows": rows, "me": mine, "faab": lg["settings"]["waiver_type"] == 2}


def draft_view(conn, lg, user):
    d = H.get_draft(conn, lg)
    picks = H.draft_picks(conn, d["draft_id"])
    taken = {p["player_id"] for p in picks}
    rosters = H.get_rosters(conn, lg["league_id"])
    names = {r["roster_id"]: H.team_name(r) for r in rosters}
    me = H.roster_of(conn, lg, user)
    clock = H.on_the_clock(conn, lg, d)
    ranked = H.draft_rankings(conn, lg, d)
    taken |= set(H.owners(conn, lg["league_id"]))
    avail = [x for x in ranked if x["id"] not in taken][:400]
    order = [{"slot": int(k), "roster_id": v, "team_name": names[v]} for k, v in sorted(d["slot_to_roster_id"].items(), key=lambda kv: int(kv[0]))] \
        if d["slot_to_roster_id"] else [{"slot": None, "roster_id": r["roster_id"], "team_name": names[r["roster_id"]]} for r in rosters]
    mine = [p for p in picks if me and p["roster_id"] == me["roster_id"]]
    seq = H.pick_order(d) if d["slot_to_roster_id"] else (H.build_order(lg, dict(d, slot_to_roster_id={
        str(i + 1): r["roster_id"] for i, r in enumerate(rosters)})) if d["status"] == "pre_draft" and d.get("pool") == "rookies" else [])
    extra = [x for x in seq if x.get("bonus")]
    return {"league": _summary(lg), "draft": d, "clock": clock, "order": order, "teams": d["settings"]["teams"],
            "rounds": d["settings"]["rounds"], "picks": [dict(p, team_name=names[p["roster_id"]]) for p in picks],
            "sequence": [dict(x, team_name=names.get(x["roster_id"]), from_team=names.get(x.get("original_roster_id"))
                              if x.get("original_roster_id") != x["roster_id"] else None) for x in seq],
            "extra_picks": [dict(x, team_name=names.get(x["roster_id"])) for x in extra],
            "bonus_upcoming": [dict(b, team_name=names.get(int(b["roster_id"]))) for b in lg["huddle"].get("bonus_picks") or []
                               if str(b["season"]) == str(d.get("season") or lg["season"])],
            "my_total": sum(1 for x in seq if me and x["roster_id"] == me["roster_id"]) if seq else d["settings"]["rounds"],
            "pool": d.get("pool") or "all", "type": d["type"], "order_set": bool(d.get("order_set")),
            "available": avail, "me": me and {"roster_id": me["roster_id"], "autopick": me.get("autopick", False)},
            "my_picks": mine, "commissioner": H.is_commish(lg, user),
            "can_pick": bool(clock and ((me and clock["roster_id"] == me["roster_id"]) or H.is_commish(lg, user))),
            "open_seats": sum(1 for r in rosters if not r.get("owner_id"))}


def trades_view(conn, lg, user):
    me = H.roster_of(conn, lg, user)
    txns = H.transactions(conn, lg["league_id"], typ="trade", limit=100)
    rosters = H.get_rosters(conn, lg["league_id"])
    ros = H.ros_values(conn, lg)
    allp = set()
    for r in rosters:
        allp |= set(r["players"])
    info = _names(conn, allp)
    from . import queries
    vals = queries.values_map(conn, queries.value_fmt("dynasty" if lg["settings"].get("type") == 2 else "redraft",
                                                       2 if "SUPER_FLEX" in lg["roster_positions"] else 1)) if lg["huddle"]["mode"] == "live" else {}
    teams = [{"roster_id": r["roster_id"], "team_name": H.team_name(r), "you": bool(me and me["roster_id"] == r["roster_id"]),
              "players": sorted([{"id": p, "name": (info.get(p) or {}).get("full_name") or p, "pos": (info.get(p) or {}).get("pos"),
                                  "team": (info.get(p) or {}).get("team"), "ros": round(ros.get(p, 0), 1),
                                  "value": (vals.get(p) or {}).get("value")} for p in r["players"]], key=lambda x: -x["ros"])}
             for r in rosters]
    views = _txns_view(conn, lg, txns)
    mine_id = me and me["roster_id"]
    return {"league": _summary(lg), "me": mine_id, "teams": teams, "week": H.current_week(conn, lg),
            "deadline": lg["settings"]["trade_deadline"],
            "incoming": [t for t in views if t["status"] == "proposed" and len(t["rosters"]) > 1 and t["rosters"][1]["roster_id"] == mine_id],
            "outgoing": [t for t in views if t["status"] == "proposed" and t["rosters"][0]["roster_id"] == mine_id],
            "history": [t for t in views if t["status"] != "proposed"][:30]}


def player_status(conn, user, pid):
    """A player's situation in each of the user's hosted leagues (for player pages)."""
    out = []
    for item in H.my_leagues(conn, user):
        lg = item["league"]
        if lg["status"] not in ("in_season", "pre_draft", "drafting"):
            continue
        owner = H.owners(conn, lg["league_id"]).get(pid)
        me = item["roster"]
        if owner:
            r = H.get_roster(conn, lg["league_id"], owner)
            status = "yours" if me and owner == me["roster_id"] else "rostered"
            team = H.team_name(r)
        else:
            status = "waivers" if lg["status"] == "in_season" and H.on_waivers(conn, lg, pid) else "free_agent"
            team = None
        out.append({"league_id": lg["league_id"], "league": lg["name"], "status": status, "team_name": team,
                    "owner_roster": owner, "league_status": lg["status"], "my_roster": me and me["roster_id"],
                    "faab": lg["settings"]["waiver_type"] == 2})
    return out


# ---------------------------------------------------------------------- router
def route(conn, method, path, g, body, user):
    """Returns a response payload, or raises FileNotFoundError when the path isn't ours."""
    body = body or {}
    if path == "/api/me":
        leagues = []
        for item in H.my_leagues(conn, user):
            lg, r = item["league"], item["roster"]
            leagues.append({"id": lg["league_id"], "name": lg["name"], "season": int(lg["season"]), "mode": lg["huddle"]["mode"],
                            "status": lg["status"], "roster_id": r and r["roster_id"], "team_name": r and H.team_name(r),
                            "sf": "SUPER_FLEX" in lg["roster_positions"] or lg["roster_positions"].count("QB") > 1,
                            "type": "dynasty" if lg["settings"].get("type") == 2 else "redraft", "hosted": True,
                            "imported": bool(lg["huddle"].get("imported_from"))})
        return {"user": accounts.public(user), "accounts": accounts.any_users(conn), "leagues": leagues}
    if path.startswith("/api/v1/"):
        return sleeper_api(conn, path, user)
    if not path.startswith("/api/hl/"):
        raise FileNotFoundError(path)
    if method == "GET" and path == "/api/hl/presets":
        wi = Q.week_info(conn)
        return {"roster": H.ROSTER_PRESETS, "scoring": H.SCORING_PRESETS, "seasons": wi["seasons"], "season": wi["season"],
                "week": wi["upcoming"] or wi["week"], "eligible": {k: sorted(v) for k, v in H.SLOT_ELIGIBLE.items()}}
    user = _need_user(user)
    lid = g("id") or body.get("id")
    if method == "POST":
        if path == "/api/hl/create":
            return {"league": _summary(H.create_league(conn, user, body))}
        if path == "/api/hl/join":
            return {"league": _summary(H.join_league(conn, user, body.get("code"), body.get("team_name"), body.get("roster_id")))}
        if path == "/api/hl/import/preview":
            return hosted_import.preview(conn, body.get("league_id"), body.get("sleeper_username"))
        if path == "/api/hl/import":
            return {"league": _summary(hosted_import.import_league(conn, user, body))}
        lg = _league_for(conn, user, lid)
        rid = body.get("roster")
        acts = {
            "/api/hl/lineup": lambda: H.set_lineup(conn, lg, user, rid, body.get("starters") or []),
            "/api/hl/optimize": lambda: H.optimize(conn, lg, user, rid),
            "/api/hl/add": lambda: H.add_free_agent(conn, lg, user, rid, body.get("add"), body.get("drop")),
            "/api/hl/claim": lambda: H.claim(conn, lg, user, rid, body.get("add"), body.get("drop"), body.get("bid") or 0),
            "/api/hl/cancel": lambda: H.cancel_transaction(conn, lg, user, body.get("txn")),
            "/api/hl/drop": lambda: H.drop_player(conn, lg, user, rid, body.get("player")),
            "/api/hl/reserve": lambda: H.set_reserve(conn, lg, user, rid, body.get("player"), bool(body.get("on"))),
            "/api/hl/taxi": lambda: H.set_taxi(conn, lg, user, rid, body.get("player"), bool(body.get("on"))),
            "/api/hl/tournament": lambda: tournament.setup(conn, lg, user, body),
            "/api/hl/trade": lambda: H.propose_trade(conn, lg, user, rid, body.get("to_roster"), body.get("give") or [], body.get("get") or []),
            "/api/hl/trade/respond": lambda: H.respond_trade(conn, lg, user, body.get("txn"), body.get("action")),
            "/api/hl/draft/start": lambda: H.start_draft(conn, lg, user, body.get("randomize", True)),
            "/api/hl/draft/pick": lambda: H.make_pick(conn, lg, user, body.get("player"), auto=bool(body.get("auto"))),
            "/api/hl/draft/autopick": lambda: H.set_autopick(conn, lg, user, rid, bool(body.get("on"))),
            "/api/hl/settings": lambda: H.update_settings(conn, lg, user, body),
            "/api/hl/advance": lambda: H.advance_week(conn, lg, user),
            "/api/hl/waivers/process": lambda: H.process_waivers(conn, lg, user),
            "/api/hl/delete": lambda: H.delete_league(conn, lg, user),
        }
        if path == "/api/hl/renew":
            return {"league": _summary(H.renew_league(conn, lg, user, body))}
        if path not in acts:
            raise FileNotFoundError(path)
        res = acts[path]()
        return {"ok": True, "result": res if isinstance(res, dict) and "transaction_id" in res else None}
    if path == "/api/hl/player":
        return {"leagues": player_status(conn, user, g("player") or "")}
    if path == "/api/hl/invite":
        return H.invite_info(conn, user, g("code"))
    lg = _league_for(conn, user, lid)
    if path == "/api/hl/league":
        return league_home(conn, lg, user)
    if path == "/api/hl/team":
        return team_view(conn, lg, user, g("roster") or (H.roster_of(conn, lg, user) or {}).get("roster_id") or 1, g("week"))
    if path == "/api/hl/matchup":
        return matchup_view(conn, lg, user, g("week"), g("roster"))
    if path == "/api/hl/players":
        return players_view(conn, lg, user, g("pos"), g("q"), g("avail") or "available")
    if path == "/api/hl/draft":
        return draft_view(conn, lg, user)
    if path == "/api/hl/trades":
        return trades_view(conn, lg, user)
    if path == "/api/hl/tournament":
        return dict(tournament.view(conn, lg, user), league=_summary(lg))
    if path == "/api/hl/activity":
        return {"league": _summary(lg), "transactions": _txns_view(conn, lg, H.transactions(conn, lg["league_id"], limit=200))}
    raise FileNotFoundError(path)


def sleeper_api(conn, path, user):
    """Sleeper-compatible read API: the same paths and response shapes as https://api.sleeper.app/v1."""
    parts = path[len("/api/v1/"):].strip("/").split("/")
    if parts[:2] == ["state", "nfl"]:
        return Q.nfl_state(conn)
    user = _need_user(user)
    if parts[0] == "user" and len(parts) >= 5 and parts[2] == "leagues":
        if parts[1] not in (user["user_id"], user["username"]):
            raise AuthError("You can only list your own leagues.")
        return [H.league_view(x["league"]) for x in H.my_leagues(conn, user) if x["league"]["season"] == parts[4]]
    if parts[0] == "league" and len(parts) >= 2:
        lg = _league_for(conn, user, parts[1])
        if len(parts) == 2:
            return H.league_view(lg)
        what = parts[2]
        if what == "rosters":
            return H.rosters_view(conn, lg)
        if what == "users":
            return H.users_view(conn, lg)
        if what == "matchups" and len(parts) == 4:
            return [{k: v for k, v in m.items() if k != "projected"} for m in H.matchups(conn, lg, int(parts[3]))]
        if what == "transactions" and len(parts) == 4:
            return [t for t in H.transactions(conn, lg["league_id"], limit=1000) if t.get("leg") == int(parts[3])]
        if what == "traded_picks":
            return lg["huddle"].get("traded_picks") or []
        if what == "drafts":
            d = H.get_draft(conn, lg)
            return [d] if d else []
    if parts[0] == "draft" and len(parts) >= 2:
        r = conn.execute("SELECT data FROM hl_drafts WHERE draft_id=?", (parts[1],)).fetchone()
        if not r:
            raise LookupError("Draft not found")
        d = json.loads(r[0])
        _league_for(conn, user, d["league_id"])
        return H.draft_picks(conn, d["draft_id"]) if len(parts) == 3 and parts[2] == "picks" else d
    raise FileNotFoundError(path)
