"""HTTP routes.

The same route table is mounted twice:
  /api/v1  for outside agents: bearer token required, entries are tagged "api".
  /ui      for the web app: no login (LAN/Tailscale only), entries tagged "web".
           The UI also gets the routes that must never be reachable by agents
           (deleting a project, settings, export, chat).
"""
import hmac
import os

from flask import Blueprint, current_app, jsonify, request

from . import auth, stt, chat, links, service, updatecheck
from .claude_access import work_access_problem
from .db import get_db
from .linkwarden import LinkwardenError


def _body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise service.Invalid("A JSON object is required")
    return data


def _page_args():
    return request.args.get("limit", 100), request.args.get("offset", 0)


def make_blueprint(name, source, is_api):
    bp = Blueprint(name, __name__)

    @bp.before_request
    def guard():
        if is_api:
            token = current_app.config.get("API_TOKEN", "")
            header = request.headers.get("Authorization", "")
            given = header[7:] if header.lower().startswith("bearer ") else ""
            if not token or not given or not hmac.compare_digest(given.encode(), token.encode()):
                return jsonify(error="unauthorized", message="A valid bearer token is required"), 401
        elif request.method not in ("GET", "HEAD", "OPTIONS"):
            # A custom header forces a browser preflight, so other websites cannot
            # make the owner's browser change data on the LAN.
            if request.headers.get("X-Requested-With") != "tracker":
                return jsonify(error="forbidden", message="Missing X-Requested-With header"), 403

    def db():
        return get_db()

    # ------------------------------------------------------------- projects
    @bp.get("/projects")
    def list_projects():
        limit, offset = _page_args()
        return jsonify(
            service.list_projects(
                db(),
                tag=request.args.get("tag"),
                archived=request.args.get("archived") in ("1", "true", "yes"),
                q=request.args.get("q"),
                sort=request.args.get("sort", "order"),
                limit=limit,
                offset=offset,
                area=request.args.get("area"),
            )
        )

    @bp.post("/projects")
    def create_project():
        return jsonify(service.create_project(db(), _body(), source)), 201

    @bp.get("/projects/<int:pid>")
    def get_project(pid):
        return jsonify(service.get_project(db(), pid))

    @bp.patch("/projects/<int:pid>")
    def patch_project(pid):
        return jsonify(service.update_project(db(), pid, _body(), source))

    @bp.post("/projects/reorder")
    def reorder():
        service.reorder(db(), _body().get("ids"))
        return jsonify(ok=True)

    # --------------------------------------------------------------- stages
    @bp.put("/projects/<int:pid>/stages")
    def replace_stages(pid):
        data = _body()
        return jsonify(service.replace_stages(db(), pid, data.get("stages"), data.get("current_stage"), source))

    @bp.post("/projects/<int:pid>/stages")
    def insert_stage(pid):
        data = _body()
        return jsonify(service.insert_stage(db(), pid, data.get("name"), data.get("position"), source)), 201

    @bp.patch("/projects/<int:pid>/stages/<int:sid>")
    def patch_stage(pid, sid):
        data = _body()
        project = None
        if "notes" in data:
            project = service.set_stage_notes(db(), pid, sid_ref(pid, sid), data["notes"], source)
        if "name" in data:
            project = service.rename_stage(db(), pid, sid_ref(pid, sid), data["name"], source)
        if "position" in data:
            project = service.move_stage(db(), pid, sid_ref(pid, sid), data["position"], source)
        if project is None:
            raise service.Invalid("Send a new name, position and/or notes")
        return jsonify(project)

    def sid_ref(pid, sid):
        stages = service._stages_for(db(), [pid]).get(pid)
        service._row(db(), pid)
        for i, s in enumerate(stages or []):
            if s["id"] == sid:
                return i + 1
        raise service.NotFound(f"Stage {sid} not found")

    @bp.delete("/projects/<int:pid>/stages/<int:sid>")
    def delete_stage(pid, sid):
        return jsonify(service.remove_stage(db(), pid, sid_ref(pid, sid), source))

    @bp.post("/projects/<int:pid>/stages/<int:sid>/tasks")
    def add_task(pid, sid):
        return jsonify(service.add_task(db(), pid, sid_ref(pid, sid), _body().get("text"), source)), 201

    @bp.patch("/projects/<int:pid>/tasks/<int:tid>")
    def patch_task(pid, tid):
        data = _body()
        return jsonify(service.update_task(db(), pid, tid, data.get("done"), data.get("text"), source))

    @bp.post("/projects/<int:pid>/current-stage")
    def current_stage(pid):
        data = _body()
        ref = data.get("stage_id", data.get("stage"))
        if "stage_id" in data:
            ref = sid_ref(pid, data["stage_id"])
        return jsonify(service.set_current_stage(db(), pid, ref, source))

    # ------------------------------------------------------------------ log
    @bp.get("/projects/<int:pid>/log")
    def get_log(pid):
        limit, offset = _page_args()
        return jsonify(log=service.list_log(db(), pid, limit, offset))

    @bp.post("/projects/<int:pid>/log")
    def post_log(pid):
        data = _body()
        entry_source = source
        if is_api and data.get("source") in ("chat", "api"):
            entry_source = data["source"]
        return jsonify(service.add_log(db(), pid, data.get("text"), entry_source)), 201

    @bp.get("/tags")
    def tags():
        return jsonify(tags=service.list_tags(db(), request.args.get("area")))

    # ------------------------------------------------------------ linkwarden
    @bp.get("/projects/<int:pid>/links")
    def get_links(pid):
        return jsonify(links.get_links(db(), pid))

    @bp.post("/projects/<int:pid>/links")
    def post_link(pid):
        data = _body()
        return jsonify(links.add_link(db(), pid, data.get("url"), data.get("name"), source)), 201

    @bp.post("/projects/<int:pid>/links/<int:link_id>/snapshot")
    def snapshot(pid, link_id):
        return jsonify(links.snapshot_link(db(), pid, link_id))

    @bp.get("/linkwarden/collections")
    def lw_collections():
        return jsonify(collections=links.client_for(db()).collections())

    @bp.get("/linkwarden/tags")
    def lw_tags():
        return jsonify(tags=links.client_for(db()).tags())

    @bp.post("/status")
    def status_update():
        return jsonify(service.apply_status(db(), request.get_json(silent=True), source, request.args.get("area")))

    if is_api:
        return bp

    # ------------------------------------------------- web-UI-only routes
    def _with_status(out):
        """Which tokens and protections are on. Never the values."""
        out["api_token_set"] = bool(current_app.config.get("API_TOKEN"))
        out["claude_token_set"] = bool(current_app.config.get("CLAUDE_TOKEN"))
        out["linkwarden_token_set"] = bool(current_app.config.get("LINKWARDEN_TOKEN"))
        out["web_password_set"] = auth.password_set(db())
        out["work_access_problem"] = work_access_problem(db())
        return out

    @bp.delete("/projects/<int:pid>")
    def delete_project(pid):
        service.delete_project(db(), pid)
        return jsonify(ok=True)

    @bp.delete("/projects/<int:pid>/tasks/<int:tid>")
    def delete_task(pid, tid):
        return jsonify(service.remove_task(db(), pid, tid))

    @bp.get("/settings")
    def get_settings():
        out = service.get_settings(db())
        return jsonify(_with_status(out))

    @bp.put("/settings")
    def put_settings():
        out = service.set_settings(db(), _body())
        return jsonify(_with_status(out))

    @bp.post("/settings/test-llm")
    def test_llm():
        data = _body()
        return jsonify(chat.test_connection(db(), data.get("llm_url"), data.get("llm_api_key"), data.get("llm_model")))

    @bp.post("/settings/models")
    def llm_models():
        data = _body()
        return jsonify(chat.list_models(db(), data.get("llm_url"), data.get("llm_api_key")))

    @bp.get("/export")
    def export():
        return jsonify(service.export_all(db()))

    @bp.post("/import")
    def import_file():
        data = request.get_json(silent=True)
        if not isinstance(data, (dict, list)):
            raise service.Invalid("The file is not valid JSON")
        return jsonify(service.import_projects(db(), data, overwrite=request.args.get('overwrite') in ('1', 'true', 'yes'), area=request.args.get('area') or 'home'))

    @bp.get("/ai-instructions")
    def ai_instructions():
        path = os.path.join(os.path.dirname(__file__), "ai_instructions.md")
        with open(path, encoding="utf-8") as fh:
            return jsonify(text=fh.read())

    @bp.get("/ai-context")
    def ai_context():
        return jsonify(text=service.ai_context(db(), area=request.args.get("area")))

    @bp.get("/projects/<int:pid>/ai-pack")
    def ai_pack(pid):
        """One project's steps plus the update instructions, ready to paste into any AI."""
        with open(os.path.join(os.path.dirname(__file__), "ai_instructions.md"), encoding="utf-8") as fh:
            instructions = fh.read()
        return jsonify(text=instructions.rstrip() + "\n\n---\n\n" + service.ai_context(db(), pid))

    @bp.get("/update/check")
    def update_check():
        return jsonify(updatecheck.check(fresh=request.args.get("fresh") in ("1", "true")))

    @bp.post("/update/apply")
    def update_apply():
        if not updatecheck.apply():
            return jsonify(error="not_configured", message="Watchtower is not set up. Add the watchtower service and WATCHTOWER_TOKEN from compose.yaml."), 400
        return jsonify(started=True)

    @bp.post("/stt")
    def speech_to_text():
        try:
            return jsonify(text=stt.transcribe(db(), request.get_data(), request.content_type))
        except stt.SttError as exc:
            return jsonify(error="stt_unavailable", message=exc.message), 502

    @bp.get("/chat/conversations")
    def conversations():
        return jsonify(conversations=chat.list_conversations(db()))

    @bp.post("/chat/conversations")
    def new_conversation():
        pid = _body().get("project_id") if request.data else None
        if pid is not None:
            if not isinstance(pid, int) or isinstance(pid, bool):
                raise service.Invalid("project_id must be a number")
            return jsonify(chat.get_conversation(db(), chat.project_conversation(db(), pid))), 200
        return jsonify(chat.get_conversation(db(), chat.create_conversation(db()))), 201

    @bp.get("/chat/conversations/<int:cid>")
    def conversation(cid):
        return jsonify(chat.get_conversation(db(), cid))

    @bp.post("/chat/conversations/<int:cid>/messages")
    def message(cid):
        try:
            data = _body()
            return jsonify(chat.send_message(db(), cid, data.get("text"), data.get("images"), data.get("project_id")))
        except chat.ChatError as exc:
            return jsonify(error="chat_unavailable", message=exc.message, conversation=chat.get_conversation(db(), cid)), 502

    @bp.post("/chat/proposals/<int:proposal_id>/<action>")
    def proposal(proposal_id, action):
        if action not in ("confirm", "dismiss"):
            raise service.NotFound("Unknown action")
        return jsonify(chat.resolve_proposal(db(), proposal_id, action == "confirm", request.args.get("area")))

    return bp


OPENAPI_ROUTES = [
    ("get", "/projects", "List projects (tag, archived, q, sort=order|last_activity|name, limit, offset)"),
    ("post", "/projects", "Create a project (name, tags, stages, current_stage, next_step, notes, ongoing, hoped_for_date)"),
    ("get", "/projects/{id}", "Get one project with stages and recent log"),
    ("patch", "/projects/{id}", "Update name, tags, next_step, notes, ongoing, hoped_for_date, archived, linkwarden_ref"),
    ("post", "/projects/reorder", "Set the relative manual order of the given project ids"),
    ("put", "/projects/{id}/stages", "Replace the stage list (stages, optional current_stage)"),
    ("post", "/projects/{id}/stages", "Insert a stage (name, position = 0-based index)"),
    ("patch", "/projects/{id}/stages/{stage_id}", "Rename (name), move (position) or set the notes of a stage/step"),
    ("delete", "/projects/{id}/stages/{stage_id}", "Remove a stage (a project keeps at least one)"),
    ("post", "/projects/{id}/stages/{stage_id}/tasks", "Add a checklist task to a step (text)"),
    ("patch", "/projects/{id}/tasks/{task_id}", "Tick or untick a task (done) or reword it (text)"),
    ("post", "/status", "Apply status updates written by an AI: {status_updates:[{project, summary, current_stage, next_step, done, new_tasks, step_notes, new_steps, tags}]}. Only adds."),
    ("post", "/projects/{id}/current-stage", "Set the current stage (stage name, 1-based number, or stage_id)"),
    ("get", "/projects/{id}/log", "Read log entries (newest first)"),
    ("post", "/projects/{id}/log", "Append a log entry (text)"),
    ("get", "/tags", "List tags in use"),
    ("get", "/projects/{id}/links", "Fetch the project's linked Linkwarden bookmarks"),
    ("post", "/projects/{id}/links", "Add a bookmark to Linkwarden (url, name)"),
    ("post", "/projects/{id}/links/{link_id}/snapshot", "Ask Linkwarden to snapshot a link"),
]


def openapi_document():
    paths = {}
    for method, path, summary in OPENAPI_ROUTES:
        paths.setdefault(path, {})[method] = {
            "summary": summary,
            "security": [{"bearerAuth": []}],
            "responses": {"200": {"description": "OK"}, "401": {"description": "Missing or wrong token"}},
        }
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "Tasker API",
            "version": "1.0.0",
            "description": "No endpoint deletes a project, log entry, note or Linkwarden content.",
        },
        "servers": [{"url": "/api/v1"}],
        "components": {"securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}}},
        "paths": paths,
    }
