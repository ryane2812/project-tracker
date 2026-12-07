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

    def fake_post(url, json=None, timeout=None, headers=None):
        seen.append(json)
        r = replies.pop(0)
        msg = {"role": "assistant", "content": r.get("content", ""), "reasoning_content": r.get("thinking", "")}
        if r.get("tool_calls"):
            msg["tool_calls"] = [{"id": f"c{i}", "type": "function", "function": {"name": c["function"]["name"], "arguments": __import__("json").dumps(c["function"]["arguments"])}}
                                 for i, c in enumerate(r["tool_calls"])]
        return FakeResp({"choices": [{"message": msg}]})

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
    assert r.status_code == 502 and "model server" in r.get_json()["message"]
    assert ui.open_ui("GET", "/projects").status_code == 200


def test_model_without_tool_support_is_explained(ui, monkeypatch):
    monkeypatch.setattr(chat.requests, "post", lambda *a, **k: FakeResp({"error": {"message": "registry.ollama.ai/x does not support tools"}}, 400))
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


# ------------------------------------------------------------ photo of notes

import base64

JPEG = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0" + b"0" * 50).decode()


def test_photo_is_read_then_proposed_and_nothing_saved_until_confirmed(ui, monkeypatch):
    make(ui, "Kitchen remodel", stages=["Demo", "Electrical", "Drywall"])
    cid = new_conv(ui)
    seen = script_ollama(monkeypatch, [
        say("Oven/Range\nRip out wall and hvac exhaust\n40 amp breaker -> 8 wire -> outlet"),
        call("propose_project_update", project="kitchen", tasks=[{"stage": "Electrical", "task": "Run 8 wire from the 40 amp breaker"}],
             step_notes=[{"stage": "Electrical", "note": "Box 5 in up from the exhaust, as middle as possible"}], next_step="Run the oven wire"),
        say("This looks like the oven wiring for the kitchen."),
    ])
    r = ui.open_ui("POST", f"/chat/conversations/{cid}/messages", json={"images": [JPEG]})
    assert r.status_code == 200, r.get_json()
    # first call is the vision read, with the image and no tools
    assert any(part.get("type") == "image_url" for part in seen[0]["messages"][0]["content"]) and "tools" not in seen[0]
    # later calls carry the transcription as text and never the image
    assert "40 amp breaker" in seen[1]["messages"][-1]["content"]
    assert not any(isinstance(m["content"], list) for m in seen[1]["messages"])
    conv = r.get_json()
    prop = conv["proposals"][0]
    assert prop["kind"] == "update" and prop["status"] == "pending"
    p = ui.open_ui("GET", "/projects").get_json()["projects"][0]
    assert p["next_step"] == "" or p["next_step"] != "Run the oven wire"
    assert ui.open_ui("POST", f"/chat/proposals/{prop['id']}/confirm").status_code == 200
    full = ui.open_ui("GET", f"/projects/{p['id']}").get_json()
    elec = next(s for s in full["stages"] if s["name"] == "Electrical")
    assert [t["text"] for t in elec["tasks"]] == ["Run 8 wire from the 40 amp breaker"]
    assert "5 in up" in elec["notes"] and full["next_step"] == "Run the oven wire"


def test_photo_can_become_a_new_project_with_step_details(ui, monkeypatch):
    cid = new_conv(ui)
    script_ollama(monkeypatch, [
        say("Oven/Range ..."),
        call("propose_project", name="Oven/Range", stages=["Demo", "Wire", "Drywall"],
             step_details=[{"stage": "Wire", "notes": "50 amp receptacle, as middle as possible", "tasks": ["40 amp breaker", "8 wire to the outlet"]}]),
        say("New project."),
    ])
    conv = ui.open_ui("POST", f"/chat/conversations/{cid}/messages", json={"images": [JPEG], "text": "new project"}).get_json()
    prop = conv["proposals"][0]
    ui.open_ui("POST", f"/chat/proposals/{prop['id']}/confirm")
    pid = ui.open_ui("GET", "/projects").get_json()["projects"][0]["id"]
    wire = next(s for s in ui.open_ui("GET", f"/projects/{pid}").get_json()["stages"] if s["name"] == "Wire")
    assert [t["text"] for t in wire["tasks"]] == ["40 amp breaker", "8 wire to the outlet"] and "50 amp" in wire["notes"]


def test_bad_pictures_are_rejected(ui, monkeypatch):
    cid = new_conv(ui)
    script_ollama(monkeypatch, [])
    for images in (["not base64 !!"], [base64.b64encode(b"GIF89a....").decode()], [JPEG] * 4):
        r = ui.open_ui("POST", f"/chat/conversations/{cid}/messages", json={"images": images})
        assert r.status_code == 422


def test_model_without_vision_gets_a_clear_message(ui, monkeypatch):
    cid = new_conv(ui)
    monkeypatch.setattr(chat.requests, "post", lambda *a, **k: FakeResp({"error": {"message": "this model does not support images"}}, 400))
    r = ui.open_ui("POST", f"/chat/conversations/{cid}/messages", json={"images": [JPEG]})
    assert r.status_code == 502 and "vision model" in r.get_json()["message"]


# ------------------------------------------------------------------ thinking

def test_thinking_is_shown_and_kept_out_of_the_reply(ui, monkeypatch):
    cid = new_conv(ui)
    seen = script_ollama(monkeypatch, [{"role": "assistant", "content": "Done.", "thinking": "The owner wants X, so I will say done."}])
    conv = talk(ui, cid, "hello").get_json()
    assert "reasoning_effort" not in seen[0]
    think = next(m for m in conv["messages"] if m.get("thinking"))
    assert "I will say done" in think["thinking"] and think["text"] == "Done."


def test_think_tags_in_text_are_moved_to_thinking(ui, monkeypatch):
    cid = new_conv(ui)
    script_ollama(monkeypatch, [say("<think>hmm, plan it</think>All set.")])
    m = talk(ui, cid, "hi").get_json()["messages"][-1]
    assert m["text"] == "All set." and m["thinking"] == "hmm, plan it"


def test_model_without_thinking_is_retried_plainly(ui, monkeypatch):
    cid = new_conv(ui)
    bodies = []

    ui.open_ui("PUT", "/settings", json={"llm_think": False})

    def fake_post(url, json=None, timeout=None, headers=None):
        bodies.append(dict(json))
        if "reasoning_effort" in json:
            return FakeResp({"error": {"message": '"x" does not support reasoning effort'}}, 400)
        return FakeResp({"choices": [{"message": {"role": "assistant", "content": "ok"}}]})

    monkeypatch.setattr(chat.requests, "post", fake_post)
    assert talk(ui, cid, "hi").status_code == 200
    assert len(bodies) == 2 and "reasoning_effort" not in bodies[1]


def test_thinking_can_be_turned_off_in_settings(ui, monkeypatch):
    ui.open_ui("PUT", "/settings", json={"llm_think": False})
    cid = new_conv(ui)
    seen = script_ollama(monkeypatch, [say("ok")])
    talk(ui, cid, "hi")
    assert seen[0]["reasoning_effort"] == "none"


def test_open_project_is_known_to_the_chat(ui, monkeypatch):
    p = make(ui, "Oven range")
    cid = new_conv(ui)
    seen = script_ollama(monkeypatch, [say("ok"), say("ok")])
    ui.open_ui("POST", f"/chat/conversations/{cid}/messages", json={"text": "go deeper", "project_id": p["id"]})
    assert "project \"Oven range\" open on screen right now" in seen[0]["messages"][0]["content"]
    ui.open_ui("POST", f"/chat/conversations/{cid}/messages", json={"text": "hi"})
    assert "open on screen right now" not in seen[1]["messages"][0]["content"]


def test_confirmed_proposal_reports_the_project_id_for_opening(ui, monkeypatch):
    cid = new_conv(ui)
    script_ollama(monkeypatch, [call("propose_project", name="Shed", stages=["A", "B"]), say("ok")])
    prop = talk(ui, cid, "new shed").get_json()["proposals"][0]
    out = ui.open_ui("POST", f"/chat/proposals/{prop['id']}/confirm").get_json()
    assert out["result"]["project_id"]
    conv = ui.open_ui("GET", f"/chat/conversations/{cid}").get_json()
    assert conv["proposals"][0]["result"]["project_id"] == out["result"]["project_id"]


def _conv_for(ui, pid):
    r = ui.open_ui("POST", "/chat/conversations", json={"project_id": pid})
    return r.get_json()


def test_each_project_has_its_own_chat_that_knows_the_project(ui, monkeypatch):
    p = make(ui, "Shed", stages=["Plan", "Build"])
    conv = _conv_for(ui, p["id"])
    assert conv["project_id"] == p["id"] and conv["title"] == "Shed"
    assert _conv_for(ui, p["id"])["id"] == conv["id"]  # reused, not duplicated
    seen = script_ollama(monkeypatch, [say("ok")])
    ui.open_ui("POST", f"/chat/conversations/{conv['id']}/messages", json={"text": "adjust the steps"})
    assert 'project "Shed" open on screen right now' in seen[0]["messages"][0]["content"]


def test_chat_can_reshape_steps_but_not_remove_filled_ones(ui, monkeypatch):
    p = make(ui, "Shed", stages=["Plan", "Build", "Paint"])
    sid = next(s["id"] for s in p["stages"] if s["name"] == "Build")
    ui.open_ui("POST", f"/projects/{p['id']}/stages/{sid}/tasks", json={"text": "frame walls"})
    conv = _conv_for(ui, p["id"])
    script_ollama(monkeypatch, [
        call("add_stage", project="Shed", name="Permits", position=1, notes="Check the setback rule", tasks=["Call the city"]),
        call("move_step", project="Shed", stage="Paint", position=2),
        call("remove_stage", project="Shed", stage="Build"),
        say("Done."),
    ])
    ui.open_ui("POST", f"/chat/conversations/{conv['id']}/messages", json={"text": "restructure"})
    got = ui.open_ui("GET", f"/projects/{p['id']}").get_json()
    names = [s["name"] for s in got["stages"]]
    assert names == ["Permits", "Paint", "Plan", "Build"]  # Build kept because it has a task
    permits = got["stages"][0]
    assert permits["notes"] == "Check the setback rule" and permits["tasks"][0]["text"] == "Call the city"


def test_creating_a_project_binds_the_conversation_to_it(ui, monkeypatch):
    cid = new_conv(ui)
    script_ollama(monkeypatch, [call("propose_project", name="Oven", stages=["A", "B"]), say("ok")])
    prop = talk(ui, cid, "new").get_json()["proposals"][0]
    out = ui.open_ui("POST", f"/chat/proposals/{prop['id']}/confirm").get_json()
    assert ui.open_ui("GET", f"/chat/conversations/{cid}").get_json()["project_id"] == out["result"]["project_id"]


def test_history_is_sent_in_openai_tool_format(ui, monkeypatch):
    make(ui, "Garage")
    cid = new_conv(ui)
    seen = script_ollama(monkeypatch, [call("add_log_entry", project="garage", text="x"), say("Logged.")])
    talk(ui, cid, "log x on garage")
    second = seen[1]["messages"]
    asst = next(m for m in second if m.get("tool_calls"))
    tool = next(m for m in second if m["role"] == "tool")
    assert asst["tool_calls"][0]["type"] == "function" and isinstance(asst["tool_calls"][0]["function"]["arguments"], str)
    assert tool["tool_call_id"] == asst["tool_calls"][0]["id"]


def test_key_is_sent_as_bearer_and_never_returned(ui, monkeypatch):
    r = ui.open_ui("PUT", "/settings", json={"llm_url": "http://lm:1234", "llm_api_key": "sekret"}).get_json()
    assert r["llm_url"] == "http://lm:1234/v1" and r["llm_key_set"] and "sekret" not in json.dumps(r)
    assert "sekret" not in json.dumps(ui.open_ui("GET", "/settings").get_json())
    heads = []

    def fake_post(url, json=None, timeout=None, headers=None):
        heads.append((url, headers))
        return FakeResp({"choices": [{"message": {"role": "assistant", "content": "ok"}}]})
    monkeypatch.setattr(chat.requests, "post", fake_post)
    talk(ui, new_conv(ui), "hi")
    assert heads[0][0] == "http://lm:1234/v1/chat/completions" and heads[0][1]["Authorization"] == "Bearer sekret"
    back = ui.open_ui("PUT", "/settings", json={"reset": ["llm_url", "llm_api_key"]}).get_json()
    assert back["llm_sources"]["url"] == "env" and not back["llm_key_set"]


def test_test_connection_reports_model_and_json(ui, monkeypatch):
    class G(FakeResp):
        pass
    monkeypatch.setattr(chat.requests, "get", lambda url, headers=None, timeout=None: G({"data": [{"id": "qwen3:8b"}]}))
    monkeypatch.setattr(chat.requests, "post", lambda url, json=None, timeout=None, headers=None: FakeResp({"choices": [{"message": {"content": '{"ok": true}'}}]}))
    ok = ui.open_ui("POST", "/settings/test-llm", json={"llm_url": "http://h:1234/v1", "llm_model": "qwen3:8b"}).get_json()
    assert ok["reachable"] and ok["model_found"] and ok["json_ok"] and ok["models"] == ["qwen3:8b"]
    bad = ui.open_ui("POST", "/settings/test-llm", json={"llm_url": "http://h:1234/v1", "llm_model": "nope"}).get_json()
    assert bad["model_found"] is False and "nope" in bad["error"]


def test_get_models_needs_no_valid_model(ui, monkeypatch):
    monkeypatch.setattr(chat.requests, "get", lambda url, headers=None, timeout=None: FakeResp({"data": [{"id": "qwen3.5-9b"}, {"id": "gemma"}]}))
    r = ui.open_ui("POST", "/settings/models", json={"llm_url": "http://h:1234"}).get_json()
    assert r["models"] == ["gemma", "qwen3.5-9b"] and r["error"] is None
