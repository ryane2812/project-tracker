"""Changes made by Claude or the API are flagged until the owner has looked at them."""
import json
import time

from conftest import make


def unseen(ui):
    return {p["id"]: p for p in ui.open_ui("GET", "/unseen").get_json()["projects"]}


def changes(ui, pid):
    return ui.open_ui("GET", f"/projects/{pid}/changes").get_json()


def test_owner_edits_are_never_flagged(ui):
    p = make(ui, stages=["Plan", "Build"])
    sid = p["stages"][0]["id"]
    ui.open_ui("POST", f"/projects/{p['id']}/stages/{sid}/tasks", json={"text": "mine"})
    ui.open_ui("PATCH", f"/projects/{p['id']}", json={"next_step": "do it", "notes": "overview"})
    ui.open_ui("POST", f"/projects/{p['id']}/log", json={"text": "did a thing"})
    assert unseen(ui) == {}
    c = changes(ui, p["id"])
    assert not c["unseen"] and not c["new"] and c["tasks"] == [] and c["log"] == []


def test_api_changes_are_flagged_and_itemised(ui, api):
    p = make(ui, stages=["Plan", "Build"])
    pid, plan, build = p["id"], p["stages"][0]["id"], p["stages"][1]["id"]
    mine = ui.open_ui("POST", f"/projects/{pid}/stages/{plan}/tasks", json={"text": "mine"}).get_json()
    mine_id = mine["stages"][0]["tasks"][0]["id"]
    r = api.open_api("POST", f"/projects/{pid}/stages/{build}/tasks", json={"text": "from claude"})
    claude_id = r.get_json()["stages"][1]["tasks"][0]["id"]
    api.open_api("PATCH", f"/projects/{pid}", json={"next_step": "new next step"})
    api.open_api("PATCH", f"/projects/{pid}/stages/{build}", json={"notes": "a note"})
    api.open_api("POST", f"/projects/{pid}/log", json={"text": "Status: moved on"})

    flagged = unseen(ui)
    assert list(flagged) == [pid] and flagged[pid]["new"] is False
    c = changes(ui, pid)
    assert c["unseen"] and c["tasks"] == [claude_id] and mine_id not in c["tasks"]
    assert c["next_step"] is True and c["overview"] is False
    assert c["stages"] == [build]
    assert c["log"] == ["Status: moved on"]


def test_marking_seen_clears_it_but_keeps_later_changes(ui, api):
    p = make(ui, stages=["Plan"])
    pid, sid = p["id"], p["stages"][0]["id"]
    api.open_api("POST", f"/projects/{pid}/stages/{sid}/tasks", json={"text": "first"})
    shown = changes(ui, pid)
    time.sleep(0.01)
    api.open_api("POST", f"/projects/{pid}/stages/{sid}/tasks", json={"text": "second, added while the page was open"})
    assert ui.open_ui("POST", f"/projects/{pid}/seen", json={"upto": shown["as_of"]}).status_code == 200
    c = changes(ui, pid)
    assert c["unseen"] and len(c["tasks"]) == 1          # only the one the owner has not been shown
    ui.open_ui("POST", f"/projects/{pid}/seen", json={})
    assert unseen(ui) == {} and not changes(ui, pid)["unseen"]


def test_owner_touching_an_item_takes_its_highlight_off(ui, api):
    p = make(ui, stages=["Plan"])
    pid, sid = p["id"], p["stages"][0]["id"]
    api.open_api("POST", f"/projects/{pid}/stages/{sid}/tasks", json={"text": "a"})
    got = api.open_api("POST", f"/projects/{pid}/stages/{sid}/tasks", json={"text": "b"}).get_json()
    a, b = [t["id"] for t in got["stages"][0]["tasks"]]
    api.open_api("PATCH", f"/projects/{pid}", json={"next_step": "claude's idea"})
    ui.open_ui("PATCH", f"/projects/{pid}/tasks/{a}", json={"done": True})
    ui.open_ui("PATCH", f"/projects/{pid}", json={"next_step": "my own idea"})
    c = changes(ui, pid)
    assert c["tasks"] == [b] and c["next_step"] is False


def test_project_created_by_the_api_is_new(ui, api):
    r = api.open_api("POST", "/status", json={"status_updates": [
        {"project": "Fresh", "stages": [{"name": "One", "tasks": ["t"]}, "Two"], "overview": "o"}]})
    pid = r.get_json()["results"][0]["id"]
    flagged = unseen(ui)
    assert flagged[pid]["new"] is True and flagged[pid]["since"] is None
    c = changes(ui, pid)
    assert c["new"] and c["unseen"] and c["tasks"] == []   # everything is new: no per-item highlights
    ui.open_ui("POST", f"/projects/{pid}/seen", json={})
    assert unseen(ui) == {}
    # a later update to the same project is flagged as an update, not as new
    api.open_api("POST", "/status", json={"status_updates": [{"project": "Fresh", "done": ["t"]}]})
    assert unseen(ui)[pid]["new"] is False and len(changes(ui, pid)["tasks"]) == 1


def test_claude_connector_counts_as_outside(app, ui):
    app.config["CLAUDE_TOKEN"] = "claude-secret"
    p = make(ui, "Shared", stages=["Plan", "Build"])
    ui.open_ui("PATCH", f"/projects/{p['id']}", json={"ai_access": True})
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "tasker_update", "arguments": {
        "update": {"project": "Shared", "new_tasks": [{"stage": "Build", "text": "wire it"}], "summary": "worked on it"}}}}
    r = app.test_client().post("/mcp", data=json.dumps(body), headers={"Authorization": "Bearer claude-secret", "Content-Type": "application/json"})
    assert r.status_code == 200 and not r.get_json()["result"]["isError"]
    assert p["id"] in unseen(ui)
    assert len(changes(ui, p["id"])["tasks"]) == 1


def test_chat_and_import_are_not_outside(app, ui):
    from app import service
    from app.db import connect
    p = make(ui, stages=["Plan"])
    with app.app_context():
        db = connect(app.config["DB_PATH"])
        service.add_task(db, p["id"], "Plan", "from the in-app chat", source="chat")
        service.update_project(db, p["id"], {"next_step": "typed in chat"}, "chat")
    ui.open_ui("POST", "/import", json={"projects": [{"name": "Imported", "stages": ["A"]}]})
    assert unseen(ui) == {}


def test_agents_cannot_mark_things_seen(api, ui):
    p = make(ui)
    assert api.open_api("POST", f"/projects/{p['id']}/seen", json={}).status_code in (404, 405)
    assert ui.post(f"/ui/projects/{p['id']}/seen", json={}).status_code == 403   # no X-Requested-With header


def test_unknown_project(ui):
    assert ui.open_ui("GET", "/projects/999/changes").status_code == 404
    assert ui.open_ui("POST", "/projects/999/seen", json={}).status_code == 404
    p = make(ui)
    assert ui.open_ui("POST", f"/projects/{p['id']}/seen", json={"upto": 5}).status_code == 422


def test_archived_projects_are_not_counted(ui, api):
    p = make(ui)
    api.open_api("POST", f"/projects/{p['id']}/log", json={"text": "x"})
    assert p["id"] in unseen(ui)
    ui.open_ui("PATCH", f"/projects/{p['id']}", json={"archived": True})
    assert unseen(ui) == {}


def test_existing_projects_start_as_seen(tmp_path):
    """The migration must not light up every project the first time it runs."""
    from app import db as dbmod
    path = str(tmp_path / "old.db")
    conn = dbmod.connect(path)
    conn.execute("CREATE TABLE schema_version(version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (0)")
    conn.commit()
    for n, sql in enumerate(dbmod.MIGRATIONS[:-1], start=1):
        conn.executescript(sql)
        conn.execute("UPDATE schema_version SET version=?", (n,))
    conn.execute("INSERT INTO projects(name, created_at, updated_at, last_activity_at) VALUES ('Old', 't', 't', 't')")
    conn.commit()
    conn.close()
    conn = dbmod.connect(path)
    dbmod.migrate(conn)
    row = conn.execute("SELECT last_seen_at, ext_changed_at FROM projects").fetchone()
    assert row["last_seen_at"] and row["ext_changed_at"] == ""
    conn.close()
