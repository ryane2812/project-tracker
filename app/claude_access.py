"""The Claude connector: an MCP server (JSON-RPC over HTTP) with its own tokens.

These tokens work here and nowhere else. There are two:

  CLAUDE_TOKEN       home Claude: projects with "Claude can edit" ticked, plus ones it creates (ticked for it).
  WORK_CLAUDE_TOKEN  work Claude: Work projects, plus Home projects with "Share with work Claude" ticked.
                     Projects it creates go in Work. It only works while the web page has a password.

Everything else behaves as if it did not exist. Nothing here can delete anything, change settings, export data or
open the chat.
"""
import hmac
import json

from flask import Blueprint, current_app, jsonify, request

from . import auth, service
from .db import get_db

bp = Blueprint("claude", __name__)
SERVER = {"name": "tasker", "version": "1.0.0"}
SOURCE = "api"

UPDATE_SCHEMA = {
    "type": "object",
    "description": "One status entry, the same JSON as the Tasker AI instructions. `project` is required. To create a "
                   "project include `stages` (each with tasks and notes) and an `overview`. To update, use done, new_tasks, "
                   "step_notes, new_steps (with `after`), current_stage, next_step, summary, overview, tags, logo, links.",
    "properties": {
        "project": {"type": "string"},
        "overview": {"type": "string"},
        "summary": {"type": "string"},
        "current_stage": {"type": "string"},
        "next_step": {"type": "string"},
        "stages": {"type": "array", "items": {}},
        "done": {"type": "array", "items": {"type": "string"}},
        "new_tasks": {"type": "array", "items": {"type": "object"}},
        "step_notes": {"type": "array", "items": {"type": "object"}},
        "new_steps": {"type": "array", "items": {}},
        "tags": {"type": "array", "items": {"type": "string"}},
        "logo": {"type": "string", "description": "Address (https://...) of an image to use as the project logo, for example the app's own icon."},
        "links": {"type": "array", "description": "Web addresses to add to the project, for example where the app runs. Added only, never removed.", "items": {"type": "object", "properties": {"label": {"type": "string"}, "url": {"type": "string"}}, "required": ["url"]}},
    },
    "required": ["project"],
}
TOOLS = [
    {"name": "list_projects", "description": "List the Tasker projects shared with you: name, current step, next step and overview.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_project", "description": "Read one shared project: overview, steps with their tasks (done or not), current step and next step. "
     "Use it before updating so you can use the exact names.",
     "inputSchema": {"type": "object", "properties": {"project": {"type": "string"}}, "required": ["project"]}},
    {"name": "tasker_update", "description": "Create a new Tasker project (include `stages`) or update one that is shared with you. Send one "
     "entry per project, or several in `updates`. Updates only add and move forward; nothing is ever deleted.",
     "inputSchema": {"type": "object", "properties": {"update": UPDATE_SCHEMA, "updates": {"type": "array", "items": UPDATE_SCHEMA}}}},
]


# Which projects each token can see. Fixed SQL, never built from input.
VISIBLE = {"home": "ai_access=1", "work": "(area='work' OR work_share=1)"}


def work_access_problem(db):
    """Why work Claude is switched off, or None when it works. An empty token simply means off."""
    token = current_app.config.get("WORK_CLAUDE_TOKEN", "")
    if not token:
        return "not set"
    if token in (current_app.config.get("CLAUDE_TOKEN"), current_app.config.get("API_TOKEN")):
        return "same as another token"
    if not auth.password_set(db):
        return "no web password"
    return None


def _who():
    """"home", "work" or None for the bearer token of this request."""
    header = request.headers.get("Authorization", "")
    given = header[7:] if header.lower().startswith("bearer ") else ""
    if not given:
        return None
    matches = lambda token: bool(token) and hmac.compare_digest(given.encode(), token.encode())
    work = current_app.config.get("WORK_CLAUDE_TOKEN", "")
    if matches(work):
        # never fall through to home access with the token that lives on the work computer
        return "work" if work_access_problem(get_db()) is None else None
    return "home" if matches(current_app.config.get("CLAUDE_TOKEN", "")) else None


def _shared(db, who):
    return db.execute(f"SELECT id, name FROM projects WHERE {VISIBLE[who]} AND archived=0 ORDER BY sort_order, id").fetchall()


def _find_shared(db, who, name):
    return db.execute(f"SELECT id FROM projects WHERE {VISIBLE[who]} AND archived=0 AND lower(name)=lower(?)",
                      (str(name or "").strip(),)).fetchone()


def tool_list(db, who, args):
    out = []
    for r in _shared(db, who):
        p = service.get_project(db, r["id"], log_limit=0)
        out.append({"project": p["name"], "current_step": (p["current_stage"] or {}).get("name"), "next_step": p["next_step"],
                    "overview": p["notes"], "status": p["status"]})
    return json.dumps(out, ensure_ascii=False, indent=1) if out else "No projects are shared with you yet. You can create one with tasker_update."


def tool_get(db, who, args):
    row = _find_shared(db, who, args.get("project"))
    if row is None:
        return "No shared project with that name. Use list_projects to see what is shared."
    return service.ai_context(db, row["id"])


def tool_update(db, who, args):
    entries = list(args.get("updates") or [])
    if isinstance(args.get("update"), dict):
        entries.insert(0, args["update"])
    if not entries:
        return "Send `update` (one entry) or `updates` (a list)."
    lines = []
    for item in entries[:20]:
        name = service.status_name(item)
        taken = db.execute("SELECT 1 FROM projects WHERE archived=0 AND lower(name)=lower(?)", (name,)).fetchone()
        if name and taken is not None and _find_shared(db, who, name) is None:
            lines.append(f'{name}: that name is already used by a project that is not shared with you. Choose a different name.')
            continue
        res = service.apply_status(db, {"status_updates": [item]}, SOURCE, area=who)["results"][0]
        if who == "home" and res.get("created") and res.get("id"):
            db.execute("UPDATE projects SET ai_access=1 WHERE id=?", (res["id"],))
            db.commit()
        text = f'{res.get("project") or name or "(no name)"}: ' + (", ".join(res["changes"]) or "nothing changed")
        if res["warnings"]:
            text += "\nWarnings: " + "; ".join(res["warnings"])
        lines.append(text)
    return "\n".join(lines)


HANDLERS = {"list_projects": tool_list, "get_project": tool_get, "tasker_update": tool_update}


def _rpc(db, who, msg):
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:  # a notification: no reply
        return None

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code, message):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}

    if method == "initialize":
        return ok({"protocolVersion": params.get("protocolVersion") or "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": SERVER,
                   "instructions": "Tasker tracks the user's projects. You can only see projects the user shared with you, plus ones you create."})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        fn = HANDLERS.get(params.get("name"))
        if fn is None:
            return err(-32602, "Unknown tool")
        try:
            text, is_error = fn(db, who, params.get("arguments") or {}), False
        except service.ServiceError as exc:
            text, is_error = exc.message, True
        return ok({"content": [{"type": "text", "text": text}], "isError": is_error})
    return err(-32601, "Method not found")


@bp.post("")
@bp.post("/")
def rpc():
    who = _who()
    if who is None:
        return jsonify(error="unauthorized", message="A valid Claude token is required"), 401
    body = request.get_json(silent=True)
    db = get_db()
    if isinstance(body, list):
        replies = [r for r in (_rpc(db, who, m) for m in body) if r is not None]
        return (jsonify(replies), 200) if replies else ("", 202)
    reply = _rpc(db, who, body)
    return (jsonify(reply), 200) if reply is not None else ("", 202)


@bp.get("")
@bp.get("/")
def not_a_stream():
    return "", 405
