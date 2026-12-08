"""The single set of actions used by the web UI, the REST API and the chat.

Nothing in here deletes log entries, notes or Linkwarden content. Deleting a
whole project (`delete_project`) exists only for the web UI.
"""
import json
import os
import re
from urllib.parse import urlsplit
import sqlite3
from datetime import date, datetime, timezone

DEFAULT_STAGES = ["Idea", "Planning", "In Progress", "Blocked/Waiting", "Done"]
MAX_TEXT = 20000
MAX_NAME = 200
MAX_STAGE_NAME = 100
MAX_TAG = 50
MAX_TAGS = 20
SOURCES = ("web", "chat", "api")
AREAS = ("home", "work")


class ServiceError(Exception):
    status = 400
    code = "error"

    def __init__(self, message, extra=None):
        super().__init__(message)
        self.message = message
        self.extra = extra or {}


class NotFound(ServiceError):
    status = 404
    code = "not_found"


class Invalid(ServiceError):
    status = 422
    code = "invalid"


class Conflict(ServiceError):
    status = 409
    code = "conflict"


class Ambiguous(Conflict):
    code = "ambiguous"


def now():
    d = datetime.now(timezone.utc)
    return d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"


# ---------------------------------------------------------------- validation

def _text(value, field, max_len=MAX_TEXT, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise Invalid(f"{field} must be text")
    value = value.strip() if field in ("name", "stage name", "tag") else value
    if required and not value.strip():
        raise Invalid(f"{field} is required")
    if len(value) > max_len:
        raise Invalid(f"{field} is too long (maximum {max_len} characters)")
    return value


def _date(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise Invalid("hoped_for_date must be a date like 2026-12-31")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise Invalid("hoped_for_date must be a date like 2026-12-31")
    return value


def _bool(value, field):
    if isinstance(value, bool):
        return value
    if value in (0, 1):
        return bool(value)
    raise Invalid(f"{field} must be true or false")


def _area(value):
    if value in (None, ""):
        return "home"
    if value not in AREAS:
        raise Invalid("area must be home or work")
    return value


def _tag_key(name):
    return re.sub(r"\s+", " ", name.strip()).lower()


def _clean_tags(tags):
    if tags is None:
        return []
    if isinstance(tags, str):
        tags = [t for t in tags.split(",")]
    if not isinstance(tags, list):
        raise Invalid("tags must be a list of text")
    out, seen = [], set()
    for tag in tags:
        tag = _text(tag, "tag", MAX_TAG)
        tag = re.sub(r"\s+", " ", tag)
        if not tag:
            continue
        key = _tag_key(tag)
        if key not in seen:
            seen.add(key)
            out.append(tag)
    if len(out) > MAX_TAGS:
        raise Invalid(f"a project can have at most {MAX_TAGS} tags")
    return out


# ------------------------------------------------------------------ loading

def _row(db, pid):
    row = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise NotFound(f"Project {pid} not found")
    return row


def _stages_for(db, ids, detail=False):
    """Stages per project. `detail` adds each stage's notes and checklist."""
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    out = {i: [] for i in ids}
    for r in db.execute(
        f"SELECT id, project_id, name, position, notes FROM stages WHERE project_id IN ({marks}) "
        "ORDER BY project_id, position",
        ids,
    ):
        stage = {"id": r["id"], "name": r["name"], "position": r["position"]}
        if detail:
            stage["notes"] = r["notes"]
            stage["tasks"] = []
        out[r["project_id"]].append(stage)
    if detail:
        by_id = {s["id"]: s for stages in out.values() for s in stages}
        if by_id:
            sm = ",".join("?" * len(by_id))
            for t in db.execute(
                f"SELECT id, stage_id, text, done FROM stage_tasks WHERE stage_id IN ({sm}) ORDER BY stage_id, position, id",
                list(by_id),
            ):
                by_id[t["stage_id"]]["tasks"].append({"id": t["id"], "text": t["text"], "done": bool(t["done"])})
    return out


def _tags_for(db, ids):
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    out = {i: [] for i in ids}
    for r in db.execute(
        f"SELECT pt.project_id, t.name FROM project_tags pt JOIN tags t ON t.id=pt.tag_id "
        f"WHERE pt.project_id IN ({marks}) ORDER BY lower(t.name)",
        ids,
    ):
        out[r["project_id"]].append(r["name"])
    return out


def _status(ongoing, stages, current_id):
    if ongoing:
        return "Ongoing"
    if len(stages) > 1 and stages[-1]["id"] == current_id:
        return "Complete"
    for s in stages:
        if s["id"] == current_id and re.search(r"blocked|waiting", s["name"], re.I):
            return "Waiting"
    return "Active"

MAX_LOGO = 400_000
MAX_URL = 2000
MAX_LINKS = 100


def _links_for(db, ids):
    out = {i: [] for i in ids}
    if ids:
        marks = ",".join("?" * len(ids))
        for r in db.execute(f"SELECT id, project_id, label, url FROM project_links WHERE project_id IN ({marks}) ORDER BY project_id, position, id", ids):
            out[r["project_id"]].append({"id": r["id"], "label": r["label"], "url": r["url"]})
    return out


def _clean_url(value):
    """http(s) address; a bare 192.168.1.90:8020 gets http:// in front."""
    url = str(value or "").strip()
    if not url:
        raise Invalid("a link needs an address")
    if "://" not in url:
        url = "http://" + url
    try:
        parts = urlsplit(url)
        host, _port = parts.hostname, parts.port
    except ValueError:
        host = None
    if parts.scheme not in ("http", "https") or not host or not re.fullmatch(r"[A-Za-z0-9._-]+|[0-9A-Fa-f:.]+", host) or re.search(r"\s", url) or len(url) > MAX_URL:
        raise Invalid(f'"{str(value)[:80]}" is not a web address (it must start with http:// or https://)')
    return url


def _clean_logo(value):
    """Empty (no logo), an http(s) image address, or a small uploaded image as a data: address."""
    logo = str(value or "").strip()
    if not logo:
        return ""
    if logo.startswith("data:image/"):
        if len(logo) > MAX_LOGO:
            raise Invalid("that logo image is too big (keep it under 400 KB)")
        return logo
    return _clean_url(logo)


def add_link(db, pid, label, url, source="web"):
    """Add a link, or relabel it if that address is already there. Returns True when something changed."""
    url = _clean_url(url)
    label = _text(label or "", "link label", 100).strip() or (urlsplit(url).netloc or url)
    key = url.rstrip("/").lower()
    for r in db.execute("SELECT id, label, url FROM project_links WHERE project_id=?", (pid,)).fetchall():
        if r["url"].rstrip("/").lower() == key:
            if label != r["label"] and str(label) != (urlsplit(url).netloc or url):
                db.execute("UPDATE project_links SET label=? WHERE id=?", (label, r["id"]))
                _add_log(db, pid, f'Renamed link to "{label}"', source, True)
                _touch(db, pid, fields=True)
                return True
            return False
    count = db.execute("SELECT COUNT(*) FROM project_links WHERE project_id=?", (pid,)).fetchone()[0]
    if count >= MAX_LINKS:
        raise Invalid(f"a project can have at most {MAX_LINKS} links")
    db.execute("INSERT INTO project_links(project_id, label, url, position) VALUES (?,?,?,?)", (pid, label, url, count))
    _add_log(db, pid, f'Added link "{label}"', source, True)
    _touch(db, pid, fields=True)
    return True


def _replace_links(db, pid, links):
    """Web UI only: the list becomes exactly what is sent."""
    if not isinstance(links, list):
        raise Invalid("links must be a list of {label, url}")
    clean, seen = [], set()
    for l in links[:MAX_LINKS]:
        url = _clean_url(l.get("url") if isinstance(l, dict) else l)
        label = _text((l.get("label") if isinstance(l, dict) else "") or "", "link label", 100).strip() or (urlsplit(url).netloc or url)
        if url.rstrip("/").lower() not in seen:
            seen.add(url.rstrip("/").lower())
            clean.append((label, url))
    db.execute("DELETE FROM project_links WHERE project_id=?", (pid,))
    for i, (label, url) in enumerate(clean):
        db.execute("INSERT INTO project_links(project_id, label, url, position) VALUES (?,?,?,?)", (pid, label, url, i))


def _serialize(row, stages, tags, links=()):
    current = next((s for s in stages if s["id"] == row["current_stage_id"]), None)
    index = stages.index(current) if current else 0
    return {
        "id": row["id"],
        "name": row["name"],
        "tags": tags,
        "stages": stages,
        "current_stage": current,
        "stage_number": index + 1,
        "stage_count": len(stages),
        "next_step": row["next_step"],
        "notes": row["notes"],
        "ongoing": bool(row["ongoing"]),
        "hoped_for_date": row["hoped_for_date"],
        "sort_order": row["sort_order"],
        "linkwarden_ref": (
            {"type": row["linkwarden_type"], "id": row["linkwarden_id"], "name": row["linkwarden_name"]}
            if row["linkwarden_type"]
            else None
        ),
        "archived": bool(row["archived"]),
        "ai_access": bool(row["ai_access"]),
        "area": row["area"],
        "work_share": bool(row["work_share"]),
        "logo": row["logo"] or "",
        "links": list(links),
        "status": _status(bool(row["ongoing"]), stages, row["current_stage_id"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "last_activity_at": row["last_activity_at"],
    }


def get_project(db, pid, log_limit=30):
    row = _row(db, pid)
    p = _serialize(row, _stages_for(db, [pid], detail=True)[pid], _tags_for(db, [pid])[pid], _links_for(db, [pid])[pid])
    p["log"] = list_log(db, pid, limit=log_limit)
    return p


def list_projects(db, tag=None, archived=False, q=None, sort="order", limit=100, offset=0, area=None):
    where, params = ["p.archived=?"], [1 if archived else 0]
    if area:
        where.append("p.area=?")
        params.append(_area(area))
    if tag:
        where.append(
            "EXISTS (SELECT 1 FROM project_tags pt JOIN tags t ON t.id=pt.tag_id "
            "WHERE pt.project_id=p.id AND t.key=?)"
        )
        params.append(_tag_key(tag))
    if q:
        like = "%" + q.lower().replace("%", r"\%").replace("_", r"\_") + "%"
        where.append(
            "(lower(p.name) LIKE ? ESCAPE '\\' OR lower(p.next_step) LIKE ? ESCAPE '\\' "
            "OR lower(p.notes) LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM project_tags pt "
            "JOIN tags t ON t.id=pt.tag_id WHERE pt.project_id=p.id AND t.key LIKE ? ESCAPE '\\'))"
        )
        params += [like, like, like, like]
    order = {
        "order": "p.sort_order ASC, p.id ASC",
        "last_activity": "p.last_activity_at DESC, p.id DESC",
        "name": "lower(p.name) ASC",
    }.get(sort)
    if order is None:
        raise Invalid("sort must be one of: order, last_activity, name")
    try:
        limit, offset = max(1, min(int(limit), 500)), max(0, int(offset))
    except (TypeError, ValueError):
        raise Invalid("limit and offset must be numbers")
    clause = " AND ".join(where)
    total = db.execute(f"SELECT COUNT(*) FROM projects p WHERE {clause}", params).fetchone()[0]
    rows = db.execute(
        f"SELECT p.* FROM projects p WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?",
        params + [limit, offset],
    ).fetchall()
    ids = [r["id"] for r in rows]
    stages, tags, links = _stages_for(db, ids), _tags_for(db, ids), _links_for(db, ids)
    return {"projects": [_serialize(r, stages[r["id"]], tags[r["id"]], links[r["id"]]) for r in rows], "total": total}


def list_tags(db, area=None):
    params = [_area(area)] if area else []
    rows = db.execute(
        "SELECT t.name, COUNT(p.id) AS n FROM tags t "
        "JOIN project_tags pt ON pt.tag_id=t.id JOIN projects p ON p.id=pt.project_id AND p.archived=0 "
        + ("AND p.area=? " if area else "") +
        "GROUP BY t.id ORDER BY lower(t.name)", params
    ).fetchall()
    return [{"name": r["name"], "count": r["n"]} for r in rows]


# ----------------------------------------------------------------- internals

def _touch(db, pid, fields=False):
    stamp = now()
    if fields:
        db.execute("UPDATE projects SET updated_at=?, last_activity_at=? WHERE id=?", (stamp, stamp, pid))
    else:
        db.execute("UPDATE projects SET last_activity_at=? WHERE id=?", (stamp, pid))


def _check_source(source):
    if source not in SOURCES:
        raise Invalid("source must be one of: " + ", ".join(SOURCES))


def _renumber(db, pid):
    ids = [r[0] for r in db.execute("SELECT id FROM stages WHERE project_id=? ORDER BY position, id", (pid,))]
    for i, sid in enumerate(ids):
        db.execute("UPDATE stages SET position=? WHERE id=?", (i, sid))


def _set_tags(db, pid, tags):
    db.execute("DELETE FROM project_tags WHERE project_id=?", (pid,))
    for name in tags:
        key = _tag_key(name)
        row = db.execute("SELECT id FROM tags WHERE key=?", (key,)).fetchone()
        tid = row["id"] if row else db.execute("INSERT INTO tags(name, key) VALUES (?,?)", (name, key)).lastrowid
        db.execute("INSERT OR IGNORE INTO project_tags(project_id, tag_id) VALUES (?,?)", (pid, tid))
    db.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM project_tags)")


def _add_log(db, pid, text, source, auto):
    db.execute(
        "INSERT INTO log(project_id, ts, text, source, auto) VALUES (?,?,?,?,?)",
        (pid, now(), text, source, 1 if auto else 0),
    )


def resolve_stage(stages, ref):
    """A stage reference is a stage id (int), a 1-based position, or a name."""
    if isinstance(ref, bool) or ref is None or ref == "":
        raise Invalid("stage is required")
    if isinstance(ref, int):
        if 1 <= ref <= len(stages):
            return stages[ref - 1]
        raise NotFound(f"There is no stage number {ref}")
    if isinstance(ref, str):
        text = ref.strip()
        for s in stages:
            if s["name"].lower() == text.lower():
                return s
        if text.isdigit() and 1 <= int(text) <= len(stages):
            return stages[int(text) - 1]
        partial = [s for s in stages if text.lower() in s["name"].lower()]
        if len(partial) == 1:
            return partial[0]
        if len(partial) > 1:
            raise Ambiguous(f'"{ref}" matches more than one stage', {"candidates": [s["name"] for s in partial]})
    raise NotFound(f'No stage named "{ref}"')


def _clean_stage_names(names):
    if names is None:
        return list(DEFAULT_STAGES)
    if not isinstance(names, list) or not names:
        raise Invalid("stages must be a non-empty list of names")
    out = [_text(n, "stage name", MAX_STAGE_NAME, required=True) for n in names]
    if len(out) > 50:
        raise Invalid("a project can have at most 50 stages")
    return out


# ------------------------------------------------------------------ projects

def create_project(db, data, source="web"):
    _check_source(source)
    if not isinstance(data, dict):
        raise Invalid("A JSON object is required")
    name = _text(data.get("name"), "name", MAX_NAME, required=True)
    tags = _clean_tags(data.get("tags"))
    stage_names = _clean_stage_names(data.get("stages"))
    next_step = _text(data.get("next_step"), "next_step")
    notes = _text(data.get("notes"), "notes")
    ongoing = _bool(data.get("ongoing", False), "ongoing")
    hoped = _date(data.get("hoped_for_date"))
    area = _area(data.get("area"))
    archived = _bool(data.get("archived", False), "archived")
    stamp = now()
    low = db.execute("SELECT MIN(sort_order) FROM projects").fetchone()[0]
    sort_order = (low if low is not None else 1) - 1
    try:
        cur = db.execute(
            "INSERT INTO projects(name, next_step, notes, ongoing, hoped_for_date, sort_order, "
            "archived, created_at, updated_at, last_activity_at, area) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (name, next_step, notes, int(ongoing), hoped, sort_order, int(archived), stamp, stamp, stamp, area),
        )
    except sqlite3.IntegrityError:
        db.rollback()
        raise Conflict(f'A project named "{name}" already exists')
    pid = cur.lastrowid
    for i, sname in enumerate(stage_names):
        db.execute("INSERT INTO stages(project_id, name, position) VALUES (?,?,?)", (pid, sname, i))
    stages = _stages_for(db, [pid])[pid]
    current = stages[0]
    if data.get("current_stage") not in (None, ""):
        try:
            current = resolve_stage(stages, data["current_stage"])
        except ServiceError:
            db.rollback()
            raise
    db.execute("UPDATE projects SET current_stage_id=? WHERE id=?", (current["id"], pid))
    _set_tags(db, pid, tags)
    _add_log(db, pid, "Project created", source, True)
    db.commit()
    return get_project(db, pid)


def update_project(db, pid, data, source="web"):
    _check_source(source)
    if not isinstance(data, dict):
        raise Invalid("A JSON object is required")
    row = _row(db, pid)
    expected = data.get("if_updated_at")
    if expected and expected != row["updated_at"]:
        raise Conflict(
            "This project changed since you opened it. Reload it and try again.",
            {"updated_at": row["updated_at"]},
        )
    sets, params, logs = [], [], []
    if "name" in data:
        name = _text(data["name"], "name", MAX_NAME, required=True)
        if name != row["name"]:
            sets.append("name=?")
            params.append(name)
            logs.append(f'Renamed from "{row["name"]}" to "{name}"')
    if "next_step" in data:
        sets.append("next_step=?")
        params.append(_text(data["next_step"], "next_step"))
    if "notes" in data:
        sets.append("notes=?")
        params.append(_text(data["notes"], "notes"))
    if "logo" in data:
        logo = _clean_logo(data["logo"])
        if logo != (row["logo"] or ""):
            logs.append("Changed the logo" if logo else "Removed the logo")
        sets.append("logo=?")
        params.append(logo)
    if "ai_access" in data:
        access = _bool(data["ai_access"], "ai_access")
        if access != bool(row["ai_access"]):
            logs.append("Claude can now edit this project" if access else "Claude can no longer see this project")
        sets.append("ai_access=?")
        params.append(int(access))
    # Which list a project is in, and what work Claude may see, are the owner's choices: web page only.
    if "area" in data and source == "web":
        area = _area(data["area"])
        if area != row["area"]:
            logs.append(f"Moved to {area.title()}")
        sets.append("area=?")
        params.append(area)
    if "work_share" in data and source == "web":
        share = _bool(data["work_share"], "work_share")
        if share != bool(row["work_share"]):
            logs.append("Shared with work Claude" if share else "No longer shared with work Claude")
        sets.append("work_share=?")
        params.append(int(share))
    if "ongoing" in data:
        ongoing = _bool(data["ongoing"], "ongoing")
        if ongoing != bool(row["ongoing"]):
            logs.append("Marked as ongoing" if ongoing else "No longer marked as ongoing")
        sets.append("ongoing=?")
        params.append(int(ongoing))
    if "hoped_for_date" in data:
        sets.append("hoped_for_date=?")
        params.append(_date(data["hoped_for_date"]))
    if "linkwarden_ref" in data:
        ref = data["linkwarden_ref"]
        if ref is None:
            sets += ["linkwarden_type=NULL", "linkwarden_id=NULL", "linkwarden_name=NULL"]
            logs.append("Unlinked from Linkwarden")
        else:
            if not isinstance(ref, dict) or ref.get("type") not in ("collection", "tag") or not isinstance(ref.get("id"), int):
                raise Invalid('linkwarden_ref must be null or {"type": "collection"|"tag", "id": number, "name": text}')
            lname = _text(ref.get("name") or "", "linkwarden name", 200)
            sets += ["linkwarden_type=?", "linkwarden_id=?", "linkwarden_name=?"]
            params += [ref["type"], ref["id"], lname]
            logs.append(f'Linked to Linkwarden {ref["type"]} "{lname}"')
    tags = _clean_tags(data["tags"]) if "tags" in data else None
    archived = _bool(data["archived"], "archived") if "archived" in data else None
    links = data["links"] if "links" in data else None
    if links is not None:
        _replace_links(db, pid, links)
        logs.append("Edited the links")
    if sets:
        try:
            db.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id=?", params + [pid])
        except sqlite3.IntegrityError:
            db.rollback()
            raise Conflict(f'A project named "{data.get("name")}" already exists')
    if tags is not None:
        _set_tags(db, pid, tags)
    for text in logs:
        _add_log(db, pid, text, source, True)
    if sets or tags is not None or links is not None:
        _touch(db, pid, fields=True)
    if archived is not None and archived != bool(row["archived"]):
        _set_archived(db, pid, archived, source)
    db.commit()
    return get_project(db, pid)


def _set_archived(db, pid, archived, source):
    try:
        db.execute("UPDATE projects SET archived=? WHERE id=?", (int(archived), pid))
    except sqlite3.IntegrityError:
        db.rollback()
        raise Conflict("Another active project already has this name. Rename one of them first.")
    _add_log(db, pid, "Archived" if archived else "Restored from archive", source, True)
    _touch(db, pid, fields=True)


def archive_project(db, pid, source="web"):
    return update_project(db, pid, {"archived": True}, source)


def restore_project(db, pid, source="web"):
    return update_project(db, pid, {"archived": False}, source)


def delete_project(db, pid):
    """Web UI only. Not exposed through the API or the chat."""
    _row(db, pid)
    db.execute("DELETE FROM projects WHERE id=?", (pid,))
    db.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM project_tags)")
    db.commit()


def reorder(db, ids):
    """Put the given projects in the given relative order.

    They keep occupying the same slots in the overall order that they held
    before, so reordering a filtered list does not disturb other projects.
    """
    if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids) or len(set(ids)) != len(ids):
        raise Invalid("ids must be a list of unique project ids")
    if not ids:
        return
    marks = ",".join("?" * len(ids))
    rows = db.execute(f"SELECT id, sort_order FROM projects WHERE id IN ({marks})", ids).fetchall()
    if len(rows) != len(ids):
        raise NotFound("One or more projects were not found")
    slots = sorted(r["sort_order"] for r in rows)
    if len(set(slots)) != len(slots):
        # Equal values would make the order ambiguous: renumber everything first.
        for i, r in enumerate(db.execute("SELECT id FROM projects ORDER BY sort_order, id").fetchall()):
            db.execute("UPDATE projects SET sort_order=? WHERE id=?", (i, r["id"]))
        slots = sorted(r[0] for r in db.execute(f"SELECT sort_order FROM projects WHERE id IN ({marks})", ids))
    for pid, slot in zip(ids, slots):
        db.execute("UPDATE projects SET sort_order=? WHERE id=?", (slot, pid))
    db.commit()


# -------------------------------------------------------------------- stages

def _log_stage_change(db, pid, old, new, source):
    _add_log(db, pid, f"Stage: {old} → {new}", source, True)


def set_current_stage(db, pid, stage_ref, source="web"):
    _check_source(source)
    row = _row(db, pid)
    stages = _stages_for(db, [pid])[pid]
    target = resolve_stage(stages, stage_ref)
    old = next((s for s in stages if s["id"] == row["current_stage_id"]), stages[0])
    if target["id"] != old["id"]:
        db.execute("UPDATE projects SET current_stage_id=? WHERE id=?", (target["id"], pid))
        _log_stage_change(db, pid, old["name"], target["name"], source)
        _touch(db, pid, fields=True)
        db.commit()
    return get_project(db, pid)


def insert_stage(db, pid, name, position=None, source="web"):
    """`position` is a 0-based index: 0 inserts at the start, the stage count at the end."""
    _check_source(source)
    _row(db, pid)
    name = _text(name, "stage name", MAX_STAGE_NAME, required=True)
    count = db.execute("SELECT COUNT(*) FROM stages WHERE project_id=?", (pid,)).fetchone()[0]
    if count >= 50:
        raise Invalid("a project can have at most 50 stages")
    if position is None:
        position = count
    if isinstance(position, bool) or not isinstance(position, int) or not 0 <= position <= count:
        raise Invalid(f"position must be a number from 0 to {count}")
    db.execute("UPDATE stages SET position=position+1 WHERE project_id=? AND position>=?", (pid, position))
    db.execute("INSERT INTO stages(project_id, name, position) VALUES (?,?,?)", (pid, name, position))
    _renumber(db, pid)
    _add_log(db, pid, f'Stage added: {name}', source, True)
    _touch(db, pid, fields=True)
    db.commit()
    return get_project(db, pid)


def remove_stage(db, pid, stage_ref, source="web"):
    _check_source(source)
    row = _row(db, pid)
    stages = _stages_for(db, [pid])[pid]
    if len(stages) <= 1:
        raise Invalid("A project must keep at least one stage")
    target = resolve_stage(stages, stage_ref)
    index = stages.index(target)
    if target["id"] == row["current_stage_id"]:
        neighbour = stages[index - 1] if index > 0 else stages[1]
        db.execute("UPDATE projects SET current_stage_id=? WHERE id=?", (neighbour["id"], pid))
        _log_stage_change(db, pid, target["name"], neighbour["name"], source)
    db.execute("DELETE FROM stages WHERE id=?", (target["id"],))
    _renumber(db, pid)
    _add_log(db, pid, f'Stage removed: {target["name"]}', source, True)
    _touch(db, pid, fields=True)
    db.commit()
    return get_project(db, pid)


def rename_stage(db, pid, stage_ref, new_name, source="web"):
    _check_source(source)
    _row(db, pid)
    stages = _stages_for(db, [pid])[pid]
    target = resolve_stage(stages, stage_ref)
    new_name = _text(new_name, "stage name", MAX_STAGE_NAME, required=True)
    db.execute("UPDATE stages SET name=? WHERE id=?", (new_name, target["id"]))
    _add_log(db, pid, f'Stage renamed: {target["name"]} → {new_name}', source, True)
    _touch(db, pid, fields=True)
    db.commit()
    return get_project(db, pid)


def move_stage(db, pid, stage_ref, position, source="web"):
    _check_source(source)
    _row(db, pid)
    stages = _stages_for(db, [pid])[pid]
    target = resolve_stage(stages, stage_ref)
    if isinstance(position, bool) or not isinstance(position, int) or not 0 <= position < len(stages):
        raise Invalid(f"position must be a number from 0 to {len(stages) - 1}")
    order = [s["id"] for s in stages if s["id"] != target["id"]]
    order.insert(position, target["id"])
    for i, sid in enumerate(order):
        db.execute("UPDATE stages SET position=? WHERE id=?", (i, sid))
    _touch(db, pid, fields=True)
    db.commit()
    return get_project(db, pid)




def _stage_of(db, pid, stage_ref):
    _row(db, pid)
    return resolve_stage(_stages_for(db, [pid])[pid], stage_ref)


def set_stage_notes(db, pid, stage_ref, notes, source="web", append=False):
    """Replace (or, with append=True, add to) the notes on one step."""
    _check_source(source)
    target = _stage_of(db, pid, stage_ref)
    notes = _text(notes, "notes")
    if append:
        if not notes.strip():
            raise Invalid("notes is required")
        old = db.execute("SELECT notes FROM stages WHERE id=?", (target["id"],)).fetchone()[0]
        notes = (old.rstrip() + "\n" + notes.strip()).strip() if old.strip() else notes.strip()
        _text(notes, "notes")
    db.execute("UPDATE stages SET notes=? WHERE id=?", (notes, target["id"]))
    _touch(db, pid, fields=True)
    db.commit()
    return get_project(db, pid)


def add_task(db, pid, stage_ref, text, source="web"):
    _check_source(source)
    target = _stage_of(db, pid, stage_ref)
    text = _text(text, "task", 500, required=True).strip()
    count = db.execute("SELECT COUNT(*) FROM stage_tasks WHERE stage_id=?", (target["id"],)).fetchone()[0]
    db.execute("INSERT INTO stage_tasks(stage_id, text, done, position) VALUES (?,?,0,?)", (target["id"], text, count))
    _touch(db, pid, fields=True)
    db.commit()
    return get_project(db, pid)


def _task_row(db, pid, task_id):
    row = db.execute(
        "SELECT t.id, t.text, t.done, t.stage_id, s.name AS stage FROM stage_tasks t "
        "JOIN stages s ON s.id=t.stage_id WHERE t.id=? AND s.project_id=?",
        (task_id, pid),
    ).fetchone()
    if row is None:
        raise NotFound(f"Task {task_id} not found")
    return row


def find_task(db, pid, ref):
    """A task reference is a task id (int) or part of its text (must be unique)."""
    _row(db, pid)
    if isinstance(ref, int) and not isinstance(ref, bool):
        return _task_row(db, pid, ref)["id"]
    if not isinstance(ref, str) or not ref.strip():
        raise Invalid("task is required")
    rows = db.execute(
        "SELECT t.id, t.text, t.done FROM stage_tasks t JOIN stages s ON s.id=t.stage_id WHERE s.project_id=?",
        (pid,),
    ).fetchall()
    text = ref.strip().lower()
    exact = [r for r in rows if r["text"].lower() == text]
    found = exact or [r for r in rows if text in r["text"].lower()]
    if len(found) == 1:
        return found[0]["id"]
    if not found:
        raise NotFound(f'No task matching "{ref}"')
    raise Ambiguous(f'"{ref}" matches more than one task', {"candidates": [r["text"] for r in found]})


def update_task(db, pid, task_id, done=None, text=None, source="web"):
    _check_source(source)
    row = _task_row(db, pid, task_id)
    if done is None and text is None:
        raise Invalid("Send done and/or text")
    if text is not None:
        text = _text(text, "task", 500, required=True).strip()
        db.execute("UPDATE stage_tasks SET text=? WHERE id=?", (text, row["id"]))
    if done is not None:
        done = _bool(done, "done")
        db.execute("UPDATE stage_tasks SET done=? WHERE id=?", (int(done), row["id"]))
        if done and not row["done"]:
            _add_log(db, pid, f'Done: {text or row["text"]} ({row["stage"]})', source, True)
    _touch(db, pid, fields=True)
    db.commit()
    return get_project(db, pid)


def remove_task(db, pid, task_id):
    """Web app only: agents and chat cannot delete."""
    row = _task_row(db, pid, task_id)
    db.execute("DELETE FROM stage_tasks WHERE id=?", (row["id"],))
    _touch(db, pid, fields=True)
    db.commit()
    return get_project(db, pid)


def replace_stages(db, pid, names, current_stage=None, source="web"):
    _check_source(source)
    row = _row(db, pid)
    names = _clean_stage_names(names)
    old = _stages_for(db, [pid])[pid]
    old_current = next((s["name"] for s in old if s["id"] == row["current_stage_id"]), None)
    kept = {}
    for st in _stages_for(db, [pid], detail=True)[pid]:
        kept.setdefault(st["name"].lower(), st)
    db.execute("DELETE FROM stages WHERE project_id=?", (pid,))
    for i, n in enumerate(names):
        old_stage = kept.pop(n.lower(), None)
        sid = db.execute(
            "INSERT INTO stages(project_id, name, position, notes) VALUES (?,?,?,?)",
            (pid, n, i, old_stage["notes"] if old_stage else ""),
        ).lastrowid
        for t_i, t in enumerate(old_stage["tasks"] if old_stage else []):
            db.execute("INSERT INTO stage_tasks(stage_id, text, done, position) VALUES (?,?,?,?)", (sid, t["text"], int(t["done"]), t_i))
    stages = _stages_for(db, [pid])[pid]
    if current_stage not in (None, ""):
        try:
            current = resolve_stage(stages, current_stage)
        except ServiceError:
            db.rollback()
            raise
    else:
        current = next((s for s in stages if s["name"].lower() == (old_current or "").lower()), stages[0])
    db.execute("UPDATE projects SET current_stage_id=? WHERE id=?", (current["id"], pid))
    _add_log(db, pid, "Stages changed: " + " → ".join(names), source, True)
    _touch(db, pid, fields=True)
    db.commit()
    return get_project(db, pid)


# ----------------------------------------------------------------------- log

def add_log(db, pid, text, source="web"):
    _check_source(source)
    _row(db, pid)
    text = _text(text, "text", required=True).strip()
    _add_log(db, pid, text, source, False)
    _touch(db, pid)
    db.commit()
    return list_log(db, pid, limit=1)[0]


def list_log(db, pid, limit=50, offset=0):
    _row(db, pid)
    try:
        limit, offset = max(1, min(int(limit), 500)), max(0, int(offset))
    except (TypeError, ValueError):
        raise Invalid("limit and offset must be numbers")
    rows = db.execute(
        "SELECT id, ts, text, source, auto FROM log WHERE project_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
        (pid, limit, offset),
    ).fetchall()
    return [
        {"id": r["id"], "ts": r["ts"], "text": r["text"], "source": r["source"], "auto": bool(r["auto"])}
        for r in rows
    ]


# ------------------------------------------------------------ project lookup

def find_project(db, ref, include_archived=False):
    """Find a project by id or by (partial) name. Used by the chat."""
    archived_clause = "" if include_archived else " AND archived=0"
    if isinstance(ref, int) and not isinstance(ref, bool):
        row = db.execute(f"SELECT * FROM projects WHERE id=?{archived_clause}", (ref,)).fetchone()
        if row:
            return row
        raise NotFound(f"No project with id {ref}")
    if not isinstance(ref, str) or not ref.strip():
        raise Invalid("project is required")
    text = ref.strip()
    if text.isdigit():
        row = db.execute(f"SELECT * FROM projects WHERE id=?{archived_clause}", (int(text),)).fetchone()
        if row:
            return row
    exact = db.execute(
        f"SELECT * FROM projects WHERE lower(name)=lower(?){archived_clause}", (text,)
    ).fetchall()
    if len(exact) == 1:
        return exact[0]
    like = "%" + text.lower().replace("%", r"\%").replace("_", r"\_") + "%"
    partial = db.execute(
        f"SELECT * FROM projects WHERE lower(name) LIKE ? ESCAPE '\\'{archived_clause} ORDER BY sort_order",
        (like,),
    ).fetchall()
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        raise Ambiguous(
            f'"{ref}" matches more than one project. Ask the owner which one.',
            {"candidates": [r["name"] for r in partial]},
        )
    raise NotFound(f'No project matches "{ref}"')


# ------------------------------------------------------------- settings/export

SETTING_KEYS = ("llm_url", "llm_model", "llm_vision_model", "llm_think", "stt_url", "stt_model", "linkwarden_url")
LLM_KEYS = ("llm_url", "llm_model", "llm_vision_model", "llm_think", "llm_api_key")
_LEGACY = {"llm_url": "ollama_url", "llm_model": "ollama_model", "llm_vision_model": "ollama_vision_model", "llm_think": "ollama_think"}
_ALIAS = {v: k for k, v in _LEGACY.items()}   # older clients may still send ollama_*


def _llm_defaults():
    e = os.environ.get
    return {
        "llm_url": e("LLM_BASE_URL") or e("OLLAMA_URL") or "http://localhost:11434",
        "llm_model": e("LLM_MODEL") or e("OLLAMA_MODEL") or "llama3.1",
        "llm_vision_model": e("LLM_VISION_MODEL") or e("OLLAMA_VISION_MODEL") or "",
        "llm_think": e("LLM_THINK") or e("OLLAMA_THINK") or "true",
        "llm_api_key": e("LLM_API_KEY", ""),
    }


def clean_llm_base(url):
    """A typed model address made ready to use: http:// added if missing and /v1 added when only a host and port were given."""
    u = (url or "").strip().rstrip("/")
    if u and not re.match(r"^https?://", u):
        u = "http://" + u
    if u and "/" not in u.split("//", 1)[1]:
        u += "/v1"
    return u


def get_llm(db):
    """What every model call uses: dict with base, api_key, model, vision_model, think. The key never leaves the server."""
    stored = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM settings")}
    d = _llm_defaults()
    out = {}
    for k in LLM_KEYS:
        v = stored.get(k)
        if v is None and k in _LEGACY:
            v = stored.get(_LEGACY[k])
        out[k] = d[k] if v is None or (v == "" and k != "llm_api_key" and k != "llm_vision_model") else v
    return {"base": clean_llm_base(out["llm_url"]), "api_key": out["llm_api_key"], "model": out["llm_model"],
            "vision_model": out["llm_vision_model"], "think": out["llm_think"] != "false"}


def get_settings(db):
    stored = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM settings")}
    defaults = {
        "stt_url": os.environ.get("STT_URL", ""),
        "stt_model": os.environ.get("STT_MODEL", "Systran/faster-whisper-small"),
        "linkwarden_url": os.environ.get("LINKWARDEN_URL", ""),
    }
    out = {k: stored[k] if k in stored else defaults[k] for k in SETTING_KEYS if k not in LLM_KEYS}
    d = _llm_defaults()
    llm = get_llm(db)
    out["llm_url"] = (stored.get("llm_url") or stored.get("ollama_url") or d["llm_url"])
    out["llm_model"], out["llm_vision_model"] = llm["model"], llm["vision_model"]
    out["llm_think"] = "true" if llm["think"] else "false"
    out["llm_key_set"] = bool(llm["api_key"])
    saved = lambda k: (k in stored) or (_LEGACY.get(k) in stored)
    out["llm_sources"] = {"url": "app" if saved("llm_url") else "env", "model": "app" if saved("llm_model") else "env",
                          "vision_model": "app" if saved("llm_vision_model") else "env", "key": "app" if "llm_api_key" in stored else "env"}
    out["llm_defaults"] = {"url": d["llm_url"], "model": d["llm_model"], "vision_model": d["llm_vision_model"], "key_set": bool(d["llm_api_key"])}
    return out


def set_settings(db, data):
    if not isinstance(data, dict):
        raise Invalid("A JSON object is required")
    data = {_ALIAS.get(k, k): v for k, v in data.items()}
    reset = data.get("reset") or []
    if not isinstance(reset, list):
        raise Invalid("reset must be a list")
    for key in reset:
        if key in LLM_KEYS:
            db.execute("DELETE FROM settings WHERE key IN (?, ?)", (key, _LEGACY.get(key, key)))
    for key in SETTING_KEYS + ("llm_api_key",):
        if key not in data or key in reset or data[key] is None:
            continue
        if key == "llm_think":
            data[key] = "true" if data[key] in (True, "true", "1", 1) else "false"
        value = _text(data[key], key, 500).strip()
        if key.endswith("_url") and value and not re.match(r"^https?://", value):
            raise Invalid(f"{key} must start with http:// or https://")
        if key == "llm_url" and value:
            value = clean_llm_base(value) if "/" not in value.split("//", 1)[1].rstrip("/") else value
        if key == "llm_api_key":
            db.execute("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            continue
        db.execute("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value.rstrip("/")))
    db.commit()
    return get_settings(db)


def export_all(db):
    projects = []
    for archived in (False, True):
        offset = 0
        while True:
            page = list_projects(db, archived=archived, limit=500, offset=offset)["projects"]
            projects += page
            if len(page) < 500:
                break
            offset += 500
    for p in projects:
        p["log"] = list_log(db, p["id"], limit=500)
        detailed = _stages_for(db, [p["id"]], detail=True)[p["id"]]
        p["stages"] = detailed
        p["current_stage"] = next((s for s in detailed if p["current_stage"] and s["id"] == p["current_stage"]["id"]), None)
    return {"exported_at": now(), "projects": projects}


# -------------------------------------------------------------------- import

def _stage_name(value):
    if isinstance(value, dict):
        value = value.get("name")
    return value


def _overwrite_project(db, pid, item, payload):
    """Make an existing project match the file (steps, notes and tasks are replaced; the log is kept)."""
    fields = {k: payload[k] for k in ("name", "tags", "next_step", "notes", "ongoing", "hoped_for_date") if k in payload}
    update_project(db, pid, fields, "web")
    if payload.get("stages"):
        replace_stages(db, pid, payload["stages"], payload.get("current_stage"), "web")
        _import_stage_details(db, get_project(db, pid), item.get("stages") or [], replace=True)
    elif payload.get("current_stage"):
        set_current_stage(db, pid, payload["current_stage"], "web")
    _add_log(db, pid, "Replaced from an imported file", "import", True)
    db.commit()
    return {"id": pid, "name": payload["name"].strip()}


def _import_stage_details(db, project, raw_stages, replace=False):
    by_name = {s["name"].lower(): s["id"] for s in project["stages"]}
    for raw in raw_stages:
        if not isinstance(raw, dict):
            continue
        sid = by_name.get(str(raw.get("name", "")).strip().lower())
        if sid is None:
            continue
        notes = raw.get("notes")
        if isinstance(notes, str) and (notes.strip() or replace):
            db.execute("UPDATE stages SET notes=? WHERE id=?", (notes[:MAX_TEXT], sid))
        if replace:
            db.execute("DELETE FROM stage_tasks WHERE stage_id=?", (sid,))
        tasks = raw.get("tasks") if isinstance(raw.get("tasks"), list) else []
        for i, t in enumerate(tasks):
            text = t.get("text") if isinstance(t, dict) else t
            if isinstance(text, str) and text.strip():
                done = bool(t.get("done")) if isinstance(t, dict) else False
                db.execute("INSERT INTO stage_tasks(stage_id, text, done, position) VALUES (?,?,?,?)", (sid, text.strip()[:500], int(done), i))


def import_projects(db, data, overwrite=False, area="home"):
    """Add projects from a JSON file (the export format, or a plain list).

    Existing projects are never changed or removed: a project whose name is
    already in use is skipped and reported. The listed order is kept (the first
    project in the file ends up first in "My order").
    """
    items = data.get("projects") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise Invalid('The file must contain a "projects" list')
    if len(items) > 500:
        raise Invalid("A file can hold at most 500 projects")
    created, skipped, updated = [], [], []
    for item in reversed(items):
        label = item.get("name") if isinstance(item, dict) else None
        try:
            if not isinstance(item, dict):
                raise Invalid("Each project must be an object")
            payload = {k: item[k] for k in ("name", "tags", "next_step", "notes", "ongoing", "hoped_for_date", "archived") if k in item}
            if item.get("stages"):
                if not isinstance(item["stages"], list):
                    raise Invalid("stages must be a list")
                payload["stages"] = [_stage_name(x) for x in item["stages"]]
            current = _stage_name(item.get("current_stage"))
            if current:
                payload["current_stage"] = current
            existing = None
            if overwrite and isinstance(payload.get("name"), str):
                existing = db.execute(
                    "SELECT id FROM projects WHERE archived=0 AND lower(name)=lower(?)", (payload["name"].strip(),)
                ).fetchone()
            if existing is not None:
                updated.append(_overwrite_project(db, existing["id"], item, payload))
                continue
            payload["area"] = item.get("area") or area
            project = create_project(db, payload, "web")
            if item.get("work_share") is True:
                db.execute("UPDATE projects SET work_share=1 WHERE id=?", (project["id"],))
            _import_stage_details(db, project, item.get("stages") or [])
            for entry in reversed(item.get("log") or []):
                if not isinstance(entry, dict) or not isinstance(entry.get("text"), str) or not entry["text"].strip():
                    continue
                if entry.get("auto") and entry["text"] == "Project created":
                    continue
                ts = entry.get("ts") if isinstance(entry.get("ts"), str) and len(entry["ts"]) <= 40 else now()
                db.execute(
                    "INSERT INTO log(project_id, ts, text, source, auto) VALUES (?,?,?,?,?)",
                    (project["id"], ts, entry["text"][:MAX_TEXT], "import", 1 if entry.get("auto") else 0),
                )
            db.commit()
            created.append({"id": project["id"], "name": project["name"]})
        except ServiceError as exc:
            db.rollback()
            skipped.append({"name": label if isinstance(label, str) else "(unnamed)", "reason": exc.message})
    created.reverse()
    skipped.reverse()
    updated.reverse()
    return {"created": created, "updated": updated, "skipped": skipped}


# ---------------------------------------------------------------- status updates

def apply_status(db, data, source="web", area="home"):
    """Apply "where we are" summaries written by an AI (or a person). Only adds and moves forward:
    nothing is removed and no notes are replaced. Unknown projects are created only when stages are given."""
    items = data if isinstance(data, list) else (data.get("status_updates") or data.get("projects")) if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        raise Invalid('Send {"status_updates": [ ... ]} with at least one project')
    if len(items) > 100:
        raise Invalid("At most 100 projects per update")
    return {"results": [_status_one(db, item, source, _area(area)) for item in items]}


def _loose_stage(db, pid, ref, notes):
    """Find the step an AI meant. Exact or partial name first, then the best word overlap; if nothing fits, use the
    current step (and say so) so the information is kept instead of lost."""
    stages = _stages_for(db, [pid], detail=True)[pid]
    try:
        return resolve_stage(stages, ref)
    except ServiceError:
        pass
    words = lambda t: {w for w in re.findall(r"[a-z0-9]+", str(t).lower()) if len(w) > 2}
    want = words(ref)
    scored = sorted(((len(want & words(st["name"])), i) for i, st in enumerate(stages)), reverse=True)
    if scored and scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return stages[scored[0][1]]
    cur = get_project(db, pid, log_limit=0).get("current_stage")
    cur_id = cur.get("id") if isinstance(cur, dict) else None
    pick = next((st for st in stages if st["id"] == cur_id), stages[0])
    if ref:
        notes.append(f'Step "{ref}" not found, used the current step "{pick["name"]}"')
    return pick


def _logo_and_links(db, pid, item, source, res):
    """AI updates: a logo address and links are added or changed, never removed."""
    if str(item.get("logo") or "").strip():
        try:
            update_project(db, pid, {"logo": item["logo"]}, source)
            res["changes"].append("logo")
        except ServiceError as exc:
            res["warnings"].append(f"logo: {exc}")
    raw = item.get("links")
    if isinstance(raw, (str, dict)):
        raw = [raw]
    for l in raw or []:
        url = l.get("url") if isinstance(l, dict) else l
        label = l.get("label") if isinstance(l, dict) else ""
        try:
            if add_link(db, pid, label, url, source):
                res["changes"].append(f'link {label or url}')
        except ServiceError as exc:
            res["warnings"].append(f"link: {exc}")
    db.commit()


def status_name(item):
    """The project an update entry is about. Access checks must use this too, so they can never disagree."""
    return str(item.get("project") or item.get("name") or "").strip() if isinstance(item, dict) else ""


def _status_one(db, item, source, area="home"):
    if not isinstance(item, dict):
        return {"project": "", "warnings": ["Each entry must be an object"], "changes": []}
    name = status_name(item)
    res = {"project": name, "created": False, "changes": [], "warnings": []}
    if not name:
        res["warnings"].append("An entry has no project name")
        return res
    row = db.execute("SELECT id FROM projects WHERE archived=0 AND lower(name)=lower(?)", (name,)).fetchone()
    if row is None:
        raw_stages = item.get("stages")
        if not isinstance(raw_stages, list) or not raw_stages:
            res["warnings"].append("No project with that name (add a \"stages\" list to create it)")
            return res
        names = [(s.get("name") if isinstance(s, dict) else s) for s in raw_stages]
        payload = {"name": name, "stages": names, "tags": item.get("tags") or [], "next_step": item.get("next_step") or "", "notes": item.get("overview") or item.get("notes") or "", "area": area}
        if item.get("current_stage"):
            payload["current_stage"] = item["current_stage"]
        try:
            project = create_project(db, payload, source)
            _import_stage_details(db, project, raw_stages)
            if item.get("summary"):
                add_log(db, project["id"], "Status: " + str(item["summary"]).strip(), source)
            db.commit()
        except ServiceError as exc:
            res["warnings"].append(str(exc))
            return res
        res.update(id=project["id"], created=True)
        res["changes"].append("created the project")
        _logo_and_links(db, project["id"], item, source, res)
        return res
    pid = row["id"]
    res["id"] = pid

    def attempt(label, fn):
        try:
            fn()
            res["changes"].append(label)
        except ServiceError as exc:
            res["warnings"].append(f"{label}: {exc}")

    if item.get("tags"):
        tags = item["tags"]
        have = get_project(db, pid, log_limit=0)["tags"]
        attempt("tags", lambda: update_project(db, pid, {"tags": have + [t for t in tags if str(t).lower() not in {x.lower() for x in have}]}, source))
    _logo_and_links(db, pid, item, source, res)
    if str(item.get("overview") or "").strip():
        attempt("overview", lambda: update_project(db, pid, {"notes": str(item["overview"]).strip()}, source))
    if item.get("next_step"):
        attempt("next step", lambda: update_project(db, pid, {"next_step": item["next_step"]}, source))
    for step in item.get("new_steps") or []:
        sname = (step.get("name") if isinstance(step, dict) else step) or ""
        stages = _stages_for(db, [pid])[pid]
        if not str(sname).strip() or any(s["name"].lower() == str(sname).strip().lower() for s in stages):
            continue

        def add_step(step=step, sname=sname):
            pos = None
            ref = step.get("after") if isinstance(step, dict) else None
            if ref:  # "after": "Step name" puts the new step in the right place instead of at the end
                try:
                    pos = [st["id"] for st in stages].index(_loose_stage(db, pid, ref, [])["id"]) + 1
                except (ServiceError, ValueError):
                    pos = None
            insert_stage(db, pid, sname, pos, source)
            if isinstance(step, dict):
                if (step.get("notes") or "").strip():
                    set_stage_notes(db, pid, sname, step["notes"], source)
                for t in step.get("tasks") or []:
                    add_task(db, pid, sname, t, source)

        attempt(f'new step "{sname}"', add_step)
    for item_note in item.get("step_notes") or []:
        if not isinstance(item_note, dict):
            continue

        def add_note(n=item_note):
            stage = _loose_stage(db, pid, n.get("stage"), res["warnings"])
            if str(n.get("note", "")).strip() and str(n["note"]).strip() not in (stage.get("notes") or ""):
                set_stage_notes(db, pid, stage["name"], n["note"], source, append=True)

        attempt(f'note on {item_note.get("stage")}', add_note)
    for t in item.get("new_tasks") or []:
        if not isinstance(t, dict):
            continue

        def add_new(t=t):
            stage = _loose_stage(db, pid, t.get("stage"), res["warnings"])
            text = str(t.get("text") or t.get("task") or "").strip()
            if text.lower() not in {x["text"].lower() for x in stage["tasks"]}:
                add_task(db, pid, stage["name"], text, source)

        attempt(f'task on {t.get("stage")}', add_new)
    for text in item.get("done") or []:
        def tick(text=text):
            try:
                tid = find_task(db, pid, text)
            except NotFound:
                # Work the tracker never had a task for: record it as a finished task on the current step.
                stage_ref = _loose_stage(db, pid, item.get("current_stage"), res["warnings"])["name"]
                add_task(db, pid, stage_ref, str(text).strip(), source)
                update_task(db, pid, find_task(db, pid, str(text).strip()), done=True, source=source)
                res["changes"].append(f'added finished task "{str(text).strip()}"')
                return
            if not _task_row(db, pid, tid)["done"]:
                update_task(db, pid, tid, done=True, source=source)
                res["changes"].append(f'ticked "{text}"')

        try:
            tick()
        except ServiceError as exc:
            res["warnings"].append(f'ticked "{text}": {exc}')
    if item.get("current_stage"):
        attempt("current step", lambda: set_current_stage(db, pid, item["current_stage"], source))
    if item.get("summary"):
        attempt("log entry", lambda: add_log(db, pid, "Status: " + str(item["summary"]).strip(), source))
    return res


def ai_context(db, pid=None, area=None):
    """Plain text list of projects (or one project), steps and tasks that an AI can use to match names exactly."""
    out = ["# Current projects in Tasker (use these exact names)" if pid is None else "# This project in Tasker (use these exact names)", ""]
    projects = list_projects(db, limit=500, area=area)["projects"] if pid is None else [{"id": _row(db, pid)["id"]}]
    for p in projects:
        full = get_project(db, p["id"], log_limit=0)
        out.append(f'## {full["name"]}' + (" (ongoing)" if full.get("ongoing") else ""))
        cur = full["current_stage"]["name"] if full["current_stage"] else ""
        if (full.get("notes") or "").strip():
            out.append(f'Overview: {full["notes"].strip()}')
        if full.get("next_step"):
            out.append(f'Next step: {full["next_step"]}')
        if full.get("logo") and not full["logo"].startswith("data:"):
            out.append(f'Logo: {full["logo"]}')
        elif full.get("logo"):
            out.append("Logo: (an uploaded image)")
        for l in full.get("links") or []:
            out.append(f'Link: {l["label"]} - {l["url"]}')
        for st in full["stages"]:
            mark = " <- current" if st["name"] == cur else ""
            out.append(f'- Step: {st["name"]}{mark}')
            for t in st["tasks"]:
                out.append(f'    [{"x" if t["done"] else " "}] {t["text"]}')
        out.append("")
    return "\n".join(out).rstrip() + "\n"
