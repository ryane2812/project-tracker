import logging
import os

from flask import Flask, jsonify, send_from_directory

from . import db as dbmod
from .api import make_blueprint, openapi_document
from .linkwarden import LinkwardenError
from .service import ServiceError


def create_app(config=None):
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    data_dir = os.environ.get("DATA_DIR", "/data")
    app.config.update(
        DB_PATH=os.path.join(data_dir, "tracker.db"),
        API_TOKEN=os.environ.get("API_TOKEN", ""),
        CLAUDE_TOKEN=os.environ.get("CLAUDE_TOKEN", ""),
        LINKWARDEN_TOKEN=os.environ.get("LINKWARDEN_TOKEN", ""),
        MAX_CONTENT_LENGTH=12 * 1024 * 1024,
    )
    if config:
        app.config.update(config)
    logging.basicConfig(level=logging.INFO)
    os.makedirs(os.path.dirname(app.config["DB_PATH"]) or ".", exist_ok=True)
    conn = dbmod.connect(app.config["DB_PATH"])
    dbmod.migrate(conn)
    conn.close()
    app.teardown_appcontext(dbmod.close_db)

    app.register_blueprint(make_blueprint("api", "api", True), url_prefix="/api/v1")
    app.register_blueprint(make_blueprint("ui", "web", False), url_prefix="/ui")

    from .seen import bp as seen_bp
    app.register_blueprint(seen_bp, url_prefix="/ui")

    from .claude_access import bp as claude_bp
    app.register_blueprint(claude_bp, url_prefix="/mcp")

    @app.get("/api/v1/openapi.json")
    def openapi():
        return jsonify(openapi_document())

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/healthz")
    def health():
        return jsonify(ok=True)

    @app.errorhandler(ServiceError)
    def service_error(exc):
        body = {"error": exc.code, "message": exc.message}
        body.update(exc.extra)
        return jsonify(body), exc.status

    @app.errorhandler(LinkwardenError)
    def linkwarden_error(exc):
        return jsonify(error="linkwarden_unavailable", message=exc.message), 502

    @app.errorhandler(404)
    def not_found(_exc):
        return jsonify(error="not_found", message="Not found"), 404

    @app.errorhandler(405)
    def not_allowed(_exc):
        return jsonify(error="method_not_allowed", message="Method not allowed"), 405

    @app.errorhandler(413)
    def too_large(_exc):
        return jsonify(error="invalid", message="Request is too large"), 413

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        if resp.mimetype == "text/html":
            resp.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https: http:; frame-ancestors 'none'",
            )
        return resp

    return app

