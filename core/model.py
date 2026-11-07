"""Start/Sit model: a player's expected fantasy points for a week, plus boom/bust odds.

Prediction (fitted in PPR, converted to other scorings at the end):

    points = base × matchup^a × vegas^b × weather
    base   = b0 + b1·Sleeper projection + b2·last-3 average + b3·last-8 average
                + b4·expected points from usage over the last 3 games (targets, carries, red-zone looks, air yards)
    matchup = opponent's fantasy points allowed to the position over its last 12 games ÷ league average
    vegas   = team's implied points from the betting line ÷ league average (for defenses: the opponent's)
    weather = multipliers measured from past outdoor games: wind 15+ mph, rain or snow, 25°F or colder

The weights (b0..b4, a, b and the weather multipliers) are tuned per position by least squares on
every past week in the database. Every feature is computed point-in-time: a week's prediction only
uses games played before that week. The model is checked on a season it was not tuned on, against
Sleeper's projection alone and against Huddle's previous formula.

Boom/bust: how actual results scattered around predictions in the past (by position and prediction
size), stretched or squeezed by the player's own week-to-week volatility, gives each player a range of
outcomes. Boom = a top-6 QB/TE or top-12 RB/WR week; bust = outside the top 18 QB/TE or top 36 RB/WR.
"""
import json
import math
import statistics
import time
from collections import defaultdict, deque

from . import db, weather

POSITIONS = ["QB", "RB", "WR", "TE", "K", "DEF"]
XFP_COLS = {
    "QB": ["pass_att", "pass_rz_att", "rush_att", "rush_rz_att"],
    "RB": ["rush_att", "rush_rz_att", "rec_tgt", "rec_rz_tgt"],
    "WR": ["rec_tgt", "rec_rz_tgt", "rec_air_yd", "rush_att"],
    "TE": ["rec_tgt", "rec_rz_tgt", "rec_air_yd", "rush_att"],
}
STAT_COLS = sorted({c for v in XFP_COLS.values() for c in v})
BOOM_RANK = {"QB": 6, "RB": 12, "WR": 12, "TE": 6, "K": 3, "DEF": 3}
BUST_RANK = {"QB": 18, "RB": 36, "WR": 36, "TE": 18, "K": 12, "DEF": 12}
WEATHER = [("wind", "wind of 15+ mph"), ("precip", "rain or snow"), ("cold", "25°F or colder")]
# Chance a player with each Sleeper injury designation plays (expected points are multiplied by it).
P_PLAY = {"Questionable": 0.85, "Doubtful": 0.2, "Out": 0.0, "IR": 0.0, "PUP": 0.0, "Sus": 0.0, "NA": 0.0,
          "DNR": 0.0, "COV": 0.0}
NQ = 41          # points in each outcome distribution (every 2.5th percentile)
MIN_ROLE = 3.0   # ignore deep-bench player-weeks when tuning
VOL_PRIOR = 6    # games of prior weight on position-typical volatility
WX_PRIOR = 200   # player-games of prior weight pulling weather multipliers toward 1.0


def feats_for(pos, with_proj):
    usage = [] if pos in ("K", "DEF") else ["xfp3"]
    return (["proj"] if with_proj else []) + ["l3", "l8"] + usage


# ---------------------------------------------------------------------- small linear algebra
def lstsq(X, y, ridge=1e-3):
    """Least squares via the normal equations (tiny ridge for stability)."""
    k = len(X[0])
    A = [[ridge if i == j and i > 0 else 0.0 for j in range(k)] for i in range(k)]
    b = [0.0] * k
    for row, t in zip(X, y):
        for i in range(k):
            b[i] += row[i] * t
            ri = row[i]
            Ai = A[i]
            for j in range(k):
                Ai[j] += ri * row[j]
    for c in range(k):  # Gaussian elimination with partial pivoting
        p = max(range(c, k), key=lambda r: abs(A[r][c]))
        A[c], A[p], b[c], b[p] = A[p], A[c], b[p], b[c]
        if abs(A[c][c]) < 1e-12:
            continue
        for r in range(c + 1, k):
            f = A[r][c] / A[c][c]
            for j in range(c, k):
                A[r][j] -= f * A[c][j]
            b[r] -= f * b[c]
    x = [0.0] * k
    for i in range(k - 1, -1, -1):
        s = b[i] - sum(A[i][j] * x[j] for j in range(i + 1, k))
        x[i] = s / A[i][i] if abs(A[i][i]) > 1e-12 else 0.0
    return x


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


# ---------------------------------------------------------------------- data
def load(conn):
    cols = "season, week, player_id, pos, team, opp, pts_ppr, off_snp, tm_off_snp, " + ", ".join(STAT_COLS)
    games = [dict(r) for r in conn.execute(
        f"SELECT {cols} FROM stats WHERE gp > 0 AND pos IN ('QB','RB','WR','TE','K','DEF') ORDER BY season, week")]
    proj = {(r[0], r[1], r[2]): r[3] for r in conn.execute("SELECT season, week, player_id, pts_ppr FROM projections")}
    lines = {}
    for g in conn.execute("SELECT season, week, home, away, spread, total FROM game_info "
                          "WHERE total IS NOT NULL AND spread IS NOT NULL"):
        lines[(g[0], g[1], g[2])] = g[5] / 2 + g[4] / 2
        lines[(g[0], g[1], g[3])] = g[5] / 2 - g[4] / 2
    wx = {}
    for g in conn.execute("SELECT season, week, home, away, roof, temp, wind, precip, snow FROM game_weather"):
        f = weather.flags({"exposed": g["roof"] in ("outdoors", "open"), "source": "actual", "temp": g["temp"],
                           "wind": g["wind"], "rain": bool(g["precip"]), "snow": bool(g["snow"])})
        wx[(g["season"], g["week"], g["home"])] = wx[(g["season"], g["week"], g["away"])] = f
    avg_implied = _mean(list(lines.values())) or 22.0
    return {"games": games, "proj": proj, "lines": lines, "wx": wx, "avg_implied": avg_implied}


def fit_xfp(games, use):
    """Fantasy points expected from a game's opportunities, per position (linear fit)."""
    coef = {}
    for pos, cols in XFP_COLS.items():
        X, y = [], []
        for g in games:
            if g["pos"] == pos and use(g):
                X.append([1.0] + [float(g[c] or 0) for c in cols])
                y.append(g["pts_ppr"] or 0.0)
        coef[pos] = lstsq(X, y) if len(X) > 50 else None
    return coef


def xfp_of(g, coef):
    c = coef.get(g["pos"])
    if not c:
        return None
    return max(0.0, c[0] + sum(b * float(g[k] or 0) for b, k in zip(c[1:], XFP_COLS[g["pos"]])))


class State:
    """Everything known before a given week: each player's recent games and each defense's recent games."""

    def __init__(self, xcoef):
        self.xcoef = xcoef
        self.hist = defaultdict(lambda: deque(maxlen=16))      # pid -> (season, pts, xfp, snap, opportunities)
        self.allowed = defaultdict(lambda: deque(maxlen=12))   # (defense, pos) -> points allowed per game
        self.lg = defaultdict(lambda: [0.0, 0])                # pos -> [sum, n] of points allowed per team-game

    def add_week(self, rows):
        tot = defaultdict(float)
        for g in rows:
            snap = (g["off_snp"] / g["tm_off_snp"]) if g.get("tm_off_snp") and g.get("off_snp") is not None else None
            opps = float(g.get("rec_tgt") or 0) + float(g.get("rush_att") or 0)
            self.hist[g["player_id"]].append((g["season"], g["pts_ppr"] or 0.0, xfp_of(g, self.xcoef), snap, opps))
            if g["opp"]:
                tot[(g["opp"], g["pos"])] += g["pts_ppr"] or 0.0
        for (d, pos), v in tot.items():
            self.allowed[(d, pos)].append(v)
            self.lg[pos][0] += v
            self.lg[pos][1] += 1

    def features(self, pid, pos, team, opp, season, week, data, proj=None):
        h = self.hist.get(pid)
        if not h:
            return None
        pts = [x[1] for x in h]
        e = {"pid": pid, "pos": pos, "season": season, "week": week, "n": len(pts),
             "proj": proj, "l3": _mean(pts[-3:]), "l8": _mean(pts[-8:]),
             "xfp3": _mean([x[2] for x in list(h)[-3:]]),
             "ppg_season": _mean([x[1] for x in h if x[0] == season]),
             "snap3": _mean([x[3] for x in list(h)[-3:]]), "snap_prev": _mean([x[3] for x in list(h)[-8:-3]]),
             "opp3": _mean([x[4] for x in list(h)[-3:]]), "opp_prev": _mean([x[4] for x in list(h)[-8:-3]])}
        if e["xfp3"] is None and pos not in ("K", "DEF"):
            e["xfp3"] = e["l3"]
        mean = _mean(pts)
        e["cv"] = (statistics.pstdev(pts) / mean) if len(pts) >= 4 and mean and mean > 0 else None
        s, n = self.lg[pos]
        avg = s / n if n else None
        a = self.allowed.get((opp, pos)) if opp else None
        e["opp_ratio"] = (((sum(a) + 4 * avg) / (len(a) + 4)) / avg) if (a and avg) else 1.0
        e["opp_n"] = len(a) if a else 0
        line_team = opp if pos == "DEF" else team  # a defense benefits when its opponent is projected low
        implied = data["lines"].get((season, week, line_team))
        e["implied"] = implied
        e["itt_ratio"] = min(1.8, max(0.5, implied / data["avg_implied"])) if implied else None
        e["wx"] = data["wx"].get((season, week, team)) or {}
        return e


def walk(data, xcoef, until=None):
    """Point-in-time features for every past player-game. Returns (examples, state before `until`)."""
    weeks = defaultdict(list)
    for g in data["games"]:
        weeks[(g["season"], g["week"])].append(g)
    st = State(xcoef)
    examples = []
    for key in sorted(weeks):
        if until and key >= until:
            break
        s, w = key
        for g in weeks[key]:
            e = st.features(g["player_id"], g["pos"], g["team"], g["opp"], s, w, data, data["proj"].get((s, w, g["player_id"])))
            if e:
                e["actual"] = g["pts_ppr"] or 0.0
                examples.append(e)
        st.add_week(weeks[key])
    return examples, st


# ---------------------------------------------------------------------- fitting
def base_of(e, P):
    with_proj = e["proj"] is not None
    beta = P["beta_proj" if with_proj else "beta_noproj"]
    feats = feats_for(e["pos"], with_proj)
    return max(0.0, beta[0] + sum(b * (e[f] or 0.0) for b, f in zip(beta[1:], feats)))


def mults_of(e, P):
    m_opp = e["opp_ratio"] ** P["g_opp"]
    m_vegas = e["itt_ratio"] ** P["g_vegas"] if e.get("itt_ratio") else 1.0
    m_wx = 1.0
    for k, _ in WEATHER:
        if e["wx"].get(k):
            m_wx *= P["wx"][k]["mult"]
    return m_opp, m_vegas, m_wx


def predict_ex(e, P):
    b = base_of(e, P)
    m1, m2, m3 = mults_of(e, P)
    return b * m1 * m2 * m3


def thresholds(data, use):
    """Points needed for a boom / to avoid a bust, per position: the median over weeks of the Nth best score."""
    by = defaultdict(list)
    for g in data["games"]:
        if use(g):
            by[(g["season"], g["week"], g["pos"])].append(g["pts_ppr"] or 0.0)
    out = {}
    for pos in POSITIONS:
        booms, busts = [], []
        for (s, w, p), pts in by.items():
            if p != pos:
                continue
            pts.sort(reverse=True)
            if len(pts) >= BUST_RANK[pos]:
                booms.append(pts[BOOM_RANK[pos] - 1])
                busts.append(pts[BUST_RANK[pos] - 1])
        out[pos] = {"boom": round(statistics.median(booms), 1) if booms else None,
                    "bust": round(statistics.median(busts), 1) if busts else None}
    return out


def fit(data, use, note=lambda m: None):
    """Tune every position's weights on the player-games where use(example) is true."""
    xcoef = fit_xfp(data["games"], lambda g: use(g))
    examples, _ = walk(data, xcoef)
    params = {"xfp": xcoef, "pos": {}, "avg_implied": data["avg_implied"],
              "thresholds": thresholds(data, lambda g: use(g))}
    for pos in POSITIONS:
        rows = [e for e in examples if e["pos"] == pos and use(e) and max(e["proj"] or 0, e["l8"] or 0) >= MIN_ROLE]
        P = {"n": len(rows)}
        wp = [e for e in rows if e["proj"] is not None]
        fp, fn = feats_for(pos, True), feats_for(pos, False)
        P["beta_proj"] = lstsq([[1.0] + [e[f] or 0.0 for f in fp] for e in wp], [e["actual"] for e in wp]) if len(wp) > 50 else [0.0, 1.0] + [0.0] * (len(fp) - 1)
        P["beta_noproj"] = lstsq([[1.0] + [e[f] or 0.0 for f in fn] for e in rows], [e["actual"] for e in rows]) if len(rows) > 50 else [0.0, 0.5, 0.5] + [0.0] * (len(fn) - 2)
        P["n_proj"] = len(wp)
        P["g_opp"], P["g_vegas"] = 0.0, 0.0
        P["wx"] = {k: {"mult": 1.0, "n": 0, "raw": None} for k, _ in WEATHER}
        bases = [base_of(e, P) for e in rows]

        def sse(g1, g2):
            t = 0.0
            for e, b in zip(rows, bases):
                p = b * (e["opp_ratio"] ** g1) * ((e["itt_ratio"] ** g2) if e.get("itt_ratio") else 1.0)
                t += (e["actual"] - p) ** 2
            return t
        grid1 = [i / 10 for i in range(0, 16)]
        grid2 = [i / 10 for i in range(-15, 21)]
        g1 = min(grid1, key=lambda g: sse(g, 0.0))
        g2 = min(grid2, key=lambda g: sse(g1, g))
        g1 = min(grid1, key=lambda g: sse(g, g2))
        P["g_opp"], P["g_vegas"] = g1, g2

        # Weather: how players did vs prediction in exposed games with each condition (shrunk toward 1.0).
        for k, _ in WEATHER:
            sub = [e for e in rows if e["wx"].get(k)]
            if not sub:
                continue
            act = sum(e["actual"] for e in sub)
            pred = sum(predict_ex(e, P) for e in sub)
            raw = act / pred if pred > 0 else 1.0
            n = len(sub)
            P["wx"][k] = {"mult": round(min(1.2, max(0.75, 1 + (raw - 1) * n / (n + WX_PRIOR))), 3),
                          "n": n, "raw": round(raw, 3)}

        # Outcome distributions: actual ÷ predicted, in three bands of prediction size.
        pairs = sorted([(predict_ex(e, P), e) for e in rows], key=lambda x: x[0])
        pairs = [(p, e) for p, e in pairs if p >= 2]
        bands = []
        if len(pairs) >= 90:
            for i in range(3):
                chunk = pairs[i * len(pairs) // 3:(i + 1) * len(pairs) // 3]
                ratios = sorted(e["actual"] / p for p, e in chunk)
                qs = [ratios[min(len(ratios) - 1, int(round(j / (NQ - 1) * (len(ratios) - 1))))] for j in range(NQ)]
                bands.append({"upto": round(chunk[-1][0], 2) if i < 2 else 1e9, "q": [round(q, 3) for q in qs]})
        P["bands"] = bands
        cvs = [e["cv"] for e in rows if e["cv"] is not None]
        P["cv_ref"] = round(statistics.median(cvs), 3) if cvs else 0.5
        params["pos"][pos] = P
        note(f"Tuned {pos}: {len(rows)} player-games")
    return params, examples


# ---------------------------------------------------------------------- distributions
def outcomes(pred, pos, cv, n_games, P):
    """Possible results (PPR) at NQ evenly spaced percentiles, given the player plays."""
    bands = P.get("bands") or []
    if not bands:
        return [pred * (0.4 + 1.2 * j / (NQ - 1)) for j in range(NQ)]
    band = next((b for b in bands if pred <= b["upto"]), bands[-1])
    ref = P.get("cv_ref") or 0.5
    cv_s = ((cv or ref) * n_games + ref * VOL_PRIOR) / (n_games + VOL_PRIOR)
    vol = min(1.6, max(0.6, cv_s / ref))
    return [max(0.0, pred * (1 + (q - 1) * vol)) for q in band["q"]]


def prob_at_least(outs, t):
    """P(result >= t) from evenly spaced percentile points (linear interpolation)."""
    if t is None:
        return None
    if t <= outs[0]:
        return 1.0
    if t > outs[-1]:
        return 0.0
    for j in range(1, len(outs)):
        if outs[j] >= t:
            lo, hi = outs[j - 1], outs[j]
            frac = (t - lo) / (hi - lo) if hi > lo else 1.0
            cdf = (j - 1 + frac) / (len(outs) - 1)
            return 1.0 - cdf
    return 0.0


def quantile(outs, q, p_play=1.0):
    """q-th quantile of the result, counting the chance he doesn't play (scores 0)."""
    miss = 1.0 - p_play
    if q <= miss:
        return 0.0
    qq = (q - miss) / p_play
    x = qq * (len(outs) - 1)
    i = int(x)
    if i >= len(outs) - 1:
        return outs[-1]
    return outs[i] + (outs[i + 1] - outs[i]) * (x - i)


# ---------------------------------------------------------------------- evaluation
def evaluate(examples, params, use):
    """Accuracy on player-games the model was not tuned on, vs Sleeper's projection and the old formula."""
    rows = [e for e in examples if use(e) and e["proj"] is not None and e["proj"] >= 3]
    if not rows:
        return None
    for e in rows:
        P = params["pos"][e["pos"]]
        e["_new"] = predict_ex(e, P)
        old = 0.6 * e["proj"] + 0.25 * (e["l3"] or e["proj"]) + 0.15 * (e["ppg_season"] or e["l8"] or e["proj"])
        e["_old"] = old * (1 + 0.16 * (e["opp_ratio"] - 1))
    mae = lambda k: round(sum(abs(e["actual"] - e[k]) for e in rows) / len(rows), 3)
    out = {"n": len(rows), "mae": {"sleeper": mae("proj"), "old": mae("_old"), "huddle": mae("_new")}}
    groups = defaultdict(list)
    for e in rows:
        if e["proj"] >= 5:
            groups[(e["season"], e["week"], e["pos"])].append(e)
    acc = {k: [0, 0] for k in ("proj", "_old", "_new")}
    close = {k: [0, 0] for k in ("proj", "_old", "_new")}
    for grp in groups.values():
        for i in range(len(grp)):
            for j in range(i + 1, len(grp)):
                a, b = grp[i], grp[j]
                if a["actual"] == b["actual"]:
                    continue
                truth = a["actual"] > b["actual"]
                is_close = abs(a["proj"] - b["proj"]) <= 2.5
                for k in acc:
                    if a[k] == b[k]:
                        continue
                    hit = (a[k] > b[k]) == truth
                    acc[k][0] += hit
                    acc[k][1] += 1
                    if is_close:
                        close[k][0] += hit
                        close[k][1] += 1
    name = {"proj": "sleeper", "_old": "old", "_new": "huddle"}
    out["pairs"] = {name[k]: round(v[0] / v[1], 4) for k, v in acc.items() if v[1]}
    out["close_pairs"] = {name[k]: round(v[0] / v[1], 4) for k, v in close.items() if v[1]}
    out["n_pairs"] = acc["_new"][1]
    out["n_close"] = close["_new"][1]
    # Boom/bust calibration.
    th = params["thresholds"]
    buckets = defaultdict(lambda: [0.0, 0, 0])
    brier, brier_base, n = 0.0, 0.0, 0
    base_rate = defaultdict(lambda: [0, 0])
    for e in rows:
        t = th[e["pos"]]["boom"]
        if t is None:
            continue
        base_rate[e["pos"]][0] += e["actual"] >= t
        base_rate[e["pos"]][1] += 1
    for e in rows:
        t = th[e["pos"]]["boom"]
        if t is None:
            continue
        P = params["pos"][e["pos"]]
        p = prob_at_least(outcomes(e["_new"], e["pos"], e["cv"], e["n"], P), t)
        hit = 1 if e["actual"] >= t else 0
        b = min(9, int(p * 10))
        buckets[b][0] += p
        buckets[b][1] += hit
        buckets[b][2] += 1
        br = base_rate[e["pos"]][0] / base_rate[e["pos"]][1]
        brier += (p - hit) ** 2
        brier_base += (br - hit) ** 2
        n += 1
    out["boom_calibration"] = [{"bucket": f"{b * 10}-{b * 10 + 10}%", "predicted": round(v[0] / v[2], 3),
                                "actual": round(v[1] / v[2], 3), "n": v[2]} for b, v in sorted(buckets.items()) if v[2] >= 20]
    out["boom_brier"] = {"huddle": round(brier / n, 4), "base_rate": round(brier_base / n, 4)} if n else None
    return out


# ---------------------------------------------------------------------- prediction for an upcoming week
def predict_week(conn, season, week, pids, data, st, params, schedule=None):
    """pid -> PPR prediction with its parts, weather, Vegas and outcome distribution (given he plays).

    schedule: team -> opponent for this week (from Sleeper). Teams missing from it are on bye and are skipped.
    """
    conds = weather.conditions(conn, season, week)
    marks = ",".join("?" * len(pids))
    players = {r["player_id"]: dict(r) for r in conn.execute(
        f"SELECT player_id, pos, team, injury_status FROM players WHERE player_id IN ({marks})", pids)} if pids else {}
    proj = {r[0]: r[1] for r in conn.execute("SELECT player_id, pts_ppr FROM projections WHERE season=? AND week=?",
                                             (season, week))}
    out = {}
    for pid in pids:
        p = players.get(pid)
        if not p or p["pos"] not in params["pos"]:
            continue
        pos, team = p["pos"], p["team"]
        P = params["pos"][pos]
        if schedule is not None and team not in schedule:
            continue  # bye week
        cond = conds.get(team) or {}
        opp = cond.get("opp") or (schedule or {}).get(team)
        e = st.features(pid, pos, team, opp, season, week, data, proj.get(pid))
        if e is None:  # no NFL games yet (e.g. a rookie's debut): lean on the projection alone
            if proj.get(pid) is None:
                continue
            e = {"pid": pid, "pos": pos, "n": 0, "proj": proj[pid], "l3": proj[pid], "l8": proj[pid],
                 "xfp3": proj[pid], "cv": None, "opp_ratio": 1.0, "opp_n": 0, "snap3": None, "snap_prev": None,
                 "opp3": None, "opp_prev": None, "ppg_season": None, "implied": None, "itt_ratio": None}
        # Upcoming games: use this week's forecast and line rather than history.
        e["wx"] = weather.flags(cond)
        implied = (conds.get(opp) or {}).get("implied") if pos == "DEF" else cond.get("implied")
        if implied:
            e["implied"] = implied
            e["itt_ratio"] = min(1.8, max(0.5, implied / params["avg_implied"]))
        base = base_of(e, P)
        m_opp, m_vegas, m_wx = mults_of(e, P)
        pred = base * m_opp * m_vegas * m_wx
        outs = outcomes(pred, pos, e["cv"], e["n"], P)
        th = params["thresholds"].get(pos) or {}
        out[pid] = {"pred": pred, "base": base, "m_opp": m_opp, "m_vegas": m_vegas, "m_wx": m_wx, "outs": outs,
                    "boom": prob_at_least(outs, th.get("boom")),
                    "bust": (1 - prob_at_least(outs, th.get("bust"))) if th.get("bust") is not None else None,
                    "features": e, "cond": cond, "implied": e.get("implied"), "no_history": e["n"] == 0}
    return out


# ---------------------------------------------------------------------- orchestration
def data_key(conn):
    q = lambda sql: conn.execute(sql).fetchone()[0]
    return f"{q('SELECT COUNT(*) FROM stats')}:{q('SELECT COUNT(*) FROM projections')}:" \
           f"{q('SELECT COUNT(*) FROM game_weather')}:{q('SELECT COUNT(*) FROM game_info WHERE total IS NOT NULL')}:" \
           f"{q('SELECT MAX(season * 100 + week) FROM stats')}"


def maybe_fit(conn, note=lambda m: None, force=False):
    """Re-tune when new games, projections, weather or lines have arrived."""
    key = data_key(conn)
    if not force and db.meta_get(conn, "model:key") == key and db.meta_get(conn, "model:params"):
        return False
    t0 = time.time()
    note("Tuning the Start/Sit model on past weeks")
    data = load(conn)
    seasons = sorted({g["season"] for g in data["games"]})
    if not seasons:
        return False
    # Honest check: tune without the latest season, test on it (or on the last 4 weeks if only one season).
    if len(seasons) >= 2:
        test_season = seasons[-1]
        train_use = lambda r: r["season"] < test_season
        test_use = lambda r: r["season"] == test_season
        holdout = f"{test_season} season (tuned on {seasons[0]}–{seasons[-2]})"
    else:
        last_w = max(g["week"] for g in data["games"])
        train_use = lambda r: r["week"] <= last_w - 4
        test_use = lambda r: r["week"] > last_w - 4
        holdout = f"weeks {last_w - 3}–{last_w}"
    p_train, ex = fit(data, train_use)
    metrics = evaluate(ex, p_train, test_use) or {}
    metrics["holdout"] = holdout
    params, _ = fit(data, lambda r: True, note)
    params["metrics"] = metrics
    params["fitted_at"] = time.time()
    params["seasons"] = seasons
    params["fit_seconds"] = round(time.time() - t0, 1)
    db.meta_set(conn, "model:params", params)
    db.meta_set(conn, "model:key", key)
    conn.commit()
    note(f"Start/Sit model tuned in {params['fit_seconds']}s")
    return True


def get_params(conn):
    p = db.meta_get(conn, "model:params")
    if not p:
        return None
    for pos, P in p["pos"].items():  # JSON round-trip keeps everything but the tuple-ness
        P.setdefault("bands", [])
    return p
