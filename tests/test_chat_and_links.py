import json

import pytest
import requests

from app import chat
from conftest import make


class FakeResp:
    def __init__(self, data, status=200):
        self._data, self.status_code = data, status

    def json(self):
        return self._data


def script_ollama(monkeypatch, replies):
    """Make Ollama answer with the given assistant messages, one per call."""
    seen = []

    def fake_post(url, json=None, timeout=None):
        seen.append(json)
        return FakeResp({"message": replies.pop(0)})

    monkeypatch.setattr(chat.requests, "post", fake_post)
    return seen


def call(tool, **args):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": tool, "arguments": args}}]}


def say(text):
    return {"role": "assistant", "content": text}


def new_conv(ui):
    return ui.open_ui("POST", "/chat/conversations").get_json()["id"]


def talk(ui, cid, text):
    r = ui.open_ui("POST", f"/chat/conversations/{cid}/messages", json={"text": text})
    return r


def test_no_tool_can_delete_anything():
    names = {t["function"]["name"] for t in chat.TOOLS}
    assert not any("delete" in n or "remove_project" in n or "purge" in n for n in names)
    assert "delete_project" not in chat.TOOL_NAMES


def test_server_refuses_a_delete_the_model_invents(ui, monkeypatch):
    p = make(ui, "Keep me")
    cid = new_conv(ui)
    script_ollama(monkeypatch, [call("delete_project", project="Keep me"), say("I cannot delete.")])
    assert talk(ui, cid, "delete Keep me").status_code == 200
    assert ui.open_ui("GET", f"/projects/{p['id']}").status_code == 200
    assert ui.open_ui("DELETE", f"/projects/{p['id']}/log").status_code in (404, 405)


def test_log_entry_goes_to_the_right_project_and_chat_shows_it(ui, monkeypatch):
    p = make(ui, "Garage frame shop")
    make(ui, "Plex music player")
    cid = new_conv(ui)
    script_ollama(monkeypatch, [call("add_log_entry", project="garage", text="Finished the jig table"), say("Logged.")])
    conv = talk(ui, cid, "I got the jig table done on the garage project").get_json()
    assert any(m["role"] == "action" and "Garage frame shop" in m["text"] for m in conv["messages"])
    log = ui.open_ui("GET", f"/projects/{p['id']}/log").get_json()["log"]
    assert log[0]["text"] == "Finished the jig table" and log[0]["source"] == "chat"


def test_ambiguous_project_is_reported_to_the_model_not_guessed(ui, monkeypatch):
    make(ui, "Garage frame shop")
    make(ui, "Garage lighting")
    cid = new_conv(ui)
    seen = script_ollama(monkeypatch, [call("add_log_entry", project="garage", text="x"), say("Which garage project?")])
    talk(ui, cid, "log something on garage")
    tool_msg = [m for m in seen[1]["messages"] if m["role"] == "tool"][0]
    result = json.loads(tool_msg["content"])
    assert "more than one" in result["error"] and len(result["candidates"]) == 2


def test_new_project_is_only_proposed_until_confirmed(ui, monkeypatch):
    cid = new_conv(ui)
    script_ollama(
        monkeypatch,
        [call("propose_project", name="Shed", stages=["Design", "Build", "Paint"], tags=["Garage"]), say("Here is the plan.")],
    )
    conv = talk(ui, cid, "add a shed project").get_json()
    assert ui.open_ui("GET", "/projects").get_json()["total"] == 0
    prop = conv["proposals"][0]
    assert prop["status"] == "pending" and prop["payload"]["stages"] == ["Design", "Build", "Paint"]
    r = ui.open_ui("POST", f"/chat/proposals/{prop['id']}/confirm")
    assert r.status_code == 200
    projects = ui.open_ui("GET", "/projects").get_json()["projects"]
    assert projects[0]["name"] == "Shed" and projects[0]["tags"] == ["Garage"]
    assert ui.open_ui("POST", f"/chat/proposals/{prop['id']}/confirm").status_code == 409


def test_dismissed_proposal_saves_nothing(ui, monkeypatch):
    cid = new_conv(ui)
    script_ollama(monkeypatch, [call("propose_project", name="Nope", stages=["A"]), say("ok")])
    prop = talk(ui, cid, "x").get_json()["proposals"][0]
    ui.open_ui("POST", f"/chat/proposals/{prop['id']}/dismiss")
    assert ui.open_ui("GET", "/projects").get_json()["total"] == 0


def test_priority_suggestion_does_not_reorder_until_confirmed(ui, monkeypatch):
    a, b = make(ui, "A"), make(ui, "B")  # order: B, A
    cid = new_conv(ui)
    script_ollama(
        monkeypatch,
        [call("list_projects", sort="last_activity"), call("propose_reorder", projects=["A", "B"]), say("A first.")],
    )
    conv = talk(ui, cid, "what should I work on?").get_json()
    order = lambda: [p["name"] for p in ui.open_ui("GET", "/projects").get_json()["projects"]]
    assert order() == ["B", "A"]
    ui.open_ui("POST", f"/chat/proposals/{conv['proposals'][0]['id']}/confirm")
    assert order() == ["A", "B"]


def test_ollama_down_gives_a_clear_error_and_app_keeps_working(ui, monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("no route")

    monkeypatch.setattr(chat.requests, "post", boom)
    cid = new_conv(ui)
    r = talk(ui, cid, "hello")
    assert r.status_code == 502 and "Ollama" in r.get_json()["message"]
    assert ui.open_ui("GET", "/projects").status_code == 200


def test_model_without_tool_support_is_explained(ui, monkeypatch):
    monkeypatch.setattr(chat.requests, "post", lambda *a, **k: FakeResp({"error": "registry.ollama.ai/x does not support tools"}, 400))
    r = talk(ui, new_conv(ui), "hi")
    assert r.status_code == 502 and "tool calling" in r.get_json()["message"]


def test_conversations_are_kept(ui, monkeypatch):
    script_ollama(monkeypatch, [say("hello there")])
    cid = new_conv(ui)
    talk(ui, cid, "hi")
    again = ui.open_ui("GET", f"/chat/conversations/{cid}").get_json()
    assert [m["role"] for m in again["messages"]] == ["user", "assistant"]
    assert ui.open_ui("GET", "/chat/conversations").get_json()["conversations"][0]["title"] == "hi"


# ----------------------------------------------------------------- Linkwarden

def lw_mock(monkeypatch, handler):
    calls = []

    def fake(method, url, headers=None, timeout=None, **kw):
        calls.append((method, url, kw))
        return handler(method, url, kw)

    monkeypatch.setattr("app.linkwarden.requests.request", fake)
    return calls


def linked_project(ui):
    p = make(ui, "Garage")
    ui.open_ui("PUT", "/settings", json={"linkwarden_url": "http://lw:3000"})
    ui.open_ui("PATCH", f"/projects/{p['id']}", json={"linkwarden_ref": {"type": "collection", "id": 7, "name": "Garage"}})
    return p


def test_links_are_shown_live(ui, monkeypatch):
    p = linked_project(ui)
    calls = lw_mock(monkeypatch, lambda m, u, kw: FakeResp({"response": [{"id": 1, "name": "Jig plans", "url": "http://a", "tags": [{"name": "t"}]}]}))
    data = ui.open_ui("GET", f"/projects/{p['id']}/links").get_json()
    assert data["links"][0]["name"] == "Jig plans"
    assert calls[0][2]["params"] == {"collectionId": 7}


def test_add_link_and_snapshot_never_delete(ui, monkeypatch):
    p = linked_project(ui)
    calls = lw_mock(monkeypatch, lambda m, u, kw: FakeResp({"response": {"id": 5, "name": "Nice", "url": "http://x"}}))
    assert ui.open_ui("POST", f"/projects/{p['id']}/links", json={"url": "http://x", "name": "Nice"}).status_code == 201
    assert ui.open_ui("POST", f"/projects/{p['id']}/links/5/snapshot").status_code == 200
    assert [c[0] for c in calls] == ["POST", "PUT"]
    assert calls[0][2]["json"]["collection"]["id"] == 7
    assert "DELETE" not in [c[0] for c in calls]


def test_linkwarden_down_does_not_break_the_project(ui, monkeypatch):
    p = linked_project(ui)

    def boom(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr("app.linkwarden.requests.request", boom)
    r = ui.open_ui("GET", f"/projects/{p['id']}/links")
    assert r.status_code == 502 and "Linkwarden" in r.get_json()["message"]
    assert ui.open_ui("GET", f"/projects/{p['id']}").status_code == 200


def test_bad_linkwarden_token_is_explained(ui, monkeypatch):
    p = linked_project(ui)
    lw_mock(monkeypatch, lambda m, u, kw: FakeResp({}, 401))
    assert "token" in ui.open_ui("GET", f"/projects/{p['id']}/links").get_json()["message"]


def test_links_need_a_linked_collection(ui):
    p = make(ui)
    assert ui.open_ui("GET", f"/projects/{p['id']}/links").status_code == 422
