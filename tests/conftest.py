import pytest

from app import create_app

H = {"X-Requested-With": "tracker"}


@pytest.fixture
def app(tmp_path):
    return create_app(
        {
            "DB_PATH": str(tmp_path / "t.db"),
            "API_TOKEN": "secret-token",
            "LINKWARDEN_TOKEN": "lw-token",
            "TESTING": True,
        }
    )


@pytest.fixture
def ui(app):
    c = app.test_client()
    c.open_ui = lambda method, path, **kw: c.open("/ui" + path, method=method, headers=H, **kw)
    return c


@pytest.fixture
def api(app):
    c = app.test_client()
    h = {"Authorization": "Bearer secret-token"}
    c.open_api = lambda method, path, **kw: c.open("/api/v1" + path, method=method, headers=h, **kw)
    return c


def make(ui, name="Garage", **extra):
    r = ui.open_ui("POST", "/projects", json={"name": name, **extra})
    assert r.status_code == 201, r.get_json()
    return r.get_json()
