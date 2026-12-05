"""Small Linkwarden client.

The tracker reads collections, tags and links, creates links, and can ask
Linkwarden to snapshot ("archive") a link. It never deletes or edits anything.
Endpoint details follow Linkwarden's public API documentation and should be
checked against the installed Linkwarden version.
"""
import requests


class LinkwardenError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


class LinkwardenClient:
    def __init__(self, base_url, token, timeout=10):
        self.base = (base_url or "").rstrip("/")
        self.token = token or ""
        self.timeout = timeout

    @property
    def configured(self):
        return bool(self.base and self.token)

    def _call(self, method, path, **kwargs):
        if not self.base:
            raise LinkwardenError("Linkwarden URL is not set (Settings)")
        if not self.token:
            raise LinkwardenError("LINKWARDEN_TOKEN is not set in the Dockge stack")
        try:
            resp = requests.request(
                method,
                self.base + path,
                headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"},
                timeout=self.timeout,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise LinkwardenError(f"Could not reach Linkwarden ({type(exc).__name__})")
        if resp.status_code in (401, 403):
            raise LinkwardenError("Linkwarden rejected the token (check LINKWARDEN_TOKEN)")
        if resp.status_code == 404:
            raise LinkwardenError("Linkwarden could not find that item (it may have been removed there)")
        if resp.status_code >= 400:
            raise LinkwardenError(f"Linkwarden returned an error (HTTP {resp.status_code})")
        try:
            return resp.json()
        except ValueError:
            raise LinkwardenError("Linkwarden returned something that is not JSON")

    @staticmethod
    def _items(data):
        if isinstance(data, dict):
            data = data.get("response", data.get("data", []))
        return data if isinstance(data, list) else []

    def collections(self):
        return [
            {"id": c.get("id"), "name": c.get("name", "")}
            for c in self._items(self._call("GET", "/api/v1/collections"))
            if isinstance(c, dict)
        ]

    def tags(self):
        return [
            {"id": t.get("id"), "name": t.get("name", "")}
            for t in self._items(self._call("GET", "/api/v1/tags"))
            if isinstance(t, dict)
        ]

    def links(self, ref_type, ref_id):
        param = "collectionId" if ref_type == "collection" else "tagId"
        data = self._call("GET", "/api/v1/links", params={param: ref_id})
        out = []
        for link in self._items(data):
            if not isinstance(link, dict):
                continue
            out.append(
                {
                    "id": link.get("id"),
                    "name": link.get("name") or link.get("url") or "",
                    "url": link.get("url") or "",
                    "tags": [t.get("name") for t in link.get("tags", []) if isinstance(t, dict)],
                }
            )
        return out

    def create_link(self, url, name, ref):
        body = {"url": url, "name": name or "", "tags": []}
        if ref["type"] == "collection":
            body["collection"] = {"id": ref["id"], "name": ref.get("name") or ""}
        else:
            body["tags"] = [{"name": ref.get("name") or ""}]
        data = self._call("POST", "/api/v1/links", json=body)
        link = data.get("response") if isinstance(data, dict) else None
        link = link if isinstance(link, dict) else {}
        return {"id": link.get("id"), "name": link.get("name") or name or url, "url": link.get("url") or url}

    def snapshot(self, link_id):
        self._call("PUT", f"/api/v1/links/{int(link_id)}/archive")
        return {"requested": True, "link_id": int(link_id)}
