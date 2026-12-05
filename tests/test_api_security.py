from conftest import make


def test_api_requires_token(app):
    c = app.test_client()
    assert c.get("/api/v1/projects").status_code == 401
    assert c.get("/api/v1/projects", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_api_rejects_everything_when_no_token_configured(tmp_path):
    from app import create_app

    app = create_app({"DB_PATH": str(tmp_path / "x.db"), "API_TOKEN": ""})
    c = app.test_client()
    assert c.get("/api/v1/projects", headers={"Authorization": "Bearer "}).status_code == 401
    assert c.get("/api/v1/projects").status_code == 401
    assert c.get("/ui/projects").status_code == 200  # the web app still works


def test_api_can_do_the_agent_jobs(api):
    r = api.open_api("POST", "/projects", json={"name": "Via agent", "tags": ["x"]})
    assert r.status_code == 201
    pid = r.get_json()["id"]
    assert api.open_api("POST", f"/projects/{pid}/log", json={"text": "did a thing"}).status_code == 201
    assert api.open_api("POST", f"/projects/{pid}/current-stage", json={"stage": "Planning"}).status_code == 200
    assert api.open_api("PATCH", f"/projects/{pid}", json={"archived": True}).status_code == 200
    assert api.open_api("GET", "/openapi.json".replace("/openapi.json", "/projects")).status_code == 200


def test_no_delete_of_projects_logs_or_notes_through_api(api, ui):
    p = make(ui)
    pid = p["id"]
    assert api.open_api("DELETE", f"/projects/{pid}").status_code == 405
    assert api.open_api("DELETE", f"/projects/{pid}/log").status_code == 405
    assert api.open_api("DELETE", f"/projects/{pid}/log/1").status_code == 404
    assert api.open_api("PUT", f"/projects/{pid}", json={}).status_code == 405
    # the settings, export and chat routes are not part of the API at all
    assert api.open_api("GET", "/settings").status_code == 404
    assert api.open_api("GET", "/chat/conversations").status_code == 404


def test_only_the_web_ui_can_delete_a_project(ui):
    p = make(ui)
    assert ui.open_ui("DELETE", f"/projects/{p['id']}").status_code == 200
    assert ui.open_ui("GET", f"/projects/{p['id']}").status_code == 404


def test_ui_writes_need_the_custom_header(app):
    c = app.test_client()
    assert c.post("/ui/projects", json={"name": "x"}).status_code == 403
    assert c.get("/ui/projects").status_code == 200


def test_openapi_document(app):
    doc = app.test_client().get("/api/v1/openapi.json").get_json()
    assert "/projects" in doc["paths"]
    assert not any("delete" in v for k, v in doc["paths"].items() if k in ("/projects", "/projects/{id}"))


def test_settings_never_return_tokens(ui):
    s = ui.open_ui("GET", "/settings").get_json()
    assert s["api_token_set"] is True and s["linkwarden_token_set"] is True
    assert "secret-token" not in str(s) and "lw-token" not in str(s)
    ui.open_ui("PUT", "/settings", json={"ollama_url": "http://ollama:11434/", "ollama_model": "m"})
    assert ui.open_ui("GET", "/settings").get_json()["ollama_url"] == "http://ollama:11434"
    assert ui.open_ui("PUT", "/settings", json={"ollama_url": "ftp://x"}).status_code == 422


def test_export(ui):
    make(ui, "Exported")
    data = ui.open_ui("GET", "/export").get_json()
    assert data["projects"][0]["name"] == "Exported" and data["projects"][0]["log"]
