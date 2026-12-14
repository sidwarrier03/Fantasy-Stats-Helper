"""HTTP server: JSON API under /api/*, static UI from web/."""
import gzip
import ipaddress
import json
import mimetypes
import os
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import db, edition, queries as q

COOKIE = "huddle_session"


def _is_loopback(addr):
    try:
        ip = ipaddress.ip_address(str(addr).split("%")[0])
    except ValueError:
        return False
    return ip.is_loopback or bool(getattr(ip, "ipv4_mapped", None) and ip.ipv4_mapped.is_loopback)

WEB = os.path.join(db.ROOT, "web")


class App:
    def __init__(self, db_path, updater, scheduler):
        self.db_path = db_path
        self.updater = updater
        self.scheduler = scheduler
        self.local = threading.local()
        self.httpd = None  # set once the server is created, so the app can shut itself down

    def conn(self):
        c = getattr(self.local, "conn", None)
        if c is None:
            c = self.local.conn = db.connect(self.db_path)
        return c

    def route(self, method, path, params, body, user=None, token=None, local=True):
        """Returns a payload, or (payload, extra_headers). `local` is True when the request comes from this computer."""
        conn = self.conn()
        g = lambda k, d=None: params.get(k, [d])[0]
        scoring = g("scoring", "ppr")
        fmt = g("fmt", "dynasty")
        qb = g("qb", "1")

        if not edition.LEAGUES:  # Huddle Stats: no accounts or hosted leagues
            if path == "/api/me":
                return {"user": None, "accounts": False, "leagues": [], "edition": "stats"}
            if path.startswith(("/api/auth/", "/api/hl/", "/api/v1/")):
                raise FileNotFoundError(path)
            accounts = None
        else:
            from . import accounts, hosted_api

        # Accounts (needed for Huddle-hosted leagues).
        if path == "/api/auth/signup" and method == "POST":
            if not local and not accounts.any_users(conn):
                raise PermissionError("Create the first account (Huddle's admin) on the computer running Huddle, then sign up here.")
            accounts.signup(conn, body.get("username"), body.get("password"), body.get("display_name"))
            path = "/api/auth/login"
        if path == "/api/auth/login" and method == "POST":
            tok, u = accounts.login(conn, body.get("username"), body.get("password"))
            return {"user": accounts.public(u)}, {"Set-Cookie": f"{COOKIE}={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age={accounts.SESSION_DAYS * 86400}"}
        if path == "/api/auth/logout" and method == "POST":
            accounts.logout(conn, token)
            return {"ok": True}, {"Set-Cookie": f"{COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"}
        if path == "/api/me" or path.startswith("/api/hl/") or path.startswith("/api/v1/"):
            res = hosted_api.route(conn, method, path, g, body, user)
            return dict(res, edition="leagues") if path == "/api/me" else res

        # Once anyone has an account, only the admin (the first account) can update, quit or query the database.
        # Before any accounts exist, only this computer can (Huddle may be shared on the network for a league).
        if path in ("/api/update", "/api/quit", "/api/sql"):
            if accounts and accounts.any_users(conn):
                if not (user and user["is_admin"]):
                    raise PermissionError("Only Huddle's admin account (the first one created) can do that. Sign in as the admin.")
            elif not local:
                raise PermissionError("Only the computer running Huddle can do that.")

        if path == "/api/status":
            ticker = getattr(self, "ticker", None)
            return dict(q.status(conn, self.updater.status, ticker.status if ticker else None), edition=edition.key(), app_name=edition.name())
        if path == "/api/update" and method == "POST":
            self.scheduler.trigger(force=(body or {}).get("force", False))
            return {"ok": True}
        if path == "/api/quit" and method == "POST":
            if self.httpd:  # shut down after this response has been sent
                threading.Timer(0.3, self.httpd.shutdown).start()
            return {"ok": True}
        if path == "/api/dashboard":
            return q.dashboard(conn, scoring, fmt, qb)
        if path == "/api/index":
            return q.player_index(conn)
        if path == "/api/stats":
            wi = q.week_info(conn)
            num = lambda k: int(g(k)) if (g(k) or "").isdigit() else None
            return q.stats_table(conn, int(g("season", wi["stats_season"])), scoring, qb, num("from"), num("to"), g("opp") or None)
        if path == "/api/defense":
            return q.defense_games(conn, g("team", ""), g("pos", "WR"), scoring, g("season"))
        if path == "/api/player":
            res = q.player_detail(conn, g("id", ""), scoring, qb)
            if res is None:
                raise LookupError("Player not found")
            return res
        if path == "/api/rankings":
            return q.rankings(conn, fmt, qb, scoring)
        if path == "/api/sos":
            return q.sos(conn, scoring)
        if path == "/api/teams":
            return q.team_tiers(conn, g("season"), g("last"))
        if path == "/api/startsit":
            ids = [i for i in (g("ids", "") or "").split(",") if i]
            return q.start_sit(conn, ids, scoring, g("week"), g("strategy", "balanced"))
        if path == "/api/startsit/team":
            res = q.team_lineup(conn, g("league", ""), g("owner"), g("username"), g("roster"), g("week"), g("strategy", "balanced"))
            if res is None:
                raise LookupError("Couldn't load that league from Sleeper")
            return res
        if path == "/api/model":
            return q.model_info(conn)
        if path == "/api/waivers":
            return q.waivers(conn, scoring, fmt, qb, g("league"))
        if path == "/api/sleeper/leagues":
            res = q.user_leagues(conn, g("username", ""))
            if res is None:
                raise LookupError("No Sleeper user with that username")
            return res
        if path == "/api/league":
            res = q.league_detail(conn, g("id", ""), g("fmt"), g("scoring"))
            if res is None:
                raise LookupError("League not found")
            return res
        if path == "/api/portfolio":
            res = q.portfolio(conn, g("username", ""))
            if res is None:
                raise LookupError("No Sleeper user with that username")
            return res
        if path == "/api/schema":
            return q.schema(conn)
        if path == "/api/sql" and method == "POST":
            return q.run_sql(self.db_path, (body or {}).get("query", ""))
        raise FileNotFoundError(path)


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Huddle/1.0"

        def log_message(self, fmt, *args):  # quiet access log
            pass

        def _send(self, code, payload, ctype="application/json; charset=utf-8", cache=False, headers=None):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, separators=(",", ":")).encode()
            gz = "gzip" in (self.headers.get("Accept-Encoding") or "") and len(data) > 1400
            if gz:
                data = gzip.compress(data, 5)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=300" if cache else "no-store")
            if gz:
                self.send_header("Content-Encoding", "gzip")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _handle(self, method):
            url = urllib.parse.urlparse(self.path)
            if url.path.startswith("/api/"):
                body = None
                if method == "POST":
                    # Every change must come from Huddle's own pages: they send this header, and a form
                    # on another website can't, which blocks cross-site request forgery.
                    if self.headers.get("X-Huddle") != "1":
                        self._send(403, {"error": "Missing X-Huddle header."})
                        return
                    n = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                token = None
                for part in (self.headers.get("Cookie") or "").split(";"):
                    k, _, v = part.strip().partition("=")
                    if k == COOKIE:
                        token = v
                try:
                    user = None
                    if token and edition.LEAGUES:
                        from . import accounts
                        user = accounts.user_for_token(app.conn(), token)
                    local = _is_loopback(self.client_address[0])
                    res = app.route(method, url.path, urllib.parse.parse_qs(url.query), body, user, token, local)
                    if isinstance(res, tuple):
                        self._send(200, res[0], headers=res[1])
                    else:
                        self._send(200, res)
                except FileNotFoundError:
                    self._send(404, {"error": "Unknown endpoint"})
                except PermissionError as e:  # AuthError (sign in first) is a PermissionError too
                    self._send(401 if type(e).__name__ == "AuthError" else 403, {"error": str(e)})
                except LookupError as e:
                    self._send(404, {"error": str(e)})
                except ValueError as e:
                    self._send(400, {"error": str(e)})
                except Exception as e:
                    traceback.print_exc()
                    self._send(500, {"error": f"{type(e).__name__}: {e}"})
                return
            self._static(url.path)

        def _static(self, path):
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            full = os.path.normpath(os.path.join(WEB, rel))
            if not full.startswith(WEB) or not os.path.isfile(full):
                full = os.path.join(WEB, "index.html")
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            with open(full, "rb") as f:
                self._send(200, f.read(), ctype)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

    return Handler


def serve(app, host, port):
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    return httpd
