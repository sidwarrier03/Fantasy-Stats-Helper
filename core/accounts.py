"""User accounts for Huddle-hosted leagues: sign up, log in, sessions.

Passwords are stored as salted PBKDF2-SHA256 hashes. Sessions are random tokens kept in an
HttpOnly cookie. The first account created becomes the admin (the person running Huddle).
"""
import hashlib
import hmac
import re
import secrets
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  user_id TEXT PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE, display_name TEXT,
  pw_hash TEXT, salt TEXT, is_admin INTEGER DEFAULT 0, created REAL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id TEXT, created REAL, expires REAL);
"""
ITERATIONS = 200_000
SESSION_DAYS = 30
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")


def ensure_schema(conn):
    conn.executescript(SCHEMA)


def _hash(password, salt_hex):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), ITERATIONS).hex()


def public(u):
    return u and {"user_id": u["user_id"], "username": u["username"], "display_name": u["display_name"],
                  "is_admin": bool(u["is_admin"])}


def any_users(conn):
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def get_user(conn, user_id):
    r = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
    return dict(r) if r else None


def signup(conn, username, password, display_name=None):
    username = (username or "").strip()
    if not USERNAME_RE.match(username):
        raise ValueError("Usernames are 3–20 letters, numbers or underscores.")
    if len(password or "") < 6:
        raise ValueError("Use a password of at least 6 characters.")
    if conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        raise ValueError("That username is taken.")
    salt = secrets.token_hex(16)
    uid = "u" + secrets.token_hex(6)
    first = not any_users(conn)
    conn.execute("INSERT INTO users VALUES(?,?,?,?,?,?,?)",
                 (uid, username, (display_name or username).strip()[:40], _hash(password, salt), salt, int(first), time.time()))
    conn.commit()
    return get_user(conn, uid)


def login(conn, username, password):
    r = conn.execute("SELECT * FROM users WHERE username=?", ((username or "").strip(),)).fetchone()
    if not r or not hmac.compare_digest(r["pw_hash"], _hash(password or "", r["salt"])):
        raise ValueError("Wrong username or password.")
    token = secrets.token_urlsafe(32)
    now = time.time()
    conn.execute("INSERT INTO sessions VALUES(?,?,?,?)", (token, r["user_id"], now, now + SESSION_DAYS * 86400))
    conn.execute("DELETE FROM sessions WHERE expires < ?", (now,))
    conn.commit()
    return token, dict(r)


def user_for_token(conn, token):
    if not token:
        return None
    r = conn.execute("SELECT u.* FROM sessions s JOIN users u USING(user_id) WHERE s.token=? AND s.expires > ?",
                     (token, time.time())).fetchone()
    return dict(r) if r else None


def logout(conn, token):
    conn.execute("DELETE FROM sessions WHERE token=?", (token,))
    conn.commit()
