from conftest import make


def tracker(ui, **kw):
    p = make(ui, "Oven range", stages=["Demo", "Wire", "Drywall"])
    wire = next(s["id"] for s in p["stages"] if s["name"] == "Wire")
    ui.open_ui("POST", f"/projects/{p['id']}/stages/{wire}/tasks", json={"text": "Buy 8 gauge wire"})
    return p


def apply(ui, payload):
    r = ui.open_ui("POST", "/status", json=payload)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["results"][0]


def test_status_update_moves_forward_without_removing(ui):
    p = tracker(ui)
    res = apply(ui, {"status_updates": [{
        "project": "oven RANGE", "summary": "Wall is open, exhaust box located.", "current_stage": "Wire", "next_step": "Run the 8 wire",
        "done": ["buy 8 gauge"], "new_tasks": [{"stage": "Wire", "text": "Install 50 amp receptacle"}, {"stage": "Wire", "text": "buy 8 gauge wire"}],
        "step_notes": [{"stage": "Wire", "note": "Box is 5 in up from the exhaust"}], "new_steps": [{"name": "Inspection", "tasks": ["Call inspector"]}], "tags": ["Kitchen"]}]})
    assert not res["warnings"], res
    got = ui.open_ui("GET", f"/projects/{p['id']}").get_json()
    wire = next(s for s in got["stages"] if s["name"] == "Wire")
    assert got["current_stage"]["name"] == "Wire" and got["next_step"] == "Run the 8 wire" and "Kitchen" in got["tags"]
    assert [(t["text"], t["done"]) for t in wire["tasks"]] == [("Buy 8 gauge wire", True), ("Install 50 amp receptacle", False)]  # no duplicate
    assert "5 in up" in wire["notes"] and got["stages"][-1]["name"] == "Inspection"
    assert any(e["text"] == "Status: Wall is open, exhaust box located." for e in got["log"])


def test_unknown_project_is_reported_or_created_when_stages_given(ui):
    res = apply(ui, {"status_updates": [{"project": "Nope", "summary": "x"}]})
    assert res["warnings"] and not res.get("created")
    res = apply(ui, {"status_updates": [{"project": "Shed", "stages": ["Plan", {"name": "Build", "tasks": ["Pour slab"]}], "current_stage": "Build", "summary": "Started."}]})
    assert res["created"]
    shed = next(p for p in ui.open_ui("GET", "/projects").get_json()["projects"] if p["name"] == "Shed")
    full = ui.open_ui("GET", f"/projects/{shed['id']}").get_json()
    assert full["current_stage"]["name"] == "Build" and full["stages"][1]["tasks"][0]["text"] == "Pour slab"


def test_bad_names_become_warnings_not_failures(ui):
    tracker(ui)
    res = apply(ui, {"status_updates": [{"project": "Oven range", "current_stage": "Plumbing", "done": ["no such task"], "summary": "ok"}]})
    assert len(res["warnings"]) == 2 and "log entry" in res["changes"]


def test_status_via_api_needs_token_and_context_lists_names(api, ui):
    tracker(ui)
    assert api.post("/api/v1/status", json={"status_updates": [{"project": "Oven range", "summary": "hi"}]}).status_code == 401
    r = api.open_api("POST", "/status", json={"status_updates": [{"project": "Oven range", "summary": "hi"}]})
    assert r.status_code == 200
    ctx = ui.open_ui("GET", "/ai-context").get_json()["text"]
    assert "## Oven range" in ctx and "[ ] Buy 8 gauge wire" in ctx
    assert "status_updates" in ui.open_ui("GET", "/ai-instructions").get_json()["text"]
    assert ui.open_ui("POST", "/status", json={}).status_code == 422


def test_unknown_done_task_is_recorded_as_a_finished_task(ui):
    ui.open_ui("POST", "/status", json={"status_updates": [{"project": "Prex", "stages": [{"name": "Cleanup", "tasks": ["One"]}, "Later"], "current_stage": "Cleanup"}]})
    r = ui.open_ui("POST", "/status", json={"status_updates": [{"project": "Prex", "current_stage": "Cleanup", "done": ["Fix three-dot menus", "One"]}]}).get_json()
    res = r["results"][0]
    assert not res["warnings"] and any("added finished task" in c for c in res["changes"])
    p = ui.get("/ui/projects").get_json()
    pid = [x for x in (p["projects"] if isinstance(p, dict) else p) if x["name"] == "Prex"][0]["id"]
    tasks = ui.get(f"/ui/projects/{pid}").get_json()["stages"][0]["tasks"]
    assert {t["text"]: t["done"] for t in tasks} == {"One": True, "Fix three-dot menus": True}


def test_unknown_step_names_fall_back_to_a_close_or_current_step(ui):
    ui.open_ui("POST", "/status", json={"status_updates": [{"project": "Prex", "stages": ["Library cleanup tools", "YouTube Music connection", "Later"], "current_stage": "YouTube Music connection"}]})
    r = ui.open_ui("POST", "/status", json={"status_updates": [{"project": "Prex",
        "new_tasks": [{"stage": "Cleanup of the library", "text": "A"}, {"stage": "Totally unrelated", "text": "B"}],
        "step_notes": [{"stage": "youtube", "note": "N"}]}]}).get_json()["results"][0]
    assert any("Totally unrelated" in w and "YouTube Music connection" in w for w in r["warnings"])
    assert not any("Cleanup of the library" in w for w in r["warnings"])
    pid = [x for x in ui.get("/ui/projects").get_json()["projects"] if x["name"] == "Prex"][0]["id"]
    st = {s["name"]: s for s in ui.get(f"/ui/projects/{pid}").get_json()["stages"]}
    assert [t["text"] for t in st["Library cleanup tools"]["tasks"]] == ["A"]
    assert [t["text"] for t in st["YouTube Music connection"]["tasks"]] == ["B"]
    assert "N" in st["YouTube Music connection"]["notes"]


def test_project_ai_pack_has_instructions_and_only_that_project(ui):
    ui.open_ui("POST", "/status", json={"status_updates": [
        {"project": "Prex", "stages": [{"name": "Cleanup", "tasks": ["One"]}]},
        {"project": "Other", "stages": [{"name": "Nope", "tasks": ["Hidden"]}]}]})
    pid = [x for x in ui.get("/ui/projects").get_json()["projects"] if x["name"] == "Prex"][0]["id"]
    text = ui.get(f"/ui/projects/{pid}/ai-pack").get_json()["text"]
    assert "update the tracker" in text and "## Prex" in text and "One" in text and "Other" not in text and "Hidden" not in text


def test_new_step_after_goes_in_the_right_place(ui):
    ui.open_ui("POST", "/status", json={"status_updates": [{"project": "Snap", "stages": ["Scan", "Trace", "Print"]}]})
    ui.open_ui("POST", "/status", json={"status_updates": [{"project": "Snap", "new_steps": [{"name": "Photos", "after": "Scan", "tasks": ["Take photos"]}]}]})
    pid = [x for x in ui.get("/ui/projects").get_json()["projects"] if x["name"] == "Snap"][0]["id"]
    assert [s["name"] for s in ui.get(f"/ui/projects/{pid}").get_json()["stages"]] == ["Scan", "Photos", "Trace", "Print"]


def test_brand_new_then_update_in_one_block(ui):
    r = ui.open_ui("POST", "/status", json={"status_updates": [
        {"project": "Snap", "stages": [{"name": "Scan", "tasks": ["Scan the frame", "Clean up"]}, "Print"], "current_stage": "Scan"},
        {"project": "Snap", "done": ["Scan the frame"]}]}).get_json()["results"]
    assert r[0]["created"] and not r[1]["warnings"]
    pid = [x for x in ui.get("/ui/projects").get_json()["projects"] if x["name"] == "Snap"][0]["id"]
    t = ui.get(f"/ui/projects/{pid}").get_json()["stages"][0]["tasks"]
    assert {x["text"]: x["done"] for x in t} == {"Scan the frame": True, "Clean up": False}


def test_overview_is_set_on_create_and_changed_by_update(ui):
    ui.open_ui("POST", "/status", json={"status_updates": [{"project": "Snap", "overview": "A frame scanner.", "stages": ["A"]}]})
    pid = [x for x in ui.get("/ui/projects").get_json()["projects"] if x["name"] == "Snap"][0]["id"]
    assert ui.get(f"/ui/projects/{pid}").get_json()["notes"] == "A frame scanner."
    ui.open_ui("POST", "/status", json={"status_updates": [{"project": "Snap", "summary": "x"}]})
    assert ui.get(f"/ui/projects/{pid}").get_json()["notes"] == "A frame scanner."
    r = ui.open_ui("POST", "/status", json={"status_updates": [{"project": "Snap", "overview": "A scanner and bin editor."}]}).get_json()["results"][0]
    assert "overview" in r["changes"] and ui.get(f"/ui/projects/{pid}").get_json()["notes"] == "A scanner and bin editor."
    assert "Overview: A scanner and bin editor." in ui.get(f"/ui/projects/{pid}/ai-pack").get_json()["text"]


def test_links_and_logo_by_ai_update(ui):
    p = tracker(ui)
    res = apply(ui, {"status_updates": [{"project": "Oven range", "logo": "https://example.com/icon.png",
        "links": [{"label": "Where it runs", "url": "192.168.1.90:8020"}, {"url": "https://github.com/x/y"}]}]})
    assert not res["warnings"], res
    got = ui.open_ui("GET", f"/projects/{p['id']}").get_json()
    assert got["logo"] == "https://example.com/icon.png"
    assert [(l["label"], l["url"]) for l in got["links"]] == [("Where it runs", "http://192.168.1.90:8020"), ("github.com", "https://github.com/x/y")]
    # same address again: no duplicate, but a new label is kept
    apply(ui, {"status_updates": [{"project": "Oven range", "links": [{"label": "Prex", "url": "http://192.168.1.90:8020/"}]}]})
    got = ui.open_ui("GET", f"/projects/{p['id']}").get_json()
    assert [l["label"] for l in got["links"]] == ["Prex", "github.com"]
    assert "Link: Prex - http://192.168.1.90:8020" in ui.open_ui("GET", f"/projects/{p['id']}/ai-pack").get_json()["text"]


def test_links_and_logo_on_creation_and_bad_values(ui):
    res = apply(ui, {"status_updates": [{"project": "Prex", "stages": ["Idea"], "links": ["http://tower:8020", "javascript:alert(1)"], "logo": "not a url"}]})
    assert res["created"] and len(res["warnings"]) == 2
    got = ui.open_ui("GET", f"/projects/{res['id']}").get_json()
    assert [l["url"] for l in got["links"]] == ["http://tower:8020"] and got["logo"] == ""


def test_ui_can_replace_links_and_set_uploaded_logo(ui):
    p = tracker(ui)
    r = ui.open_ui("PATCH", f"/projects/{p['id']}", json={"logo": "data:image/png;base64,AAAA", "links": [{"label": "A", "url": "https://a.test"}]})
    got = r.get_json()
    assert got["logo"].startswith("data:image/png") and got["links"][0]["label"] == "A"
    got = ui.open_ui("PATCH", f"/projects/{p['id']}", json={"links": [], "logo": ""}).get_json()
    assert got["links"] == [] and got["logo"] == ""
