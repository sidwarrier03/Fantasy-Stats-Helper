"""Bring a Sleeper league into Huddle.

Two ways:
  mirror    the league exactly as it stands: settings, teams, rosters, IR and taxi, records, waiver
            order and FAAB, this week's lineups, the schedule, past lineups, the playoff bracket and
            traded future picks. Play continues in Huddle from the current week.
  settings  only the settings (scoring, roster spots, playoffs, waivers...) and team names, for a
            fresh draft: a new season, or a replay of a past one.

Every Sleeper team becomes a seat its owner claims by joining with the invite code; until then
Huddle sets its lineups. Read-only: nothing is ever changed on Sleeper.
"""
import json
import secrets
import time

from . import hosted as H
from . import sleeper as S
from .net import get_json

API = "https://api.sleeper.app/v1"
IDP = {"DL", "LB", "DB", "IDP_FLEX", "DE", "DT", "CB", "S"}


def _get(path):
    return get_json(API + path, timeout=30)


def _fetch(league_id):
    lid = str(league_id or "").strip()
    if not lid.isdigit():
        raise H.GameError("Paste the Sleeper league ID: the long number in the league's web address (sleeper.com/leagues/<ID>).")
    sl = _get(f"/league/{lid}")
    if not sl:
        raise H.GameError("Sleeper doesn't have a league with that ID.")
    return sl, _get(f"/league/{lid}/users") or [], _get(f"/league/{lid}/rosters") or []


def _positions(sl):
    """Sleeper's roster spots in Huddle form, plus what had to be left out."""
    kept, dropped = [], []
    for x in sl.get("roster_positions") or []:
        (kept if x in H.SLOT_ELIGIBLE or x == "BN" else dropped).append(x)
    kept += ["IR"] * int((sl.get("settings") or {}).get("reserve_slots") or 0)
    return kept, dropped


def _names(users):
    return {u["user_id"]: {"display": u.get("display_name") or u.get("username") or "Sleeper user",
                           "team": (u.get("metadata") or {}).get("team_name")} for u in users}


def _can_mirror(conn, sl, rosters):
    from . import queries
    season, cur = int(sl["season"]), int(queries.week_info(conn)["season"] or 0)
    status = sl.get("status")
    has_players = any(r.get("players") for r in rosters)
    if season == cur and status in ("in_season", "post_season"):
        return True, None
    if status in ("pre_draft", "drafting") and season >= cur and has_players:
        return True, None  # e.g. a dynasty league waiting on its rookie draft
    if status == "complete" or season < cur:
        return False, f"This league's {season} season is over. Import its settings for a new season, or import next season's league once Sleeper creates it."
    return False, "The draft hasn't happened yet, so there are no rosters to bring over. Import the settings and draft in Huddle."


def preview(conn, league_id, sleeper_username=None):
    sl, users, rosters = _fetch(league_id)
    st = sl.get("settings") or {}
    names = _names(users)
    kept, dropped = _positions(sl)
    me = None
    if sleeper_username:
        try:
            u = S.user(conn, sleeper_username)
            me = next((r["roster_id"] for r in rosters if u and (r.get("owner_id") == u.get("user_id") or
                                                                 u.get("user_id") in (r.get("co_owners") or []))), None)
        except Exception:
            me = None
    ok, why = _can_mirror(conn, sl, rosters)
    warnings = []
    if dropped:
        warnings.append(f"Huddle doesn't track individual defensive players yet, so these lineup spots are left out: {', '.join(dropped)}.")
    if (st.get("playoff_round_type") or 0) != 0:
        warnings.append("Huddle plays every playoff round in a single week (two-week rounds become one week).")
    if st.get("type") == 1:
        warnings.append("Keeper settings aren't copied: Huddle treats the league as redraft when a new season starts.")
    if len(rosters) > 32:
        warnings.append("Huddle supports up to 32 teams.")
    seats = []
    for r in sorted(rosters, key=lambda x: x["roster_id"]):
        n = names.get(r.get("owner_id")) or {}
        s = r.get("settings") or {}
        seats.append({"roster_id": r["roster_id"], "team_name": n.get("team") or n.get("display") or f"Team {r['roster_id']}",
                      "owner": n.get("display") or "No owner", "players": len(r.get("players") or []),
                      "record": f"{s.get('wins', 0)}-{s.get('losses', 0)}" + (f"-{s['ties']}" if s.get("ties") else "")})
    return {"league_id": sl["league_id"], "name": sl.get("name"), "season": int(sl["season"]), "status": sl.get("status"),
            "teams": sl.get("total_rosters") or len(rosters),
            "type": {0: "Redraft", 1: "Keeper", 2: "Dynasty"}.get(st.get("type") or 0, "Redraft"),
            "scoring": {k: (sl.get("scoring_settings") or {}).get(k) for k in ("rec", "pass_td", "bonus_rec_te", "pass_int")},
            "roster_positions": kept, "dropped_positions": dropped,
            "playoffs": {"teams": st.get("playoff_teams"), "start": st.get("playoff_week_start"),
                         "reseed": st.get("playoff_seed_type") == 1},
            "waivers": {0: "Rolling", 1: "Reverse standings", 2: f"FAAB (${st.get('waiver_budget', 100)})"}.get(st.get("waiver_type") or 0),
            "median": bool(st.get("league_average_match")), "taxi": st.get("taxi_slots") or 0,
            "trade_deadline": st.get("trade_deadline"),
            "can_mirror": ok, "mirror_note": why, "mine": me, "seats": seats, "warnings": warnings}


def _settings(sl, positions, start, pws):
    st = sl.get("settings") or {}
    pt = int(st.get("playoff_teams") or 0)
    pt = max(2, min(pt or 2, sl.get("total_rosters") or 2))
    rounds = H.playoff_rounds(pt)
    pws = min(int(pws), 18 - rounds + 1)
    dl = int(st.get("trade_deadline") or 99)
    return {"num_teams": sl.get("total_rosters"), "playoff_teams": pt, "playoff_week_start": pws, "start_week": start,
            "trade_deadline": dl, "waiver_type": int(st.get("waiver_type") or 0) if int(st.get("waiver_type") or 0) in (0, 1, 2) else 0,
            "waiver_budget": int(st.get("waiver_budget") or 100), "type": 2 if st.get("type") == 2 else 0,
            "draft_rounds": sum(1 for x in positions if x != "IR"), "reserve_slots": positions.count("IR"),
            "playoff_seed_type": 1 if st.get("playoff_seed_type") == 1 else 0,
            "league_average_match": 1 if st.get("league_average_match") else 0,
            "taxi_slots": int(st.get("taxi_slots") or 0), "taxi_years": int(st.get("taxi_years") or 1),
            "rookie_rounds": int(st.get("draft_rounds") or 4) if st.get("type") == 2 else 4}


def _starters(sl, kept, starters):
    """Sleeper's lineup list lines up with its non-bench spots; keep only the spots Huddle has."""
    slots = [x for x in sl.get("roster_positions") or [] if x != "BN"]
    out = [p for slot, p in zip(slots, starters or []) if slot in H.SLOT_ELIGIBLE]
    n = len(H.starter_slots({"roster_positions": kept}))
    return (out + ["0"] * n)[:n]


def import_league(conn, user, p):
    if not user:
        raise H.GameError("Sign in to import a league.")
    sl, users, rosters = _fetch(p.get("league_id"))
    what = p.get("what") or "mirror"
    if len(rosters) < 2 or len(rosters) > 32:
        raise H.GameError("Huddle leagues need 2 to 32 teams.")
    kept, dropped = _positions(sl)
    if not H.starter_slots({"roster_positions": kept}):
        raise H.GameError("This league has no lineup spots Huddle can score.")
    mine = int(p["mine"]) if p.get("mine") else None
    if what == "mirror":
        ok, why = _can_mirror(conn, sl, rosters)
        if not ok:
            raise H.GameError(why)
        return _mirror(conn, user, sl, users, rosters, kept, mine)
    return _settings_only(conn, user, sl, users, rosters, kept, mine, p)


def _seat(r, names, kept, sl, user, mine, lid, with_players):
    n = names.get(r.get("owner_id")) or {}
    s = r.get("settings") or {}
    yours = mine is not None and r["roster_id"] == mine
    x = {"league_id": lid, "roster_id": r["roster_id"], "owner_id": user["user_id"] if yours else None, "co_owners": [],
         "cpu": False, "players": [str(q) for q in r.get("players") or []] if with_players else [],
         "reserve": [str(q) for q in r.get("reserve") or []] if with_players else [],
         "taxi": [str(q) for q in r.get("taxi") or []] if with_players else [],
         "starters": _starters(sl, kept, r.get("starters")) if with_players else ["0"] * len(H.starter_slots({"roster_positions": kept})),
         "metadata": {"team_name": (n.get("team") or n.get("display") or f"Team {r['roster_id']}")[:40],
                      "sleeper_owner": n.get("display"), "sleeper_owner_id": r.get("owner_id")},
         "settings": {"wins": 0, "losses": 0, "ties": 0, "fpts": 0, "fpts_decimal": 0, "fpts_against": 0,
                      "fpts_against_decimal": 0, "waiver_position": r["roster_id"], "waiver_budget_used": 0, "total_moves": 0}}
    if with_players:
        for k in x["settings"]:
            if s.get(k) is not None:
                x["settings"][k] = int(s[k])
    if not yours:
        x["unclaimed"] = True
    return x


def _mirror(conn, user, sl, users, rosters, kept, mine):
    from . import queries
    st = sl.get("settings") or {}
    names = _names(users)
    season = int(sl["season"])
    start = int(st.get("start_week") or 1)
    settings = _settings(sl, kept, start, st.get("playoff_week_start") or 15)
    lid, did = H._id("hl"), H._id("hd")
    pre = sl.get("status") in ("pre_draft", "drafting")
    lg = {"league_id": lid, "name": (sl.get("name") or "Sleeper league")[:60], "season": str(season), "sport": "nfl",
          "season_type": "regular", "status": "pre_draft" if pre else "in_season", "total_rosters": len(rosters),
          "roster_positions": kept, "scoring_settings": {k: float(v) for k, v in (sl.get("scoring_settings") or {}).items()
                                                         if isinstance(v, (int, float))},
          "draft_id": did, "avatar": None, "previous_league_id": None, "settings": settings,
          "huddle": {"mode": "live", "week": start, "invite_code": secrets.token_hex(3).upper(), "commissioner_id": user["user_id"],
                     "finalized_week": start - 1, "bracket": None, "champion": None,
                     "imported_from": {"league_id": sl["league_id"], "at": time.time(), "season": season},
                     "traded_picks": [{k: t.get(k) for k in ("season", "round", "roster_id", "owner_id", "previous_owner_id")}
                                      for t in (_get(f"/league/{sl['league_id']}/traded_picks") or [])]}}
    seats = [_seat(r, names, kept, sl, user, mine, lid, True) for r in rosters]
    # Weeks already in the books, from the records (a median game doubles the count).
    games = max((x["settings"]["wins"] + x["settings"]["losses"] + x["settings"]["ties"]) for x in seats)
    games //= 2 if settings["league_average_match"] else 1
    reg = H.reg_weeks(lg)
    done = min(start - 1 + games, reg[-1]) if not pre else start - 1
    wi = queries.week_info(conn)
    if not pre and wi["last_done"] and wi["last_done"] > done and wi["last_done"] >= reg[-1]:
        done = reg[-1]  # regular season over (Sleeper counts only regular-season games)
    lg["huddle"]["finalized_week"] = done
    drafts = _get(f"/league/{sl['league_id']}/drafts") or []
    dr = drafts[0] if drafts else {}
    with H.LOCK:
        H._save_league(conn, lg)
        for x in seats:
            H._save_roster(conn, x)
        # Draft: done already, or (offseason) the upcoming one with Sleeper's order.
        d = {"draft_id": did, "league_id": lid, "season": str(season), "type": "linear" if dr.get("type") == "linear" else "snake",
             "pool": "rookies" if pre and any(x["players"] for x in seats) else "all", "status": "pre_draft" if pre else "complete",
             "settings": {"rounds": int((dr.get("settings") or {}).get("rounds") or settings["rookie_rounds"]), "teams": len(rosters)},
             "slot_to_roster_id": {}, "order_set": False, "draft_order": {}, "start_time": None, "imported": not pre}
        if pre and dr.get("slot_to_roster_id"):
            d["slot_to_roster_id"] = {str(k): int(v) for k, v in dr["slot_to_roster_id"].items() if v}
            d["order_set"] = len(d["slot_to_roster_id"]) == len(rosters)
        H._save_draft(conn, d)
        if pre:
            H._make_schedule(conn, lg)
        else:
            _import_schedule(conn, lg, sl, kept, done)
            if done >= reg[-1] and H.playoff_weeks(lg):
                _import_bracket(conn, lg, sl)
        H._txn(conn, lg, "commissioner", "complete", {"roster_ids": [mine or 1], "adds": None, "drops": None,
                                                      "metadata": {"notes": f"League imported from Sleeper ({sl.get('name')})"}}, week=done + 1)
        H._save_league(conn, lg)
        conn.commit()
    return lg


def _import_schedule(conn, lg, sl, kept, done):
    """Regular-season matchups for every week, and the lineups teams actually used in finished weeks."""
    for w in H.reg_weeks(lg):
        ms = _get(f"/league/{sl['league_id']}/matchups/{w}") or []
        for m in ms:
            if m.get("matchup_id"):
                conn.execute("INSERT OR REPLACE INTO hl_schedule VALUES(?,?,?,?)", (lg["league_id"], w, m["roster_id"], m["matchup_id"]))
            if w <= done:
                conn.execute("INSERT OR REPLACE INTO hl_lineups VALUES(?,?,?,?)",
                             (lg["league_id"], m["roster_id"], w, json.dumps(_starters(sl, kept, m.get("starters")))))
    if not conn.execute("SELECT 1 FROM hl_schedule WHERE league_id=? LIMIT 1", (lg["league_id"],)).fetchone():
        H._make_schedule(conn, lg)


def _import_bracket(conn, lg, sl):
    """Playoffs already under way: the seeds, rounds played and this round's games, from Sleeper's bracket."""
    wb = _get(f"/league/{sl['league_id']}/winners_bracket") or []
    if not wb:
        H._seed_playoffs(conn, lg)
        return
    H._seed_playoffs(conn, lg)  # seeds from the standings and the bracket shape Huddle uses
    br = lg["huddle"]["bracket"]
    main = {}
    for g in wb:
        if g.get("p") in (None, 1) and g.get("t1") and g.get("t2"):
            main.setdefault(int(g["r"]), []).append(g)
    br["rounds"] = []
    pw = H.playoff_weeks(lg)
    conn.execute("DELETE FROM hl_schedule WHERE league_id=? AND week>=?", (lg["league_id"], pw[0]))
    if br.get("fixed"):
        size = 2 ** H.playoff_rounds(len(br["seeds"]))
        br["path"] = [br["seeds"][i - 1] if i <= len(br["seeds"]) else None for i in H._bracket_positions(size)]
    for r in sorted(main):
        if r - 1 >= len(pw):
            break
        playing = {t for g in main[r] for t in (g["t1"], g["t2"])}
        alive = set(br["path"]) - {None} if br.get("fixed") else set(br["seeds"]) if r == 1 else set(prev_alive)
        byes = [x for x in br["seeds"] if x in alive and x not in playing]
        rnd = {"week": pw[r - 1], "byes": byes, "games": [{"matchup_id": i + 1, "teams": [int(g["t1"]), int(g["t2"])],
                                                           "winner": int(g["w"]) if g.get("w") else None}
                                                          for i, g in enumerate(main[r])]}
        br["rounds"].append(rnd)
        for g in rnd["games"]:
            for rid in g["teams"]:
                conn.execute("INSERT OR REPLACE INTO hl_schedule VALUES(?,?,?,?)", (lg["league_id"], rnd["week"], rid, g["matchup_id"]))
        prev_alive = byes + [g["winner"] for g in rnd["games"] if g["winner"]]
        if any(g["winner"] is None for g in rnd["games"]):
            break  # this round is being played now
        lg["huddle"]["finalized_week"] = max(lg["huddle"]["finalized_week"], rnd["week"])
        if br.get("fixed"):
            won = set(prev_alive)
            path = br["path"]
            br["path"] = [next((x for x in (path[i], path[i + 1]) if x in won), None) for i in range(0, len(path), 2)]
        if len(prev_alive) == 1:
            lg["huddle"]["champion"] = prev_alive[0]
            lg["status"] = "complete"
    for rnd in br["rounds"]:
        for g in rnd["games"]:
            if g["winner"]:
                g["points"] = None  # scores fill in from Huddle's own box scores when shown


def _settings_only(conn, user, sl, users, rosters, kept, mine, p):
    st = sl.get("settings") or {}
    names = _names(users)
    mode = "replay" if p.get("mode") == "replay" else "live"
    params = {"name": p.get("name") or sl.get("name"), "mode": mode, "season": p.get("season"), "teams": len(rosters),
              "roster_positions": kept, "scoring_preset": "ppr",
              "scoring_overrides": {k: v for k, v in (sl.get("scoring_settings") or {}).items() if isinstance(v, (int, float))},
              "playoff_teams": max(2, min(int(st.get("playoff_teams") or 2), len(rosters))),
              "waiver_type": {2: "faab", 1: "reverse"}.get(st.get("waiver_type") or 0, "rolling"),
              "waiver_budget": st.get("waiver_budget") or 100, "type": "dynasty" if st.get("type") == 2 else "redraft",
              "playoff_seeding": "reseed" if st.get("playoff_seed_type") == 1 else "fixed",
              "median": bool(st.get("league_average_match")), "taxi_slots": st.get("taxi_slots") or 0,
              "rookie_rounds": st.get("draft_rounds") or 4}
    if mode == "replay" or int(st.get("start_week") or 1) > 1:
        params["start_week"] = 1
    if st.get("playoff_week_start"):
        params["playoff_week_start"] = st["playoff_week_start"]
    if st.get("trade_deadline") and int(st["trade_deadline"]) <= 18:
        params["trade_deadline"] = st["trade_deadline"]
    lg = H.create_league(conn, user, params)
    with H.LOCK:
        lg = H.get_league(conn, lg["league_id"])
        lg["huddle"]["imported_from"] = {"league_id": sl["league_id"], "at": time.time(), "season": int(sl["season"]),
                                         "settings_only": True}
        lg["settings"]["taxi_years"] = int(st.get("taxi_years") or 1)
        H._save_league(conn, lg)
        if len(rosters) == lg["total_rosters"]:
            for r in rosters:
                H._save_roster(conn, _seat(r, names, kept, sl, user, mine or rosters[0]["roster_id"], lg["league_id"], False))
        conn.commit()
    return lg
