"""Is there a newer build on GitHub than the one running? Same idea as Prex.

The Dockerfile records when the image was built (/srv/built_at) and its version (/srv/version). GitHub says when
main last changed. Nothing here changes anything except apply(), which asks Watchtower to pull the new image now.
"""
import os
import threading
import time
from datetime import datetime

import requests

BUILT_AT_FILE = os.environ.get("BUILT_AT_FILE", "/srv/built_at")
VERSION_FILE = os.environ.get("VERSION_FILE", "/srv/version")
REPO = os.environ.get("UPDATE_REPO", "ryane2812/project-tracker")
TTL = 600
_cache = {"at": 0.0, "data": None}


def version():
    try:
        p = open(VERSION_FILE).read().strip().split("|")
        return {"version": p[0] or "dev", "sha": (p[1] if len(p) > 1 else "")[:7]}
    except Exception:
        return {"version": "dev", "sha": ""}


def built_at():
    try:
        return int(open(BUILT_AT_FILE).read().strip())
    except Exception:
        return None


def _latest():
    r = requests.get(f"https://api.github.com/repos/{REPO}/commits", params={"per_page": 1}, timeout=6,
                     headers={"Accept": "application/vnd.github+json"})
    r.raise_for_status()
    c = r.json()[0]
    when = datetime.fromisoformat(c["commit"]["committer"]["date"].replace("Z", "+00:00")).timestamp()
    return {"sha": c["sha"][:7], "message": c["commit"]["message"].splitlines()[0], "time": int(when)}


def compare(built, latest):
    """GitHub is newer than this build (with room for the few minutes a build takes). Unknown means no."""
    return bool(built and latest and latest["time"] > built + 600)


def apply_enabled():
    return bool(os.environ.get("WATCHTOWER_URL") and os.environ.get("WATCHTOWER_TOKEN"))


def check(fetch=None, now=time.time, fresh=False):
    fetch = fetch or _latest
    if fresh or _cache["data"] is None or now() - _cache["at"] > TTL:
        try:
            _cache["data"] = fetch()
        except Exception:
            pass  # keep the last answer if GitHub cannot be reached
        _cache["at"] = now()
    b, latest = built_at(), _cache["data"]
    return {"version": version(), "built_at": b, "available": compare(b, latest), "latest": latest,
            "reachable": latest is not None, "can_apply": apply_enabled()}


def _post():
    try:
        requests.post(os.environ["WATCHTOWER_URL"].rstrip("/") + "/v1/update", timeout=5,
                      headers={"Authorization": "Bearer " + os.environ["WATCHTOWER_TOKEN"]})
    except Exception:
        pass  # Watchtower restarts this container, so the reply may never arrive


def apply():
    if not apply_enabled():
        return False
    threading.Thread(target=_post, daemon=True).start()
    return True
