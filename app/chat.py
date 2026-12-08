"""Built-in chat backed by any OpenAI-compatible model server (Ollama, LM Studio, Hermes Agent).

The model can only call the tools listed in TOOLS. There is deliberately no
tool that deletes anything, and `execute_tool` refuses any other name, so the
server (not just the model) enforces that.
"""
import base64
import json
import re
import time
import logging
from datetime import date

import requests

from . import links, service
from .linkwarden import LinkwardenError

log = logging.getLogger(__name__)
MAX_ROUNDS = 8
HISTORY_LIMIT = 60


class ChatError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


SYSTEM_PROMPT = """You are the assistant inside the owner's personal Tasker. Today is {today}.
Use the tools to read or change tracker data. Never invent projects, stages, notes or dates.
- If the owner's words could mean more than one project, or you are unsure which project they mean, ask them instead of guessing.
- To create a project, first talk through the stages with the owner and suggest tags, then call propose_project. Nothing is saved until the owner confirms the proposal shown in the chat.
- When the owner says they did something on a project, call add_log_entry with a short factual sentence.
- You cannot delete projects, log entries, notes or links. If asked, say that deleting is done in the web app (you can archive projects).
- For "what should I work on?" questions, use list_projects (for example sort by last_activity) and use only what the tracker contains: stage, next step, notes, recent activity, the ongoing flag, hoped-for dates and tags. Give a short ranked list with a one-line reason each, say when information is missing, and respect limits the owner states (a tag, time available). Only change the order through propose_reorder, which the owner must confirm.
- Each step (stage) of a project can hold notes and a checklist of tasks. When the owner plans how to do a step, use add_step_task and add_step_note. When they say a task is finished, use complete_step_task.
- A message that starts with "[Photo of notes" holds the owner's handwritten or printed notes, read from a picture by a vision model, so words may be misread (look for [?] marks and odd words). Work out what the notes are about with list_projects. If they belong to an existing project, call propose_project_update (new tasks, step notes, a next step, extra overview text). If they describe something new, call propose_project, putting any sub-steps and details in step_details. Nothing is saved until the owner confirms. Briefly say what you understood and name any words you were unsure of. If it is unclear which project they mean, ask.
- When a project is open on screen and the owner asks to adjust its steps, make the changes directly with the step tools (add_stage with notes and tasks, rename_stage, move_step, set_current_stage, add_step_task, add_step_note, complete_step_task), then say in one or two lines what you changed. For a bigger rework, say the plan in one line, then do it. Ask only when it is truly unclear. You cannot remove a step that has notes or tasks, or delete any task; tell the owner to do that in the page.
- Keep replies short and plain."""

_PROJECT = {"type": "string", "description": "Project name (or id)"}


def _tool(name, description, properties, required=()):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": list(required)},
        },
    }


TOOLS = [
    _tool(
        "list_projects",
        "List projects as compact summaries (name, tags, stage, next step, last activity). Use sort=last_activity to see what has gone quiet.",
        {
            "query": {"type": "string", "description": "Search text"},
            "tag": {"type": "string"},
            "include_archived": {"type": "boolean"},
            "sort": {"type": "string", "enum": ["order", "last_activity", "name"]},
            "limit": {"type": "integer", "description": "Default 30, maximum 100"},
        },
    ),
    _tool("get_project", "Get one project with its stages, notes and recent log entries.", {"project": _PROJECT}, ["project"]),
    _tool(
        "propose_project",
        "Propose a new project for the owner to confirm. Does not save anything by itself.",
        {
            "name": {"type": "string"},
            "stages": {"type": "array", "items": {"type": "string"}, "description": "Ordered stage names"},
            "step_details": {
                "type": "array",
                "description": "Optional notes and checklist tasks for some of the stages",
                "items": {
                    "type": "object",
                    "properties": {"stage": {"type": "string"}, "notes": {"type": "string"}, "tasks": {"type": "array", "items": {"type": "string"}}},
                },
            },
            "current_stage": {"type": "string", "description": "Name of the stage it is at now (default: first)"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "next_step": {"type": "string"},
            "notes": {"type": "string"},
            "ongoing": {"type": "boolean"},
            "hoped_for_date": {"type": "string", "description": "YYYY-MM-DD, optional"},
        },
        ["name", "stages"],
    ),
    _tool(
        "propose_project_update",
        "Propose additions to an existing project (for example from a photo of notes), for the owner to confirm. Nothing is saved until they confirm. Only adds; never removes or replaces.",
        {
            "project": _PROJECT,
            "next_step": {"type": "string", "description": "New next step, if the notes change it"},
            "add_to_notes": {"type": "string", "description": "Text to append to the project overview"},
            "step_notes": {
                "type": "array",
                "items": {"type": "object", "properties": {"stage": {"type": "string"}, "note": {"type": "string"}}},
                "description": "Text to append to the notes of a stage",
            },
            "tasks": {
                "type": "array",
                "items": {"type": "object", "properties": {"stage": {"type": "string"}, "task": {"type": "string"}}},
                "description": "Checklist tasks to add to a stage",
            },
            "log_entry": {"type": "string", "description": "Optional line for the activity log"},
        },
        ["project"],
    ),
    _tool(
        "update_project",
        "Change a project's name, tags, next step, notes, ongoing flag or hoped-for date. Only send what changes.",
        {
            "project": _PROJECT,
            "name": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}, "description": "The complete tag list"},
            "next_step": {"type": "string"},
            "notes": {"type": "string", "description": "The complete notes text"},
            "ongoing": {"type": "boolean"},
            "hoped_for_date": {"type": "string", "description": "YYYY-MM-DD or empty to clear"},
        },
        ["project"],
    ),
    _tool("add_log_entry", "Append a dated entry to a project's activity log.", {"project": _PROJECT, "text": {"type": "string"}}, ["project", "text"]),
    _tool("set_current_stage", "Set the stage a project is at (any stage, forwards or backwards).", {"project": _PROJECT, "stage": {"type": "string", "description": "Stage name or number"}}, ["project", "stage"]),
    _tool(
        "add_stage",
        "Insert a stage into a project.",
        {
            "project": _PROJECT,
            "name": {"type": "string"},
            "position": {"type": "integer", "description": "1-based position; default is the end"},
            "notes": {"type": "string", "description": "Optional notes for the new step"},
            "tasks": {"type": "array", "items": {"type": "string"}, "description": "Optional checklist tasks for the new step"},
        },
        ["project", "name"],
    ),
    _tool(
        "move_step",
        "Move a step (stage) to another position in the project.",
        {"project": _PROJECT, "stage": {"type": "string", "description": "Stage name or number"}, "position": {"type": "integer", "description": "1-based new position"}},
        ["project", "stage", "position"],
    ),
    _tool("remove_stage", "Remove a stage from a project (a project keeps at least one stage).", {"project": _PROJECT, "stage": {"type": "string"}}, ["project", "stage"]),
    _tool("rename_stage", "Rename a stage.", {"project": _PROJECT, "stage": {"type": "string"}, "new_name": {"type": "string"}}, ["project", "stage", "new_name"]),
    _tool(
        "add_step_note",
        "Add a line of notes to one step (stage) of a project. It is appended; existing notes are kept.",
        {"project": _PROJECT, "stage": {"type": "string", "description": "Stage name or number"}, "note": {"type": "string"}},
        ["project", "stage", "note"],
    ),
    _tool(
        "add_step_task",
        "Add a checklist task to one step (stage) of a project.",
        {"project": _PROJECT, "stage": {"type": "string", "description": "Stage name or number"}, "task": {"type": "string"}},
        ["project", "stage", "task"],
    ),
    _tool(
        "complete_step_task",
        "Tick off a checklist task (matched by its text) on a project.",
        {"project": _PROJECT, "task": {"type": "string", "description": "The task text, or part of it"}},
        ["project", "task"],
    ),
    _tool("archive_project", "Archive a project (hides it from the main list; it can be restored).", {"project": _PROJECT}, ["project"]),
    _tool("restore_project", "Restore an archived project.", {"project": _PROJECT}, ["project"]),
    _tool(
        "propose_reorder",
        "Propose a new manual order for some projects, for the owner to confirm.",
        {"projects": {"type": "array", "items": {"type": "string"}, "description": "Project names in the desired order"}},
        ["projects"],
    ),
    _tool("list_tags", "List the tags in use.", {}),
    _tool("get_links", "Show the Linkwarden bookmarks for a project's linked collection or tag.", {"project": _PROJECT}, ["project"]),
    _tool("add_link", "Add a bookmark to the project's Linkwarden collection or tag.", {"project": _PROJECT, "url": {"type": "string"}, "name": {"type": "string"}}, ["project", "url"]),
    _tool("snapshot_link", "Ask Linkwarden to snapshot (archive) a bookmark.", {"project": _PROJECT, "link_id": {"type": "integer"}}, ["project", "link_id"]),
]
TOOL_NAMES = {t["function"]["name"] for t in TOOLS}


def _summary(p):
    return {
        "id": p["id"],
        "name": p["name"],
        "tags": p["tags"],
        "stage": f'{p["stage_number"]} of {p["stage_count"]}: {p["current_stage"]["name"] if p["current_stage"] else ""}',
        "status": p["status"],
        "ongoing": p["ongoing"],
        "next_step": p["next_step"],
        "hoped_for_date": p["hoped_for_date"],
        "last_activity_at": p["last_activity_at"],
        "manual_order_rank": None,
    }


def _full(p):
    out = {k: p[k] for k in ("id", "name", "tags", "next_step", "notes", "ongoing", "hoped_for_date", "status", "archived", "last_activity_at")}
    out["stages"] = [
        {"name": s["name"], "notes": s.get("notes", ""), "tasks": [{"text": t["text"], "done": t["done"]} for t in s.get("tasks", [])]}
        for s in p["stages"]
    ]
    out["current_stage"] = p["current_stage"]["name"] if p["current_stage"] else None
    out["linkwarden"] = p["linkwarden_ref"]
    out["recent_log"] = [{"ts": e["ts"], "text": e["text"]} for e in p.get("log", [])[:10]]
    return out


def _clean_step_details(raw, stage_names):
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        stage = service.resolve_stage([{"name": n} for n in stage_names], item.get("stage"))["name"]
        notes = service._text(item.get("notes"), "notes")
        tasks = [service._text(t, "task", 500).strip() for t in (item.get("tasks") or []) if isinstance(t, str) and t.strip()]
        if notes.strip() or tasks:
            out.append({"name": stage, "notes": notes, "tasks": tasks})
    return out


def _pid(db, ref, include_archived=False):
    return service.find_project(db, ref, include_archived)["id"]


def _proposal(db, conversation_id, kind, payload):
    pid = db.execute(
        "INSERT INTO proposals(conversation_id, kind, payload, created_at) VALUES (?,?,?,?)",
        (conversation_id, kind, json.dumps(payload), service.now()),
    ).lastrowid
    db.commit()
    return pid


def execute_tool(db, conversation_id, name, args):
    """Run one tool. Returns (result, display_text). Never raises."""
    if name not in TOOL_NAMES:
        return {"error": f"Unknown tool: {name}"}, None
    if not isinstance(args, dict):
        args = {}
    try:
        return _run(db, conversation_id, name, args)
    except service.ServiceError as exc:
        return {"error": exc.message, **exc.extra}, None
    except LinkwardenError as exc:
        return {"error": exc.message}, None
    except Exception:  # pragma: no cover - defensive
        log.exception("tool %s failed", name)
        db.rollback()
        return {"error": "Internal error while running that action"}, None


def _run(db, cid, name, a):
    S = service
    if name == "list_projects":
        limit = a.get("limit") if isinstance(a.get("limit"), int) else 30
        res = S.list_projects(
            db,
            tag=a.get("tag") or None,
            archived=bool(a.get("include_archived")),
            q=a.get("query") or None,
            sort=a.get("sort") or "order",
            limit=min(max(limit, 1), 100),
        )
        items = []
        for rank, p in enumerate(res["projects"], start=1):
            s = _summary(p)
            if (a.get("sort") or "order") == "order":
                s["manual_order_rank"] = rank
            else:
                s.pop("manual_order_rank")
            items.append(s)
        return {"total": res["total"], "projects": items}, None
    if name == "get_project":
        return _full(S.get_project(db, _pid(db, a.get("project"), True), log_limit=10)), None
    if name == "propose_project":
        payload = {
            "name": a.get("name"),
            "stages": a.get("stages"),
            "current_stage": a.get("current_stage") or None,
            "tags": a.get("tags") or [],
            "next_step": a.get("next_step") or "",
            "notes": a.get("notes") or "",
            "ongoing": bool(a.get("ongoing")),
            "hoped_for_date": a.get("hoped_for_date") or None,
        }
        # Validate now so the owner is never shown a proposal that cannot be saved.
        S._text(payload["name"], "name", S.MAX_NAME, required=True)
        stage_names = S._clean_stage_names(payload["stages"])
        S._clean_tags(payload["tags"])
        S._date(payload["hoped_for_date"])
        if db.execute("SELECT 1 FROM projects WHERE archived=0 AND lower(name)=lower(?)", (payload["name"].strip(),)).fetchone():
            raise S.Conflict(f'A project named "{payload["name"]}" already exists')
        payload["stages"] = stage_names
        payload["step_details"] = _clean_step_details(a.get("step_details"), stage_names)
        pid = _proposal(db, cid, "project", payload)
        return (
            {"status": "proposed", "proposal_id": pid, "note": "Shown to the owner for confirmation. Not saved yet."},
            f'Proposed new project "{payload["name"].strip()}" (waiting for your confirmation)',
        )
    if name == "propose_project_update":
        pid = _pid(db, a.get("project"))
        project = S.get_project(db, pid, log_limit=0)
        stages = project["stages"]
        payload = {"project_id": pid, "project": project["name"]}
        if (a.get("next_step") or "").strip():
            payload["next_step"] = S._text(a["next_step"], "next_step").strip()
        if (a.get("add_to_notes") or "").strip():
            payload["add_to_notes"] = S._text(a["add_to_notes"], "notes").strip()
        if (a.get("log_entry") or "").strip():
            payload["log_entry"] = S._text(a["log_entry"], "text").strip()
        payload["step_notes"] = [
            {"stage": S.resolve_stage(stages, i.get("stage"))["name"], "note": S._text(i.get("note"), "notes", required=True).strip()}
            for i in (a.get("step_notes") or []) if isinstance(i, dict)
        ]
        payload["tasks"] = [
            {"stage": S.resolve_stage(stages, i.get("stage"))["name"], "task": S._text(i.get("task"), "task", 500, required=True).strip()}
            for i in (a.get("tasks") or []) if isinstance(i, dict)
        ]
        if not any(payload.get(k) for k in ("next_step", "add_to_notes", "log_entry", "step_notes", "tasks")):
            raise S.Invalid("Nothing to add: give next_step, add_to_notes, step_notes, tasks or log_entry")
        pr = _proposal(db, cid, "update", payload)
        return (
            {"status": "proposed", "proposal_id": pr, "note": "Shown to the owner for confirmation. Nothing is saved yet."},
            f'Proposed additions to "{project["name"]}" (waiting for your confirmation)',
        )
    if name == "update_project":
        pid = _pid(db, a.get("project"))
        fields = {k: a[k] for k in ("name", "tags", "next_step", "notes", "ongoing", "hoped_for_date") if k in a}
        p = S.update_project(db, pid, fields, "chat")
        return {"ok": True, "project": p["name"]}, f'Updated "{p["name"]}": ' + ", ".join(fields)
    if name == "add_log_entry":
        pid = _pid(db, a.get("project"))
        S.add_log(db, pid, a.get("text"), "chat")
        pname = db.execute("SELECT name FROM projects WHERE id=?", (pid,)).fetchone()[0]
        return {"ok": True, "project": pname}, f'Added a log entry to "{pname}"'
    if name == "set_current_stage":
        pid = _pid(db, a.get("project"))
        p = S.set_current_stage(db, pid, a.get("stage"), "chat")
        return {"ok": True, "current_stage": p["current_stage"]["name"]}, f'"{p["name"]}" is now at: {p["current_stage"]["name"]}'
    if name == "add_stage":
        pid = _pid(db, a.get("project"))
        pos = a.get("position")
        pos = pos - 1 if isinstance(pos, int) and not isinstance(pos, bool) else None
        p = S.insert_stage(db, pid, a.get("name"), pos, "chat")
        new = next(st for st in p["stages"] if st["name"].lower() == str(a.get("name")).strip().lower())
        if (a.get("notes") or "").strip():
            S.set_stage_notes(db, pid, new["name"], a["notes"], "chat")
        for t in a.get("tasks") or []:
            if isinstance(t, str) and t.strip():
                S.add_task(db, pid, new["name"], t, "chat")
        p = S.get_project(db, pid, log_limit=0)
        return {"ok": True, "stages": [s["name"] for s in p["stages"]]}, f'Added stage "{a.get("name")}" to "{p["name"]}"'
    if name == "move_step":
        pid = _pid(db, a.get("project"))
        pos = a.get("position")
        if not isinstance(pos, int) or isinstance(pos, bool):
            raise S.Invalid("position must be a number")
        p = S.move_stage(db, pid, a.get("stage"), pos - 1, "chat")
        return {"ok": True, "stages": [s["name"] for s in p["stages"]]}, f'Moved a step in "{p["name"]}"'
    if name == "remove_stage":
        pid = _pid(db, a.get("project"))
        target = S.resolve_stage(S.get_project(db, pid, log_limit=0)["stages"], a.get("stage"))
        if (target.get("notes") or "").strip() or target.get("tasks"):
            raise S.Invalid("That step has notes or tasks, so only the owner can remove it from the project page. Tell them.")
        p = S.remove_stage(db, pid, a.get("stage"), "chat")
        return {"ok": True, "stages": [s["name"] for s in p["stages"]]}, f'Removed a stage from "{p["name"]}"'
    if name == "rename_stage":
        pid = _pid(db, a.get("project"))
        p = S.rename_stage(db, pid, a.get("stage"), a.get("new_name"), "chat")
        return {"ok": True, "stages": [s["name"] for s in p["stages"]]}, f'Renamed a stage in "{p["name"]}"'
    if name == "add_step_note":
        pid = _pid(db, a.get("project"))
        p = S.set_stage_notes(db, pid, a.get("stage"), a.get("note"), "chat", append=True)
        return {"ok": True}, f'Added a step note to "{p["name"]}"'
    if name == "add_step_task":
        pid = _pid(db, a.get("project"))
        p = S.add_task(db, pid, a.get("stage"), a.get("task"), "chat")
        return {"ok": True}, f'Added a task to "{p["name"]}"'
    if name == "complete_step_task":
        pid = _pid(db, a.get("project"))
        p = S.update_task(db, pid, S.find_task(db, pid, a.get("task")), done=True, source="chat")
        return {"ok": True}, f'Ticked off a task on "{p["name"]}"'
    if name == "archive_project":
        p = S.archive_project(db, _pid(db, a.get("project")), "chat")
        return {"ok": True}, f'Archived "{p["name"]}"'
    if name == "restore_project":
        p = S.restore_project(db, _pid(db, a.get("project"), True), "chat")
        return {"ok": True}, f'Restored "{p["name"]}"'
    if name == "propose_reorder":
        names = a.get("projects")
        if not isinstance(names, list) or len(names) < 2:
            raise S.Invalid("projects must list at least two project names")
        ids, labels = [], []
        for n in names:
            row = S.find_project(db, n)
            if row["id"] not in ids:
                ids.append(row["id"])
                labels.append(row["name"])
        pid = _proposal(db, cid, "reorder", {"ids": ids, "names": labels})
        return (
            {"status": "proposed", "proposal_id": pid, "note": "Shown to the owner for confirmation. The order has not changed."},
            "Proposed a new order (waiting for your confirmation)",
        )
    if name == "list_tags":
        return {"tags": S.list_tags(db)}, None
    if name == "get_links":
        return links.get_links(db, _pid(db, a.get("project"))), None
    if name == "add_link":
        pid = _pid(db, a.get("project"))
        link = links.add_link(db, pid, a.get("url"), a.get("name"), "chat")
        return {"ok": True, "link": link}, f'Added a link: {link["name"]}'
    if name == "snapshot_link":
        res = links.snapshot_link(db, _pid(db, a.get("project")), a.get("link_id"))
        return res, "Asked Linkwarden to snapshot the link"
    return {"error": f"Unknown tool: {name}"}, None  # pragma: no cover


# ------------------------------------------------------------- conversations

def create_conversation(db, title="New chat", project_id=None):
    stamp = service.now()
    cid = db.execute(
        "INSERT INTO conversations(title, created_at, updated_at, project_id) VALUES (?,?,?,?)", (title, stamp, stamp, project_id)
    ).lastrowid
    db.commit()
    return cid


def project_conversation(db, project_id):
    """The chat that belongs to a project: the most recent one, or a new one."""
    project = db.execute("SELECT name FROM projects WHERE id=?", (project_id,)).fetchone()
    if project is None:
        raise service.NotFound("Project not found")
    row = db.execute("SELECT id FROM conversations WHERE project_id=? ORDER BY updated_at DESC, id DESC LIMIT 1", (project_id,)).fetchone()
    return row["id"] if row else create_conversation(db, project["name"], project_id)


def list_conversations(db):
    rows = db.execute("SELECT id, title, updated_at, project_id FROM conversations ORDER BY updated_at DESC, id DESC LIMIT 100").fetchall()
    return [dict(r) for r in rows]


def get_conversation(db, cid):
    conv = db.execute("SELECT id, title, updated_at, project_id FROM conversations WHERE id=?", (cid,)).fetchone()
    if conv is None:
        raise service.NotFound("Conversation not found")
    messages = []
    for r in db.execute("SELECT id, role, content, display, ts, thinking FROM messages WHERE conversation_id=? ORDER BY id", (cid,)):
        if r["role"] in ("user", "assistant") and (r["content"].strip() or r["thinking"]):
            m = {"id": r["id"], "role": r["role"], "text": r["content"], "ts": r["ts"]}
            if r["thinking"]:
                m["thinking"] = r["thinking"]
            messages.append(m)
        elif r["role"] == "tool" and r["display"]:
            messages.append({"id": r["id"], "role": "action", "text": r["display"], "ts": r["ts"]})
    proposals = []
    for r in db.execute("SELECT id, kind, payload, status, result FROM proposals WHERE conversation_id=? ORDER BY id", (cid,)):
        proposals.append({"id": r["id"], "kind": r["kind"], "payload": json.loads(r["payload"]), "status": r["status"], "result": json.loads(r["result"]) if r["result"] else None})
    return {"id": conv["id"], "title": conv["title"], "project_id": conv["project_id"], "messages": messages, "proposals": proposals}


def _store(db, cid, role, content="", tool_calls=None, tool_name=None, display=None, thinking=None):
    db.execute(
        "INSERT INTO messages(conversation_id, role, content, tool_calls, tool_name, display, ts, thinking) VALUES (?,?,?,?,?,?,?,?)",
        (cid, role, content or "", json.dumps(tool_calls) if tool_calls else None, tool_name, display, service.now(), thinking or None),
    )
    db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (service.now(), cid))
    db.commit()


def _history(db, cid):
    rows = db.execute("SELECT role, content, tool_calls, tool_name FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?", (cid, HISTORY_LIMIT)).fetchall()
    rows = list(reversed(rows))
    while rows and rows[0]["role"] == "tool":
        rows.pop(0)
    out = []
    for r in rows:
        if r["role"] == "assistant":
            m = {"role": "assistant", "content": r["content"]}
            if r["tool_calls"]:
                m["tool_calls"] = json.loads(r["tool_calls"])
            out.append(m)
        elif r["role"] == "tool":
            out.append({"role": "tool", "content": r["content"], "tool_name": r["tool_name"]})
        else:
            out.append({"role": "user", "content": r["content"]})
    return out


def _error_text(resp):
    try:
        e = resp.json().get("error", "")
        return str(e.get("message", "") if isinstance(e, dict) else e).lower()
    except (ValueError, AttributeError):
        return ""


_THINK_TAGS = re.compile(r"<think>(.*?)</think>", re.S)


def _split_thinking(msg):
    """Return (content, thinking), also handling models that put <think> tags in the text."""
    content = msg.get("content") or ""
    thinking = (msg.get("thinking") or "").strip()
    found = _THINK_TAGS.findall(content)
    if found:
        content = _THINK_TAGS.sub("", content)
        thinking = (thinking + "\n" + "\n".join(f.strip() for f in found)).strip()
    return content.strip(), thinking


def _viewing_note(name):
    if not name:
        return ""
    return (
        f'\n- The owner has the project "{name}" open on screen right now. "This project", "it" and "go deeper" mean that project: '
        "use it for tools unless they name another, and help them think through its steps, tasks and notes in detail."
    )


def _headers(key):
    h = {"Content-Type": "application/json"}
    if key:
        h["Authorization"] = f"Bearer {key}"
    return h


def _to_openai(messages):
    """Our stored history (Ollama-style) as OpenAI chat messages: tool calls get ids and JSON-text arguments, and each
    tool result is tied to the call it answers."""
    out, pending, n = [], [], 0
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                fn = c.get("function", {}) if isinstance(c, dict) else {}
                args = fn.get("arguments", {})
                n += 1
                cid = f"call_{n}"
                pending.append(cid)
                calls.append({"id": cid, "type": "function", "function": {"name": fn.get("name", ""), "arguments": args if isinstance(args, str) else json.dumps(args)}})
            out.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": pending.pop(0) if pending else f"call_{n}", "content": m["content"]})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def _from_openai(msg):
    """An OpenAI reply message as the (content, thinking, tool_calls) dict the rest of the chat code uses."""
    calls = []
    for c in msg.get("tool_calls") or []:
        fn = c.get("function", {}) if isinstance(c, dict) else {}
        args = fn.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except ValueError:
                args = {}
        calls.append({"function": {"name": fn.get("name", ""), "arguments": args if isinstance(args, dict) else {}}})
    out = {"role": "assistant", "content": msg.get("content") or "", "thinking": msg.get("reasoning_content") or msg.get("reasoning") or ""}
    if calls:
        out["tool_calls"] = calls
    return out


def _post_llm(llm, body, timeout=300):
    """POST /chat/completions. Thinking is only switched off (reasoning_effort none) when asked; a server that rejects
    that option gets the request again without it."""
    url = llm["base"] + "/chat/completions"
    try:
        resp = requests.post(url, json=body, headers=_headers(llm["api_key"]), timeout=timeout)
        if resp.status_code == 400 and "reasoning_effort" in body and "reasoning" in _error_text(resp):
            body = {k: v for k, v in body.items() if k != "reasoning_effort"}
            resp = requests.post(url, json=body, headers=_headers(llm["api_key"]), timeout=timeout)
    except requests.RequestException as exc:
        raise ChatError(f"Could not reach the model server at {llm['base']} ({type(exc).__name__}). Check that it is running and the address in Settings.")
    return resp


def _ollama(settings, messages, viewing=None):
    llm = settings
    body = {
        "model": llm["model"],
        "messages": [{"role": "system", "content": SYSTEM_PROMPT.format(today=date.today().isoformat()) + _viewing_note(viewing)}] + _to_openai(messages),
        "tools": TOOLS,
        "stream": False,
    }
    if not llm["think"]:
        body["reasoning_effort"] = "none"
    resp = _post_llm(llm, body)
    if resp.status_code in (401, 403):
        raise ChatError("The model server refused the API key. Check the key in Settings.")
    if resp.status_code == 404:
        raise ChatError(f'The model server does not know the model "{llm["model"]}" (or the address is wrong: it should end in /v1). Check Settings.')
    if resp.status_code >= 400:
        detail = _error_text(resp)
        if "tool" in detail:
            raise ChatError(f'The model "{llm["model"]}" does not support tool calling. Pick a model that does in Settings.')
        raise ChatError(f"The model server returned an error (HTTP {resp.status_code}). {detail}".strip())
    try:
        return _from_openai(resp.json()["choices"][0]["message"])
    except (ValueError, KeyError, IndexError, TypeError):
        raise ChatError("The model server sent a reply the app could not read")


VISION_PROMPT = (
    "Transcribe this photo of notes exactly as written, line by line, keeping the order and any arrows or "
    "indentation as plain text. If a word is unclear, give your best guess followed by [?]. "
    "Output only the transcription, nothing else."
)
MAX_IMAGES = 3
MAX_IMAGE_BYTES = 8 * 1024 * 1024


def _clean_images(raw):
    if raw in (None, []):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_IMAGES:
        raise service.Invalid(f"Send at most {MAX_IMAGES} pictures")
    out = []
    for item in raw:
        if not isinstance(item, str):
            raise service.Invalid("A picture must be base64 text")
        b64 = item.split(",", 1)[1] if item.startswith("data:") else item
        try:
            data = base64.b64decode(b64, validate=True)
        except ValueError:
            raise service.Invalid("A picture could not be read")
        if len(data) > MAX_IMAGE_BYTES:
            raise service.Invalid("A picture is too large (maximum 8 MB)")
        if not (data.startswith(b"\xff\xd8\xff") or data.startswith(b"\x89PNG") or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")):
            raise service.Invalid("Only JPEG, PNG or WebP pictures are supported")
        out.append(b64)
    return out


def _mime(b64):
    return "image/png" if b64.startswith("iVBO") else "image/webp" if b64.startswith("UklG") else "image/jpeg"


def _transcribe(llm, images):
    model = llm.get("vision_model") or llm["model"]
    content = [{"type": "text", "text": VISION_PROMPT}] + [{"type": "image_url", "image_url": {"url": "data:" + _mime(b) + ";base64," + b}} for b in images]
    body = {"model": model, "messages": [{"role": "user", "content": content}], "stream": False, "reasoning_effort": "none"}
    resp = _post_llm(llm, body)
    if resp.status_code in (401, 403):
        raise ChatError("The model server refused the API key. Check the key in Settings.")
    if resp.status_code == 404:
        raise ChatError(f'The model server does not know the model "{model}". Set a vision model in Settings.')
    if resp.status_code >= 400:
        detail = _error_text(resp)
        if "image" in detail or "vision" in detail or "multimodal" in detail:
            raise ChatError(f'The model "{model}" cannot read pictures. Set a vision model in Settings (one that can see images).')
        raise ChatError(f"The model server returned an error reading the picture (HTTP {resp.status_code}). {detail}".strip())
    try:
        text = _split_thinking(_from_openai(resp.json()["choices"][0]["message"]))[0]
    except (ValueError, KeyError, IndexError, TypeError):
        raise ChatError("The model server sent a reply the app could not read")
    if not text:
        raise ChatError("The model could not read any text in the picture. Try a clearer, closer photo.")
    return text


def list_models(db, url=None, api_key=None):
    """The "Get models" button: which models the server typed on the page offers. Needs no valid model name."""
    llm = service.get_llm(db)
    base = service.clean_llm_base(url) if url and url.strip() else llm["base"]
    key = api_key.strip() if isinstance(api_key, str) else llm["api_key"]
    if not base:
        return {"models": [], "error": "No address set."}
    try:
        r = requests.get(base + "/models", headers=_headers(key), timeout=8)
        if r.status_code in (401, 403):
            return {"models": [], "error": f"The server refused the key (HTTP {r.status_code})."}
        if r.status_code >= 400:
            return {"models": [], "error": f"The server answered with an error (HTTP {r.status_code}). Check that the address ends in /v1."}
        data = r.json()
        items = data.get("data") if isinstance(data, dict) else data
        names = sorted({str(m.get("id")) for m in (items or []) if isinstance(m, dict) and m.get("id")})[:500]
    except requests.Timeout:
        return {"models": [], "error": "The server did not answer in time."}
    except (requests.RequestException, ValueError) as exc:
        return {"models": [], "error": f"Could not connect: {type(exc).__name__}. Is the server running and reachable from here?"}
    return {"models": names, "error": None if names else "The server answered but lists no models. Load one first."}


def test_connection(db, url=None, api_key=None, model=None):
    """Settings > Test connection, with the values typed on the page (anything left out comes from the saved settings):
    reachable, the model exists, and a tiny request comes back as valid JSON."""
    llm = service.get_llm(db)
    base = service.clean_llm_base(url) if url and url.strip() else llm["base"]
    key = api_key.strip() if isinstance(api_key, str) else llm["api_key"]
    model = model.strip() if isinstance(model, str) and model.strip() else llm["model"]
    out = {"reachable": False, "models": [], "model_found": None, "json_ok": False, "error": None, "seconds": None, "url": base, "model": model}
    t0 = time.time()
    if not base:
        out["error"] = "No address set."
        return out
    try:
        r = requests.get(base + "/models", headers=_headers(key), timeout=8)
        if r.status_code in (401, 403):
            out["error"] = f"The server refused the key (HTTP {r.status_code})."
            return out
        if r.status_code == 404:
            pass    # some servers have no model list; the chat request below decides
        elif r.status_code >= 400:
            out["error"] = f"The server answered with an error (HTTP {r.status_code})."
            return out
        else:
            data = r.json()
            items = data.get("data") if isinstance(data, dict) else data
            names = sorted({str(m.get("id")) for m in (items or []) if isinstance(m, dict) and m.get("id")})[:500]
            out.update(reachable=True, models=names, model_found=(model in names or (":" not in model and model + ":latest" in names)) if names else None)
            if out["model_found"] is False:
                out["error"] = f'The server does not list a model called "{model}". Pick one from the list.'
                return out
    except requests.Timeout:
        out["error"] = "The server did not answer in time."
        return out
    except (requests.RequestException, ValueError) as exc:
        out["error"] = f"Could not connect: {type(exc).__name__}. Is the server running and reachable from here?"
        return out
    finally:
        out["seconds"] = round(time.time() - t0, 1)
    try:
        body = {"model": model, "stream": False, "max_tokens": 200, "reasoning_effort": "none",
                "messages": [{"role": "user", "content": 'Reply with only this JSON and nothing else: {"ok": true}'}]}
        resp = _post_llm({"base": base, "api_key": key}, body, timeout=180)
        if resp.status_code >= 400:
            out["error"] = f"The server answered with an error (HTTP {resp.status_code}). {_error_text(resp)}".strip()
        else:
            out["reachable"] = True
            text = _split_thinking(_from_openai(resp.json()["choices"][0]["message"]))[0]
            a, b = text.find("{"), text.rfind("}")
            try:
                out["json_ok"] = a >= 0 and json.loads(text[a:b + 1]).get("ok") is True
            except ValueError:
                out["json_ok"] = False
            if not out["json_ok"]:
                out["error"] = "The model answered, but not with valid JSON. The chat may misbehave with this model."
    except ChatError as exc:
        out["error"] = exc.message
    except (ValueError, KeyError, IndexError, TypeError):
        out["error"] = "The server sent a reply the app could not read."
    out["seconds"] = round(time.time() - t0, 1)
    return out


def send_message(db, cid, text, images=None, project_id=None):
    images = _clean_images(images)
    text = service._text(text, "message", 4000, required=not images).strip()
    conv = db.execute("SELECT title, project_id FROM conversations WHERE id=?", (cid,)).fetchone()
    if conv is None:
        raise service.NotFound("Conversation not found")
    settings = service.get_llm(db)
    if images:
        # Read the picture first. A failure leaves the conversation untouched.
        transcript = _transcribe(settings, images)
        text = "[Photo of notes, read by a vision model]\n" + transcript + (f"\n\nWhat I want: {text}" if text else "")
    if conv["title"] == "New chat":
        db.execute("UPDATE conversations SET title=? WHERE id=?", ("Photo of notes" if images else text[:60], cid))
    _store(db, cid, "user", text)
    viewing = None
    if conv["project_id"]:
        project_id = conv["project_id"]
    if isinstance(project_id, int) and not isinstance(project_id, bool):
        row = db.execute("SELECT name FROM projects WHERE id=?", (project_id,)).fetchone()
        viewing = row["name"] if row else None
    for _ in range(MAX_ROUNDS):
        msg = _ollama(settings, _history(db, cid), viewing)
        calls = msg.get("tool_calls") or []
        content, thinking = _split_thinking(msg)
        _store(db, cid, "assistant", content, calls, thinking=thinking)
        if not calls:
            break
        for call in calls:
            fn = call.get("function", {}) if isinstance(call, dict) else {}
            name, args = fn.get("name", ""), fn.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            result, display = execute_tool(db, cid, name, args)
            _store(db, cid, "tool", json.dumps(result), tool_name=name, display=display)
    else:
        _store(db, cid, "assistant", "I stopped because that took too many steps. Try asking in smaller pieces.")
    return get_conversation(db, cid)


def _apply_update(db, payload):
    pid = payload["project_id"]
    S = service
    project = S.get_project(db, pid, log_limit=0)
    fields = {}
    if payload.get("next_step"):
        fields["next_step"] = payload["next_step"]
    if payload.get("add_to_notes"):
        old = project["notes"].rstrip()
        fields["notes"] = (old + "\n\n" + payload["add_to_notes"]) if old else payload["add_to_notes"]
    if fields:
        S.update_project(db, pid, fields, "chat")
    for item in payload.get("step_notes") or []:
        S.set_stage_notes(db, pid, item["stage"], item["note"], "chat", append=True)
    for item in payload.get("tasks") or []:
        S.add_task(db, pid, item["stage"], item["task"], "chat")
    if payload.get("log_entry"):
        S.add_log(db, pid, payload["log_entry"], "chat")
    return {"project_id": pid, "name": project["name"]}


def resolve_proposal(db, proposal_id, confirm, area=None):
    row = db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
    if row is None:
        raise service.NotFound("Proposal not found")
    if row["status"] != "pending":
        raise service.Conflict("That proposal was already handled")
    payload = json.loads(row["payload"])
    result = None
    if confirm:
        if row["kind"] == "project":
            p = service.create_project(db, {**payload, "area": area}, "chat")
            service._import_stage_details(db, p, payload.get("step_details") or [])
            db.execute("UPDATE conversations SET project_id=? WHERE id=? AND project_id IS NULL", (p["id"], row["conversation_id"]))
            db.commit()
            result = {"project_id": p["id"], "name": p["name"]}
        elif row["kind"] == "update":
            result = _apply_update(db, payload)
        else:
            service.reorder(db, payload["ids"])
            result = {"ids": payload["ids"]}
    db.execute(
        "UPDATE proposals SET status=?, result=? WHERE id=?",
        ("confirmed" if confirm else "dismissed", json.dumps(result) if result else None, proposal_id),
    )
    db.commit()
    return {"status": "confirmed" if confirm else "dismissed", "result": result}
