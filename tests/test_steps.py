from conftest import make


def stage_id(p, name):
    return next(s["id"] for s in p["stages"] if s["name"] == name)


def test_step_notes_and_tasks_roundtrip(ui):
    p = make(ui, stages=["Plan", "Build", "Ship"])
    sid = stage_id(p, "Build")
    r = ui.open_ui("PATCH", f"/projects/{p['id']}/stages/{sid}", json={"notes": "Use 1/2 in tube"})
    assert r.status_code == 200
    r = ui.open_ui("POST", f"/projects/{p['id']}/stages/{sid}/tasks", json={"text": "Cut tubes"})
    assert r.status_code == 201
    got = ui.open_ui("GET", f"/projects/{p['id']}").get_json()
    build = next(s for s in got["stages"] if s["id"] == sid)
    assert build["notes"] == "Use 1/2 in tube"
    assert build["tasks"][0]["text"] == "Cut tubes" and build["tasks"][0]["done"] is False
    tid = build["tasks"][0]["id"]
    got = ui.open_ui("PATCH", f"/projects/{p['id']}/tasks/{tid}", json={"done": True}).get_json()
    assert next(s for s in got["stages"] if s["id"] == sid)["tasks"][0]["done"] is True
    assert any(e["text"] == "Done: Cut tubes (Build)" for e in got["log"])
    # list view stays light: no notes/tasks there
    row = ui.open_ui("GET", "/projects").get_json()["projects"][0]
    assert "tasks" not in row["stages"][0]


def test_replace_stages_keeps_step_notes(ui):
    p = make(ui, stages=["Plan", "Build"])
    sid = stage_id(p, "Build")
    ui.open_ui("PATCH", f"/projects/{p['id']}/stages/{sid}", json={"notes": "keep me"})
    ui.open_ui("POST", f"/projects/{p['id']}/stages/{sid}/tasks", json={"text": "task"})
    got = ui.open_ui("PUT", f"/projects/{p['id']}/stages", json={"stages": ["Idea", "Plan", "build"]}).get_json()
    build = next(s for s in got["stages"] if s["name"].lower() == "build")
    assert build["notes"] == "keep me" and [t["text"] for t in build["tasks"]] == ["task"]


def test_task_of_other_project_is_not_reachable(ui):
    a = make(ui, "A")
    b = make(ui, "B")
    sid = a["stages"][0]["id"]
    tid = ui.open_ui("POST", f"/projects/{a['id']}/stages/{sid}/tasks", json={"text": "x"}).get_json()["stages"][0]["tasks"][0]["id"]
    assert ui.open_ui("PATCH", f"/projects/{b['id']}/tasks/{tid}", json={"done": True}).status_code == 404
    assert ui.open_ui("DELETE", f"/projects/{b['id']}/tasks/{tid}").status_code == 404


def test_api_cannot_delete_tasks_but_can_add_and_tick(api, ui):
    p = make(ui, stages=["One", "Two"])
    sid = p["stages"][0]["id"]
    r = api.open_api("POST", f"/projects/{p['id']}/stages/{sid}/tasks", json={"text": "do it"})
    assert r.status_code == 201
    tid = r.get_json()["stages"][0]["tasks"][0]["id"]
    assert api.open_api("PATCH", f"/projects/{p['id']}/tasks/{tid}", json={"done": True}).status_code == 200
    assert api.open_api("DELETE", f"/projects/{p['id']}/tasks/{tid}").status_code in (404, 405)
    assert ui.open_ui("DELETE", f"/projects/{p['id']}/tasks/{tid}").status_code == 200


def test_import_and_export_carry_step_details(ui):
    data = {"projects": [{"name": "Bike", "stages": [
        {"name": "Design", "notes": "geometry first", "tasks": [{"text": "sketch", "done": True}, "order tube"]}, "Build"]}]}
    r = ui.open_ui("POST", "/import", json=data)
    assert r.get_json()["created"]
    export = ui.open_ui("GET", "/export").get_json()
    design = export["projects"][0]["stages"][0]
    assert design["notes"] == "geometry first"
    assert [(t["text"], t["done"]) for t in design["tasks"]] == [("sketch", True), ("order tube", False)]


def test_chat_step_tools(app):
    from app import chat, service
    from app.db import connect
    with app.app_context():
        db = connect(app.config["DB_PATH"])
        p = service.create_project(db, {"name": "Shop", "stages": ["Plan", "Build"]})
        cid = chat.create_conversation(db)
        out, _ = chat.execute_tool(db, cid, "add_step_task", {"project": "Shop", "stage": "Build", "task": "Run wiring"})
        assert out["ok"]
        chat.execute_tool(db, cid, "add_step_note", {"project": "Shop", "stage": "Build", "note": "first"})
        chat.execute_tool(db, cid, "add_step_note", {"project": "Shop", "stage": "Build", "note": "second"})
        chat.execute_tool(db, cid, "complete_step_task", {"project": "Shop", "task": "wiring"})
        got = service.get_project(db, p["id"])
        build = got["stages"][1]
        assert build["notes"] == "first\nsecond" and build["tasks"][0]["done"] is True


def test_import_can_overwrite_existing(ui):
    first = {"projects": [{"name": "Bike", "next_step": "old", "stages": ["A", "B"], "current_stage": "A"}]}
    pid = ui.open_ui("POST", "/import", json=first).get_json()["created"][0]["id"]
    ui.open_ui("POST", f"/projects/{pid}/log", json={"text": "kept entry"})
    second = {"projects": [{"name": "bike", "next_step": "new", "current_stage": "Two", "stages": [
        {"name": "One", "notes": "n1", "tasks": ["t1"]}, {"name": "Two", "tasks": [{"text": "t2", "done": True}]}]}]}
    # without the flag: skipped, nothing changes
    r = ui.open_ui("POST", "/import", json=second).get_json()
    assert r["skipped"] and not r["updated"]
    assert ui.open_ui("GET", f"/projects/{pid}").get_json()["next_step"] == "old"
    r = ui.open_ui("POST", "/import?overwrite=1", json=second).get_json()
    assert r["updated"][0]["id"] == pid and not r["created"]
    got = ui.open_ui("GET", f"/projects/{pid}").get_json()
    assert got["next_step"] == "new" and got["current_stage"]["name"] == "Two"
    assert [s["name"] for s in got["stages"]] == ["One", "Two"]
    assert got["stages"][0]["notes"] == "n1" and got["stages"][1]["tasks"][0]["done"] is True
    texts = [e["text"] for e in got["log"]]
    assert "kept entry" in texts and "Replaced from an imported file" in texts
    # running it again must not duplicate tasks
    ui.open_ui("POST", "/import?overwrite=1", json=second)
    got = ui.open_ui("GET", f"/projects/{pid}").get_json()
    assert len(got["stages"][0]["tasks"]) == 1
