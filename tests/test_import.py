from conftest import make


def stage_names(p):
    return [s["name"] for s in p["stages"]]


def test_import_plain_list_keeps_order_and_current_stage(ui):
    data = {"projects": [
        {"name": "First", "tags": ["A"], "stages": ["x", "y", "z"], "current_stage": "y", "next_step": "go"},
        {"name": "Second", "ongoing": True},
    ]}
    r = ui.open_ui("POST", "/import", json=data).get_json()
    assert [c["name"] for c in r["created"]] == ["First", "Second"] and r["skipped"] == []
    listed = ui.open_ui("GET", "/projects").get_json()["projects"]
    assert [p["name"] for p in listed] == ["First", "Second"]
    first = listed[0]
    assert stage_names(first) == ["x", "y", "z"] and first["current_stage"]["name"] == "y"
    assert listed[1]["ongoing"] and stage_names(listed[1])[0] == "Idea"


def test_import_skips_names_in_use_and_never_changes_existing(ui):
    make(ui, "Keep", notes="original")
    r = ui.open_ui("POST", "/import", json=[{"name": "keep", "notes": "overwrite?"}, {"name": "New"}]).get_json()
    assert [c["name"] for c in r["created"]] == ["New"]
    assert r["skipped"][0]["name"] == "keep" and "already exists" in r["skipped"][0]["reason"]
    kept = [p for p in ui.open_ui("GET", "/projects").get_json()["projects"] if p["name"] == "Keep"][0]
    assert kept["notes"] == "original"


def test_import_reports_bad_items_without_stopping(ui):
    r = ui.open_ui("POST", "/import", json=[{"name": ""}, "oops", {"name": "Fine", "stages": []}, {"name": "Good"}]).get_json()
    assert [c["name"] for c in r["created"]] == ["Fine", "Good"]  # empty stages means "use the defaults"
    assert len(r["skipped"]) == 2


def test_export_then_import_round_trip(app, ui, tmp_path):
    from app import create_app

    p = make(ui, "Round trip", tags=["T"], stages=["a", "b"], current_stage="b", notes="n")
    ui.open_ui("POST", f"/projects/{p['id']}/log", json={"text": "did a thing"})
    ui.open_ui("PATCH", f"/projects/{make(ui, 'Old')['id']}", json={"archived": True})
    exported = ui.open_ui("GET", "/export").get_json()
    other = create_app({"DB_PATH": str(tmp_path / "other.db"), "API_TOKEN": "x"}).test_client()
    h = {"X-Requested-With": "tracker"}
    r = other.post("/ui/import", json=exported, headers=h).get_json()
    assert len(r["created"]) == 2 and r["skipped"] == []
    got = other.get("/ui/projects").get_json()["projects"][0]
    assert got["name"] == "Round trip" and got["current_stage"]["name"] == "b" and got["notes"] == "n"
    log = other.get(f"/ui/projects/{got['id']}/log", headers=h).get_json()["log"]
    assert any(e["text"] == "did a thing" and e["source"] == "import" for e in log)
    assert other.get("/ui/projects?archived=1").get_json()["total"] == 1


def test_import_is_web_only_and_rejects_non_lists(ui, api):
    assert api.open_api("POST", "/import", json=[]).status_code == 404
    assert ui.open_ui("POST", "/import", json={"nope": 1}).status_code == 422
