import pytest

from app import auth
from conftest import make

PW = "correct horse"
H = {"X-Requested-With": "tracker"}


@pytest.fixture(autouse=True)
def no_old_failures():
    auth._fails.clear()


@pytest.fixture
def tokens(app):
    app.config.update(CLAUDE_TOKEN="home-ct", WORK_CLAUDE_TOKEN="work-ct")


def set_password(client, new=PW, current=""):
    return client.post("/ui/auth/password", json={"new": new, "current": current}, headers=H)


def mcp(app, token, name, args):
    return app.test_client().post("/mcp", headers={"Authorization": "Bearer " + token},
                                  json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})


def say(app, token, name, args):
    return mcp(app, token, name, args).get_json()["result"]["content"][0]["text"]


def names(ui, query):
    return [p["name"] for p in ui.get("/ui/projects" + query).get_json()["projects"]]


def test_projects_start_in_home_and_lists_are_separate(ui):
    make(ui, "House", tags=["diy"])
    make(ui, "Job", area="work", tags=["office"])
    assert names(ui, "?area=home") == ["House"] and names(ui, "?area=work") == ["Job"]
    assert [t["name"] for t in ui.get("/ui/tags?area=work").get_json()["tags"]] == ["office"]
    assert "House" not in ui.get("/ui/ai-context?area=work").get_json()["text"]
    ui.open_ui("POST", "/status?area=work", json={"status_updates": [{"project": "Pasted", "stages": ["A"]}]})
    assert "Pasted" in names(ui, "?area=work")


def test_the_rest_api_cannot_move_or_share_projects(ui, api):
    p = make(ui)
    api.open_api("PATCH", f"/projects/{p['id']}", json={"area": "work", "work_share": True})
    after = ui.get(f"/ui/projects/{p['id']}").get_json()
    assert after["area"] == "home" and after["work_share"] is False


def test_work_claude_is_off_without_a_web_password(app, ui, tokens):
    assert mcp(app, "work-ct", "list_projects", {}).status_code == 401
    assert set_password(ui).status_code == 200
    assert mcp(app, "work-ct", "list_projects", {}).status_code == 200


def test_work_token_equal_to_the_home_token_is_refused(app, ui, tokens):
    set_password(ui)
    app.config["WORK_CLAUDE_TOKEN"] = "home-ct"
    assert mcp(app, "home-ct", "list_projects", {}).status_code == 401


def test_work_claude_sees_only_work_and_shared(app, ui, tokens):
    secret = make(ui, "Private", stages=["Secret"])
    shared = make(ui, "Shared")
    make(ui, "Job", area="work")
    set_password(ui)
    ui.open_ui("PATCH", f"/projects/{shared['id']}", json={"work_share": True})
    listing = say(app, "work-ct", "list_projects", {})
    assert "Job" in listing and "Shared" in listing and "Private" not in listing
    assert "Secret" not in say(app, "work-ct", "get_project", {"project": "Private"})
    for entry in ({"project": "Private", "next_step": "x"}, {"name": "Private", "next_step": "x"}):
        assert "not shared" in say(app, "work-ct", "tasker_update", {"update": entry})
    assert ui.get(f"/ui/projects/{secret['id']}").get_json()["next_step"] == ""
    ui.open_ui("PATCH", f"/projects/{shared['id']}", json={"work_share": False})
    assert "Shared" not in say(app, "work-ct", "list_projects", {})


def test_home_claude_cannot_reach_a_hidden_project_through_the_name_key(app, ui, tokens):
    p = make(ui, "Private")
    assert "not shared" in say(app, "home-ct", "tasker_update", {"update": {"name": "Private", "next_step": "x"}})
    assert ui.get(f"/ui/projects/{p['id']}").get_json()["next_step"] == ""


def test_work_claude_creations_go_to_work_and_stay_from_home_claude(app, ui, tokens):
    set_password(ui)
    say(app, "work-ct", "tasker_update", {"update": {"project": "Rollout", "stages": ["Plan"], "area": "home"}})
    p = ui.get("/ui/projects").get_json()["projects"][0]
    assert p["area"] == "work" and p["ai_access"] is False
    assert "Rollout" not in say(app, "home-ct", "list_projects", {})
    ui.open_ui("PATCH", f"/projects/{p['id']}", json={"area": "home"})
    assert "Rollout" not in say(app, "work-ct", "list_projects", {})


def test_work_token_is_useless_on_the_rest_api(app, ui, tokens):
    set_password(ui)
    assert app.test_client().get("/api/v1/projects", headers={"Authorization": "Bearer work-ct"}).status_code == 401


def test_password_locks_the_page_and_all_web_data(app, ui, api):
    p = make(ui)
    assert set_password(ui).status_code == 200
    assert ui.get("/ui/projects").status_code == 200          # the browser that set it stays signed in
    stranger = app.test_client()
    for path in ("/ui/projects", f"/ui/projects/{p['id']}", "/ui/export", "/ui/settings", "/ui/unseen", "/ui/ai-context"):
        assert stranger.get(path).status_code == 401, path
    assert stranger.post("/ui/projects", json={"name": "x"}, headers=H).status_code == 401
    assert b"signin" in stranger.get("/").data
    assert b"signin" not in ui.get("/").data
    assert set_password(stranger, "another password").status_code == 401
    assert api.open_api("GET", "/projects").status_code == 200   # tokens work as before
    assert PW not in str(ui.get("/ui/export").get_json()) + str(ui.get("/ui/settings").get_json())


def test_sign_in_out_and_remembered_for_30_days(app, ui):
    set_password(ui)
    other = app.test_client()
    assert other.post("/ui/auth/login", json={"password": "wrong"}, headers=H).status_code == 401
    r = other.post("/ui/auth/login", json={"password": PW}, headers=H)
    cookie = r.headers["Set-Cookie"]
    assert r.status_code == 200 and "Max-Age=2592000" in cookie and "HttpOnly" in cookie
    assert other.get("/ui/projects").status_code == 200
    other.post("/ui/auth/logout", headers=H)
    assert other.get("/ui/projects").status_code == 401


def test_repeated_wrong_passwords_are_slowed(app, ui):
    set_password(ui)
    other = app.test_client()
    for _ in range(5):
        other.post("/ui/auth/login", json={"password": "wrong"}, headers=H)
    assert other.post("/ui/auth/login", json={"password": PW}, headers=H).status_code == 429


def test_change_needs_current_password_and_signs_others_out(app, ui):
    set_password(ui)
    other = app.test_client()
    other.post("/ui/auth/login", json={"password": PW}, headers=H)
    assert set_password(ui, "new password 1", current="nope").status_code == 403
    assert set_password(ui, "short", current=PW).status_code == 422
    assert set_password(ui, "new password 1", current=PW).status_code == 200
    assert other.get("/ui/projects").status_code == 401 and ui.get("/ui/projects").status_code == 200


def test_reset_from_the_console_opens_the_page_again(app, ui):
    set_password(ui)
    auth.reset(app.config["DB_PATH"])
    assert app.test_client().get("/ui/projects").status_code == 200
