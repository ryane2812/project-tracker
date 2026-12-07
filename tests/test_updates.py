from app import updatecheck as u


def test_newer_commit_means_update(monkeypatch):
    assert u.compare(1000, {"time": 5000})
    assert not u.compare(1000, {"time": 1200})   # same build still finishing
    assert not u.compare(None, {"time": 5000})


def test_check_and_apply(ui, monkeypatch):
    monkeypatch.setattr(u, "_cache", {"at": 0.0, "data": None})
    monkeypatch.setattr(u, "_latest", lambda: {"sha": "abc1234", "message": "x", "time": 5000})
    monkeypatch.setattr(u, "built_at", lambda: 1)
    monkeypatch.delenv("WATCHTOWER_URL", raising=False)
    r = ui.get("/ui/update/check?fresh=1").get_json()
    assert r["available"] and not r["can_apply"]
    assert ui.post("/ui/update/apply", headers={"X-Requested-With": "tracker"}).status_code == 400
    monkeypatch.setenv("WATCHTOWER_URL", "http://w:8080"); monkeypatch.setenv("WATCHTOWER_TOKEN", "t")
    monkeypatch.setattr(u, "_post", lambda: None)
    assert ui.post("/ui/update/apply", headers={"X-Requested-With": "tracker"}).get_json() == {"started": True}
