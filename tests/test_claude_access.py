import pytest

H = {"Authorization": "Bearer ct"}


def rpc(client, method, params=None, mid=1, headers=H):
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}, headers=headers)


def call(client, name, args):
    r = rpc(client, "tools/call", {"name": name, "arguments": args}).get_json()["result"]
    return r["content"][0]["text"]


@pytest.fixture
def client(app):
    return app.test_client()


def test_needs_its_own_token(app, client):
    app.config["CLAUDE_TOKEN"] = "ct"
    assert client.post("/mcp", json={}).status_code == 401
    assert rpc(client, "tools/list", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert rpc(client, "tools/list", headers={"Authorization": "Bearer " + app.config.get("API_TOKEN", "x")}).status_code == 401
    names = [t["name"] for t in rpc(client, "tools/list").get_json()["result"]["tools"]]
    assert names == ["list_projects", "get_project", "tasker_update"]
    assert rpc(client, "initialize", {"protocolVersion": "2025-03-26"}).get_json()["result"]["serverInfo"]["name"] == "tasker"


def test_sees_only_shared_projects_and_ones_it_creates(app, client, ui):
    app.config["CLAUDE_TOKEN"] = "ct"
    ui.open_ui("POST", "/status", json={"status_updates": [
        {"project": "Private", "stages": [{"name": "Secret step", "tasks": ["hidden task"]}]},
        {"project": "Shared", "stages": [{"name": "Open step", "tasks": ["visible task"]}]}]})
    pids = {p["name"]: p["id"] for p in ui.get("/ui/projects").get_json()["projects"]}
    assert "No projects are shared" in call(client, "list_projects", {})
    ui.open_ui("PATCH", f"/projects/{pids['Shared']}", json={"ai_access": True})
    listing = call(client, "list_projects", {})
    assert "Shared" in listing and "Private" not in listing
    assert "visible task" in call(client, "get_project", {"project": "shared"})
    assert "No shared project" in call(client, "get_project", {"project": "Private"})
    assert "hidden task" not in call(client, "get_project", {"project": "Private"})
    # cannot touch or reveal an unshared project
    out = call(client, "tasker_update", {"update": {"project": "Private", "done": ["hidden task"], "summary": "x"}})
    assert "not shared" in out
    task = ui.get(f"/ui/projects/{pids['Private']}").get_json()["stages"][0]["tasks"][0]
    assert task["done"] is False
    # a project it creates is shared automatically
    out = call(client, "tasker_update", {"update": {"project": "Made by Claude", "overview": "o", "stages": [{"name": "A", "tasks": ["t"]}]}})
    assert "created the project" in out
    assert "Made by Claude" in call(client, "list_projects", {})
    # and it can update a shared one
    assert "ticked" in call(client, "tasker_update", {"update": {"project": "Shared", "done": ["visible task"]}})
    ui.open_ui("PATCH", f"/projects/{pids['Shared']}", json={"ai_access": False})
    assert "Shared" not in call(client, "list_projects", {})


def test_notification_gets_no_reply(app, client):
    app.config["CLAUDE_TOKEN"] = "ct"
    r = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=H)
    assert r.status_code == 202
