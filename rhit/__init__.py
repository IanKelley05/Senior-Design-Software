"""Application setup; no sockets or database connections at import time."""

from datetime import datetime
import os
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv
from flask import Blueprint, Flask, current_app, jsonify, render_template, request
import psycopg
from werkzeug.exceptions import BadRequest, RequestEntityTooLarge, UnsupportedMediaType

from . import database, processing, reception
from .processing import GRID


def create_app(test_config=None):
    root = Path(__file__).resolve().parent.parent
    # grab the local settings from our env file
    load_dotenv(root / ".env")
    app = Flask(__name__, template_folder=str(root / "web" / "templates"),
                static_folder=str(root / "web" / "static"))
    app.config.from_mapping(
        APP_HOST=os.getenv("APP_HOST", "127.0.0.1"),
        APP_PORT=int(os.getenv("APP_PORT", "5000")),
        PGHOST=os.getenv("PGHOST", "127.0.0.1"),
        PGPORT=int(os.getenv("PGPORT", "5432")),
        PGDATABASE=os.getenv("PGDATABASE", ""),
        PGUSER=os.getenv("PGUSER", ""),
        PGPASSWORD=os.getenv("PGPASSWORD", ""),
        PGCONNECT_TIMEOUT=max(2, int(os.getenv("PGCONNECT_TIMEOUT", "3"))),
        UDP_HOST=os.getenv("UDP_HOST", "127.0.0.1"),
        UDP_PORT=int(os.getenv("UDP_PORT", "5005")),
        SIMULATOR_URL="http://127.0.0.1:" + os.getenv("SIMULATOR_PORT", "5001"),
        VEST_REGIONS=os.getenv("VEST_REGIONS", "upper-left,upper-right,middle-left,middle-right,lower-left,lower-right"),
        HIT_FUTURE_TOLERANCE_SECONDS=int(os.getenv("HIT_FUTURE_TOLERANCE_SECONDS", "5")),
        MAX_CONTENT_LENGTH=16384,
    )
    if test_config:
        app.config.update(test_config)
    app.config["VEST_REGIONS"] = processing.parse_regions(app.config["VEST_REGIONS"])
    if app.config["HIT_FUTURE_TOLERANCE_SECONDS"] < 0:
        raise ValueError("HIT_FUTURE_TOLERANCE_SECONDS must be nonnegative")
    app.register_blueprint(web)
    app.cli.add_command(database.init_db_command)
    return app


# these routes connect the buttons on the page to the backend


web = Blueprint("web", __name__)


def serializable(value):
    # turn database dates and ids into values the browser can read
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {key: serializable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [serializable(item) for item in value]
    return value


def body():
    data = request.get_json()
    if not isinstance(data, dict):
        raise ValueError("Request body must be a JSON object")
    return data


@web.errorhandler(ValueError)
def invalid(error):
    return jsonify(error=str(error)), 400


@web.errorhandler(BadRequest)
@web.errorhandler(UnsupportedMediaType)
@web.errorhandler(RequestEntityTooLarge)
def invalid_json(error):
    return jsonify(error="Supply a valid JSON object of at most 16 KB with Content-Type: application/json"), error.code


@web.errorhandler(database.SessionError)
def session_error(error):
    return jsonify(error=str(error)), error.status


@web.errorhandler(psycopg.Error)
def database_error(error):
    return jsonify(error="PostgreSQL storage is unavailable. Check the connection and run python -m flask --app app init-db. Retry with the same event ID if a hit's outcome is uncertain."), 503


@web.get("/")
def dashboard():
    return render_template("dashboard.html", grid=GRID, simulator_url=current_app.config["SIMULATOR_URL"],
                           database=database.check_connection(current_app.config))


@web.get("/api/status")
def status():
    udp = reception.receiver_status(current_app)
    return jsonify(application="running", database=database.check_connection(current_app.config),
                   reception=udp["state"], udp=udp, storage="postgresql", regions=current_app.config["VEST_REGIONS"])


@web.get("/api/udp")
def udp_status():
    # these counters still work when the database is down
    return jsonify(reception.receiver_status(current_app))


@web.get("/api/sessions")
def sessions():
    return jsonify(serializable(database.list_sessions(current_app.config)))


@web.get("/api/events/<uuid:event_id>")
def event_receipt(event_id):
    with database.connect(current_app.config) as connection:
        hit = connection.execute("SELECT * FROM hits WHERE event_id=%s", (event_id,)).fetchone()
    if hit is None:
        return jsonify(found=False), 404
    return jsonify(found=True, hit=serializable(hit))


@web.post("/api/sessions")
def start():
    name = processing.validate_name(body().get("name"))
    session = database.start_session(current_app.config, name)
    return jsonify(serializable(session)), 201


@web.post("/api/sessions/<int:session_id>/end")
def end(session_id):
    return jsonify(serializable(database.end_session(current_app.config, session_id)))


@web.get("/api/sessions/<int:session_id>/hits")
def hits(session_id):
    detail = database.session_detail(current_app.config, session_id)
    return jsonify(serializable(detail))


@web.post("/api/sessions/<int:session_id>/hits")
def add_hit(session_id):
    saved, inserted = processing.process_hit(body(), current_app.config, session_id)
    if inserted:
        status_code = 201
    else:
        status_code = 200
    return jsonify(hit=serializable(saved), inserted=inserted), status_code
