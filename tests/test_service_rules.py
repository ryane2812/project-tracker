from conftest import make


def stage_names(p):
    return [s["name"] for s in p["stages"]]


def test_default_stages_and_first_is_current(ui):
    p = make(ui)
    assert stage_names(p) == ["Idea", "Planning", "In Progress", "Blocked/Waiting", "Done"]
    assert p["current_stage"]["name"] == "Idea"


def test_insert_remove_and_set_current_both_directions(ui):
    p = make(ui)
    pid = p["id"]
    p = ui.open_ui("POST", f"/projects/{pid}/stages", json={"name": "Buy parts", "position": 2}).get_json()
    assert stage_names(p)[2] == "Buy parts"
    p = ui.open_ui("POST", f"/projects/{pid}/current-stage", json={"stage": "In Progress"}).get_json()
    assert p["current_stage"]["name"] == "In Progress"
    p = ui.open_ui("POST", f"/projects/{pid}/current-stage", json={"stage": "Idea"}).get_json()
    assert p["current_stage"]["name"] == "Idea"  # loops/backwards are allowed
    texts = [e["text"] for e in p["log"]]
    assert any("Stage:" in t for t in texts)


def test_removing_current_stage_moves_to_neighbour(ui):
    p = make(ui, stages=["A", "B", "C"], current_stage="B")
    sid = p["current_stage"]["id"]
    p = ui.open_ui("DELETE", f"/projects/{p['id']}/stages/{sid}").get_json()
    assert stage_names(p) == ["A", "C"]
    assert p["current_stage"]["name"] == "A"
    # removing the first stage while it is current moves to the next one
    p = ui.open_ui("DELETE", f"/projects/{p['id']}/stages/{p['current_stage']['id']}").get_json()
    assert p["current_stage"]["name"] == "C"


def test_last_stage_cannot_be_removed(ui):
    p = make(ui, stages=["Only"])
    r = ui.open_ui("DELETE", f"/projects/{p['id']}/stages/{p['stages'][0]['id']}")
    assert r.status_code == 422


def test_name_unique_case_insensitive_among_active(ui):
    make(ui, "Garage shop")
    r = ui.open_ui("POST", "/projects", json={"name": "garage SHOP"})
    assert r.status_code == 409


def test_archive_and_restore_with_name_conflict(ui):
    a = make(ui, "Alpha")
    ui.open_ui("PATCH", f"/projects/{a['id']}", json={"archived": True})
    assert ui.open_ui("GET", "/projects").get_json()["total"] == 0
    assert ui.open_ui("GET", "/projects?archived=1").get_json()["total"] == 1
    make(ui, "Alpha")  # name is free again
    r = ui.open_ui("PATCH", f"/projects/{a['id']}", json={"archived": False})
    assert r.status_code == 409


def test_tags_normalised_and_filterable(ui):
    p = make(ui, tags=["Home Assistant", "home  assistant", "Garage"])
    assert p["tags"] == ["Garage", "Home Assistant"]
    make(ui, "Other", tags=["garage"])
    assert ui.open_ui("GET", "/projects?tag=GARAGE").get_json()["total"] == 2
    names = [t["name"] for t in ui.open_ui("GET", "/tags").get_json()["tags"]]
    assert names == ["Garage", "Home Assistant"]


def test_log_is_append_only_newest_first_with_source(ui, api):
    p = make(ui)
    ui.open_ui("POST", f"/projects/{p['id']}/log", json={"text": "first"})
    api.open_api("POST", f"/projects/{p['id']}/log", json={"text": "second"})
    log = ui.open_ui("GET", f"/projects/{p['id']}/log").get_json()["log"]
    manual = [e for e in log if not e["auto"]]
    assert [e["text"] for e in manual] == ["second", "first"]
    assert [e["source"] for e in manual] == ["api", "web"]


def test_reorder_keeps_slots_when_filtered(ui):
    a, b, c = make(ui, "A"), make(ui, "B"), make(ui, "C")  # order: C, B, A
    names = lambda: [p["name"] for p in ui.open_ui("GET", "/projects").get_json()["projects"]]
    assert names() == ["C", "B", "A"]
    ui.open_ui("POST", "/projects/reorder", json={"ids": [a["id"], c["id"]]})  # swap A and C only
    assert names() == ["A", "B", "C"]


def test_update_conflict_detected(ui):
    p = make(ui)
    r = ui.open_ui("PATCH", f"/projects/{p['id']}", json={"notes": "x", "if_updated_at": "1999-01-01T00:00:00Z"})
    assert r.status_code == 409
    ok = ui.open_ui("PATCH", f"/projects/{p['id']}", json={"notes": "x", "if_updated_at": p["updated_at"]})
    assert ok.status_code == 200


def test_validation(ui):
    assert ui.open_ui("POST", "/projects", json={"name": ""}).status_code == 422
    assert ui.open_ui("POST", "/projects", json={"name": "X", "hoped_for_date": "tomorrow"}).status_code == 422
    assert ui.open_ui("POST", "/projects", json={"name": "Y", "notes": "x" * 20001}).status_code == 422
    assert ui.open_ui("POST", "/projects", json={"name": "Z", "stages": []}).status_code == 422


def test_last_activity_and_search_and_sort(ui):
    a, b = make(ui, "Old thing"), make(ui, "New thing", notes="has a unique-needle")
    ui.open_ui("POST", f"/projects/{a['id']}/log", json={"text": "worked on it"})
    first = ui.open_ui("GET", "/projects?sort=last_activity").get_json()["projects"][0]
    assert first["name"] == "Old thing"
    found = ui.open_ui("GET", "/projects?q=unique-needle").get_json()
    assert [p["name"] for p in found["projects"]] == ["New thing"]


def test_many_projects_paginate(ui):
    for i in range(60):
        make(ui, f"P{i:02d}")
    page = ui.open_ui("GET", "/projects?limit=25&offset=50").get_json()
    assert page["total"] == 60 and len(page["projects"]) == 10


def test_status_is_derived_not_stored(ui):
    p = make(ui, stages=["Plan", "Blocked on parts", "Done"], current_stage="Blocked on parts")
    assert p["status"] == "Waiting"
    p = ui.open_ui("PATCH", f"/projects/{p['id']}", json={"ongoing": True}).get_json()
    assert p["status"] == "Ongoing"
