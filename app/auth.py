"""Optional password for the web page.

With no password set the web page is open, as before. Once one is set, the page and everything under /ui needs a
signed-in browser (remembered for 30 days). The REST API and the Claude connector keep using their own tokens.

Only a salted scrypt hash of the password and SHA-256 hashes of session tokens are stored.
Forgotten password: run `python -m app.auth reset` in the container console.
"""
import hashlib
import hmac
import os
import secrets
import sys
import threading
import time

from flask import Blueprint, jsonify, request

from . import db as dbmod
from .db import get_db

bp = Blueprint("auth", __name__)
COOKIE = "tasker_session"
KEEP = 30 * 24 * 3600
MIN_LENGTH = 8
MAX_FAILS, WINDOW = 5, 15 * 60
_fails = {}
_lock = threading.Lock()


def _scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1)


def _stored(db):
    row = db.execute("SELECT password_hash FROM web_auth WHERE id=1").fetchone()
    return row[0] if row else None


def password_set(db):
    return _stored(db) is not None


def _correct(db, password):
    stored = _stored(db)
    if not stored or not isinstance(password, str):
        return False
    salt, digest = stored.split(":")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), digest)


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def signed_in(db):
    token = request.cookies.get(COOKIE, "")
    if not token:
        return False
    return db.execute("SELECT 1 FROM web_sessions WHERE token_hash=? AND expires_at>?",
                      (_digest(token), int(time.time()))).fetchone() is not None


def allowed(db):
    return not password_set(db) or signed_in(db)


def _throttled():
    with _lock:
        recent = [t for t in _fails.get(request.remote_addr, []) if time.time() - t < WINDOW]
        _fails[request.remote_addr] = recent
        return len(recent) >= MAX_FAILS


def _failed():
    with _lock:
        _fails.setdefault(request.remote_addr, []).append(time.time())


def _start_session(db, response):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.execute("DELETE FROM web_sessions WHERE expires_at<=?", (now,))
    db.execute("INSERT INTO web_sessions(token_hash, expires_at) VALUES (?,?)", (_digest(token), now + KEEP))
    db.commit()
    response.set_cookie(COOKIE, token, max_age=KEEP, httponly=True, samesite="Lax", secure=request.is_secure)
    return response


def _error(status, message):
    return jsonify(error="auth", message=message), status


def _data():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@bp.before_request
def guard():
    if request.method == "POST" and request.headers.get("X-Requested-With") != "tracker":
        return _error(403, "Missing X-Requested-With header")


@bp.get("/status")
def status():
    db = get_db()
    return jsonify(password_set=password_set(db), signed_in=signed_in(db))


@bp.post("/login")
def login():
    if _throttled():
        return _error(429, "Too many wrong passwords. Wait 15 minutes and try again.")
    db = get_db()
    if not _correct(db, _data().get("password")):
        _failed()
        return _error(401, "Wrong password")
    with _lock:
        _fails.pop(request.remote_addr, None)
    return _start_session(db, jsonify(ok=True))


@bp.post("/logout")
def logout():
    db = get_db()
    db.execute("DELETE FROM web_sessions WHERE token_hash=?", (_digest(request.cookies.get(COOKIE, "")),))
    db.commit()
    response = jsonify(ok=True)
    response.delete_cookie(COOKIE)
    return response


@bp.post("/password")
def set_password():
    """Set, change or (with an empty new password) remove it. Changing signs every other browser out."""
    db = get_db()
    data = _data()
    if password_set(db):
        if not signed_in(db):
            return _error(401, "Sign in first")
        if _throttled():
            return _error(429, "Too many wrong passwords. Wait 15 minutes and try again.")
        if not _correct(db, data.get("current")):
            _failed()
            return _error(403, "The current password is wrong")
    new = data.get("new")
    if not isinstance(new, str) or (new and not MIN_LENGTH <= len(new) <= 200):
        return _error(422, f"Use at least {MIN_LENGTH} characters")
    db.execute("DELETE FROM web_sessions")
    if not new:
        db.execute("DELETE FROM web_auth")
        db.commit()
        return jsonify(ok=True)
    salt = os.urandom(16)
    db.execute("INSERT INTO web_auth(id, password_hash) VALUES (1,?) ON CONFLICT(id) DO UPDATE SET password_hash=excluded.password_hash",
               (salt.hex() + ":" + _scrypt(new, salt).hex(),))
    db.commit()
    return _start_session(db, jsonify(ok=True))


def reset(path):
    conn = dbmod.connect(path)
    dbmod.migrate(conn)
    conn.execute("DELETE FROM web_auth")
    conn.execute("DELETE FROM web_sessions")
    conn.commit()
    conn.close()


if __name__ == "__main__":
    if sys.argv[1:] != ["reset"]:
        sys.exit("Usage: python -m app.auth reset")
    reset(os.path.join(os.environ.get("DATA_DIR", "/data"), "tracker.db"))
    print("Password removed and everyone signed out. Set a new one in Settings.")
