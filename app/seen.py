"""What changed since the owner last looked.

The database triggers (see db.py, migration 7) note every change made by an outside agent (the REST API or the
Claude connector, source "api"). A project is "unseen" when such a change is newer than `last_seen_at`. Opening a
project does not clear it: the owner sees the highlights, and it is marked seen when they leave the project or
press "Mark as seen". A change the owner makes in the web app afterwards takes the highlight off that item.

These routes are only on /ui, so an agent can never mark things as seen on the owner's behalf.
"""
from flask import Blueprint, jsonify, request

from .db import get_db
from .service import Invalid, NotFound, now

bp = Blueprint("seen", __name__)
EXTERNAL = "api"


@bp.before_request
def guard():
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("X-Requested-With") != "tracker":
        return jsonify(error="forbidden", message="Missing X-Requested-With header"), 403


def _unseen(row):
    return bool(row["ext_changed_at"]) and (row["last_seen_at"] is None or row["ext_changed_at"] > row["last_seen_at"])


@bp.get("/unseen")
def unseen():
    """Active projects with changes the owner has not looked at yet."""
    rows = get_db().execute(
        "SELECT id, last_seen_at, ext_changed_at FROM projects WHERE archived=0 AND ext_changed_at != ''"
    ).fetchall()
    out = [
        {"id": r["id"], "new": r["last_seen_at"] is None, "since": r["last_seen_at"], "changed_at": r["ext_changed_at"]}
        for r in rows if _unseen(r)
    ]
    return jsonify(projects=out, count=len(out))


@bp.get("/projects/<int:pid>/changes")
def changes(pid):
    """Which parts of one project were changed by an outside agent since it was last marked seen."""
    db = get_db()
    row = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise NotFound(f"Project {pid} not found")
    since = row["last_seen_at"]
    out = {
        "as_of": now(), "since": since, "unseen": _unseen(row), "new": since is None and bool(row["ext_changed_at"]),
        "next_step": False, "overview": False, "stages": [], "tasks": [], "log": [],
    }
    if since is None or not out["unseen"]:
        return jsonify(out)
    out["next_step"] = row["next_step_ext_at"] > since
    out["overview"] = row["notes_ext_at"] > since
    out["stages"] = [r["id"] for r in db.execute(
        "SELECT id FROM stages WHERE project_id=? AND changed_src=? AND changed_at>? ORDER BY position", (pid, EXTERNAL, since))]
    out["tasks"] = [r["id"] for r in db.execute(
        "SELECT t.id FROM stage_tasks t JOIN stages s ON s.id=t.stage_id "
        "WHERE s.project_id=? AND t.changed_src=? AND t.changed_at>? ORDER BY s.position, t.position", (pid, EXTERNAL, since))]
    out["log"] = [r["text"] for r in db.execute(
        "SELECT text FROM log WHERE project_id=? AND source=? AND ts>? ORDER BY id DESC", (pid, EXTERNAL, since))]
    return jsonify(out)


@bp.post("/projects/<int:pid>/seen")
def mark_seen(pid):
    """Mark the project as looked at, up to `upto` (the as_of of the last changes the owner was shown).

    Anything an agent changed after that stays unseen, so a change made while the page was open is not lost.
    """
    db = get_db()
    row = db.execute("SELECT last_seen_at FROM projects WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise NotFound(f"Project {pid} not found")
    data = request.get_json(silent=True) or {}
    stamp = now()
    upto = data.get("upto") or stamp
    if not isinstance(upto, str) or len(upto) > 40:
        raise Invalid("upto must be a time stamp")
    upto = min(upto, stamp)
    if row["last_seen_at"] is None or upto > row["last_seen_at"]:
        db.execute("UPDATE projects SET last_seen_at=? WHERE id=?", (upto, pid))
        db.commit()
    return jsonify(ok=True)
