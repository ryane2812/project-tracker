"""Glue between projects and Linkwarden (used by the web UI, API and chat)."""
from flask import current_app

from . import service
from .linkwarden import LinkwardenClient, LinkwardenError


def client_for(db):
    settings = service.get_settings(db)
    return LinkwardenClient(settings["linkwarden_url"], current_app.config.get("LINKWARDEN_TOKEN", ""))


def _ref(db, pid):
    row = service._row(db, pid)
    if not row["linkwarden_type"]:
        raise service.Invalid("This project is not linked to a Linkwarden collection or tag yet")
    return {"type": row["linkwarden_type"], "id": row["linkwarden_id"], "name": row["linkwarden_name"]}


def get_links(db, pid):
    ref = _ref(db, pid)
    return {"ref": ref, "links": client_for(db).links(ref["type"], ref["id"])}


def add_link(db, pid, url, name=None, source="web"):
    if not isinstance(url, str) or not url.strip().lower().startswith(("http://", "https://")):
        raise service.Invalid("url must start with http:// or https://")
    ref = _ref(db, pid)
    link = client_for(db).create_link(url.strip(), (name or "").strip(), ref)
    service._add_log(db, pid, f"Added link: {link['name'] or url}", source, True)
    service._touch(db, pid)
    db.commit()
    return link


def snapshot_link(db, pid, link_id):
    _ref(db, pid)
    if isinstance(link_id, bool) or not isinstance(link_id, int):
        raise service.Invalid("link_id must be a number")
    return client_for(db).snapshot(link_id)


__all__ = ["get_links", "add_link", "snapshot_link", "client_for", "LinkwardenError"]
