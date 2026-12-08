"""SQLite connection handling and schema migrations."""
import sqlite3

from flask import current_app, g, has_request_context, request

MIGRATIONS = [
    """
    CREATE TABLE projects(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT NOT NULL,
      next_step TEXT NOT NULL DEFAULT '',
      notes TEXT NOT NULL DEFAULT '',
      ongoing INTEGER NOT NULL DEFAULT 0,
      hoped_for_date TEXT,
      sort_order REAL NOT NULL DEFAULT 0,
      linkwarden_type TEXT,
      linkwarden_id INTEGER,
      linkwarden_name TEXT,
      current_stage_id INTEGER,
      archived INTEGER NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      last_activity_at TEXT NOT NULL
    );
    CREATE UNIQUE INDEX idx_projects_name_active ON projects(lower(name)) WHERE archived=0;
    CREATE TABLE stages(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
      name TEXT NOT NULL,
      position INTEGER NOT NULL
    );
    CREATE INDEX idx_stages_project ON stages(project_id, position);
    CREATE TABLE tags(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT NOT NULL,
      key TEXT NOT NULL UNIQUE
    );
    CREATE TABLE project_tags(
      project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
      tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
      PRIMARY KEY(project_id, tag_id)
    );
    CREATE TABLE log(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
      ts TEXT NOT NULL,
      text TEXT NOT NULL,
      source TEXT NOT NULL,
      auto INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_log_project ON log(project_id, id);
    CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE conversations(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      title TEXT NOT NULL,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    CREATE TABLE messages(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
      role TEXT NOT NULL,
      content TEXT NOT NULL DEFAULT '',
      tool_calls TEXT,
      tool_name TEXT,
      display TEXT,
      ts TEXT NOT NULL
    );
    CREATE INDEX idx_messages_conv ON messages(conversation_id, id);
    CREATE TABLE proposals(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
      kind TEXT NOT NULL,
      payload TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'pending',
      result TEXT,
      created_at TEXT NOT NULL
    );
    """,
    """
    ALTER TABLE stages ADD COLUMN notes TEXT NOT NULL DEFAULT '';
    CREATE TABLE stage_tasks(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      stage_id INTEGER NOT NULL REFERENCES stages(id) ON DELETE CASCADE,
      text TEXT NOT NULL,
      done INTEGER NOT NULL DEFAULT 0,
      position INTEGER NOT NULL
    );
    CREATE INDEX idx_stage_tasks ON stage_tasks(stage_id, position);
    """,
    """
    ALTER TABLE messages ADD COLUMN thinking TEXT;
    """,
    """
    ALTER TABLE conversations ADD COLUMN project_id INTEGER;
    """,
    """
    ALTER TABLE projects ADD COLUMN ai_access INTEGER NOT NULL DEFAULT 0;
    """,
    """
    ALTER TABLE projects ADD COLUMN logo TEXT NOT NULL DEFAULT '';
    CREATE TABLE project_links(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
      label TEXT NOT NULL,
      url TEXT NOT NULL,
      position INTEGER NOT NULL
    );
    CREATE INDEX idx_project_links ON project_links(project_id, position);
    """,
    # Change tracking ("what changed since I last looked"). The triggers record who made each change using
    # change_src(), a function registered in connect(): "api" for a request from an outside agent (the REST API
    # or the Claude connector), "web" for everything else. Nothing in service.py has to know about it.
    """
    ALTER TABLE projects ADD COLUMN last_seen_at TEXT;
    ALTER TABLE projects ADD COLUMN ext_changed_at TEXT NOT NULL DEFAULT '';
    ALTER TABLE projects ADD COLUMN next_step_ext_at TEXT NOT NULL DEFAULT '';
    ALTER TABLE projects ADD COLUMN notes_ext_at TEXT NOT NULL DEFAULT '';
    ALTER TABLE stages ADD COLUMN changed_at TEXT NOT NULL DEFAULT '';
    ALTER TABLE stages ADD COLUMN changed_src TEXT NOT NULL DEFAULT '';
    ALTER TABLE stage_tasks ADD COLUMN changed_at TEXT NOT NULL DEFAULT '';
    ALTER TABLE stage_tasks ADD COLUMN changed_src TEXT NOT NULL DEFAULT '';
    UPDATE projects SET last_seen_at = strftime('%Y-%m-%dT%H:%M:%fZ','now');

    CREATE TRIGGER seen_project_new AFTER INSERT ON projects BEGIN
      UPDATE projects SET
        last_seen_at = CASE WHEN change_src()='web' THEN NEW.created_at ELSE NULL END,
        ext_changed_at = CASE WHEN change_src()='web' THEN '' ELSE NEW.created_at END
      WHERE id=NEW.id;
    END;
    CREATE TRIGGER seen_next_step AFTER UPDATE OF next_step ON projects
    WHEN NEW.next_step IS NOT OLD.next_step BEGIN
      UPDATE projects SET
        next_step_ext_at = CASE WHEN change_src()='web' THEN '' ELSE strftime('%Y-%m-%dT%H:%M:%fZ','now') END,
        ext_changed_at = CASE WHEN change_src()='web' THEN ext_changed_at ELSE strftime('%Y-%m-%dT%H:%M:%fZ','now') END
      WHERE id=NEW.id;
    END;
    CREATE TRIGGER seen_notes AFTER UPDATE OF notes ON projects
    WHEN NEW.notes IS NOT OLD.notes BEGIN
      UPDATE projects SET
        notes_ext_at = CASE WHEN change_src()='web' THEN '' ELSE strftime('%Y-%m-%dT%H:%M:%fZ','now') END,
        ext_changed_at = CASE WHEN change_src()='web' THEN ext_changed_at ELSE strftime('%Y-%m-%dT%H:%M:%fZ','now') END
      WHERE id=NEW.id;
    END;
    CREATE TRIGGER seen_current_stage AFTER UPDATE OF current_stage_id ON projects
    WHEN NEW.current_stage_id IS NOT OLD.current_stage_id AND NEW.current_stage_id IS NOT NULL BEGIN
      UPDATE stages SET changed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), changed_src=change_src() WHERE id=NEW.current_stage_id;
      UPDATE projects SET ext_changed_at = CASE WHEN change_src()='web' THEN ext_changed_at ELSE strftime('%Y-%m-%dT%H:%M:%fZ','now') END
      WHERE id=NEW.id;
    END;
    CREATE TRIGGER seen_log AFTER INSERT ON log WHEN change_src()!='web' BEGIN
      UPDATE projects SET ext_changed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=NEW.project_id;
    END;
    CREATE TRIGGER seen_stage_new AFTER INSERT ON stages BEGIN
      UPDATE stages SET changed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), changed_src=change_src() WHERE id=NEW.id;
      UPDATE projects SET ext_changed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=NEW.project_id AND change_src()!='web';
    END;
    CREATE TRIGGER seen_stage_edit AFTER UPDATE OF name, notes ON stages
    WHEN NEW.name IS NOT OLD.name OR NEW.notes IS NOT OLD.notes BEGIN
      UPDATE stages SET changed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), changed_src=change_src() WHERE id=NEW.id;
      UPDATE projects SET ext_changed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=NEW.project_id AND change_src()!='web';
    END;
    CREATE TRIGGER seen_task_new AFTER INSERT ON stage_tasks BEGIN
      UPDATE stage_tasks SET changed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), changed_src=change_src() WHERE id=NEW.id;
      UPDATE projects SET ext_changed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
      WHERE id=(SELECT project_id FROM stages WHERE id=NEW.stage_id) AND change_src()!='web';
    END;
    CREATE TRIGGER seen_task_edit AFTER UPDATE OF text, done ON stage_tasks
    WHEN NEW.text IS NOT OLD.text OR NEW.done IS NOT OLD.done BEGIN
      UPDATE stage_tasks SET changed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'), changed_src=change_src() WHERE id=NEW.id;
      UPDATE projects SET ext_changed_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
      WHERE id=(SELECT project_id FROM stages WHERE id=NEW.stage_id) AND change_src()!='web';
    END;
    """,
    # Work / Home lists, and the web page password (kept out of `settings` so it is never listed or exported).
    """
    ALTER TABLE projects ADD COLUMN area TEXT NOT NULL DEFAULT 'home';
    ALTER TABLE projects ADD COLUMN work_share INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE web_auth(id INTEGER PRIMARY KEY CHECK(id=1), password_hash TEXT NOT NULL);
    CREATE TABLE web_sessions(token_hash TEXT PRIMARY KEY, expires_at INTEGER NOT NULL);
    """,
]


def change_source():
    """Who is making the change: "api" for an outside agent (REST API token or Claude connector), else "web"."""
    if has_request_context() and request.path.startswith(("/api/", "/mcp")):
        return "api"
    return "web"


def connect(path):
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    # The change-tracking triggers (migration 7) call change_src(); every connection must know it.
    conn.execute("PRAGMA trusted_schema=ON")
    conn.create_function("change_src", 0, change_source)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.DatabaseError:
        pass
    return conn


def migrate(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version(version INTEGER NOT NULL)")
    row = conn.execute("SELECT version FROM schema_version").fetchone()
    if row is None:
        conn.execute("INSERT INTO schema_version VALUES (0)")
        current = 0
    else:
        current = row[0]
    conn.commit()
    for number, sql in enumerate(MIGRATIONS[current:], start=current + 1):
        conn.executescript(sql)
        conn.execute("UPDATE schema_version SET version=?", (number,))
        conn.commit()


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DB_PATH"])
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()
