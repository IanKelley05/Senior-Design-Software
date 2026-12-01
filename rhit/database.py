"""SQL operations and transactions. PostgreSQL owns all session state."""

from pathlib import Path

import click
from flask import current_app
from flask.cli import with_appcontext
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class SessionError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


class InactiveSession(SessionError):
    """No active recording session is available for this hit."""


# 1 connect to postgres with our local settings
def connect(config):
    if not config["PGDATABASE"] or not config["PGUSER"]:
        raise psycopg.OperationalError("Database is not configured")
    return psycopg.connect(
        host=config["PGHOST"], port=config["PGPORT"],
        dbname=config["PGDATABASE"], user=config["PGUSER"],
        password=config["PGPASSWORD"], connect_timeout=config["PGCONNECT_TIMEOUT"],
        options="-c statement_timeout=5000 -c timezone=UTC", row_factory=dict_row,
    )


def check_connection(config):
    if not config["PGDATABASE"] or not config["PGUSER"]:
        return {"available": False, "message": "PostgreSQL is not configured. Set PGDATABASE, PGUSER and PGPASSWORD in .env, then restart. No hits can be saved yet."}
    try:
        with connect(config) as connection:
            connection.execute("SELECT id FROM training_sessions LIMIT 0")
            connection.execute("SELECT event_id, contact FROM hits LIMIT 0")
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn):
        return {"available": False, "message": "PostgreSQL needs schema setup/update. Run: python -m flask --app app init-db"}
    except psycopg.Error:
        return {"available": False, "message": "PostgreSQL is unavailable. Start the database and check PG settings in .env. No hits can be saved until it reconnects."}
    return {"available": True, "message": "PostgreSQL is ready. Sessions and accepted simulator hits are saved in the database."}


# 2 apply missing setup scripts without wiping old sessions
@click.command("init-db")
@with_appcontext
def init_db_command():
    """Apply pending numbered SQL migrations without deleting existing records."""
    migrations = Path(__file__).resolve().parent.parent / "support" / "postgres"
    try:
        with connect(current_app.config) as connection:
            # only let one setup command change the tables at a time
            connection.execute("SELECT pg_advisory_xact_lock(49595001)")
            connection.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
            applied = {row["name"] for row in connection.execute("SELECT name FROM schema_migrations").fetchall()}
            for path in sorted(migrations.glob("*.sql")):
                if path.name not in applied:
                    connection.execute(path.read_text(encoding="utf-8"))
                    connection.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
    except psycopg.Error:
        raise click.ClickException("Schema setup failed. Check PostgreSQL, PG settings, and table-creation permissions.") from None
    click.echo("RHIT schema is ready. Existing sessions and hits were preserved.")


# 3 start and end recording sessions
def start_session(config, name):
    try:
        with connect(config) as connection:
            return connection.execute("INSERT INTO training_sessions (name) VALUES (%s) RETURNING *", (name,)).fetchone()
    except psycopg.errors.UniqueViolation:
        raise SessionError("End the active session before starting another.") from None


def locked_session(connection, session_id):
    session = connection.execute("SELECT * FROM training_sessions WHERE id=%s FOR UPDATE", (session_id,)).fetchone()
    if session is None:
        raise SessionError("Session not found", 404)
    return session


def end_session(config, session_id):
    with connect(config) as connection:
        session = locked_session(connection, session_id)
        if session["ended_at"] is None:
            session = connection.execute("UPDATE training_sessions SET ended_at=clock_timestamp() WHERE id=%s RETURNING *", (session_id,)).fetchone()
        return session  # keep the first end time if the button gets clicked again


# 4 save one hit or recognize an identical retry
def save_hit(config, session_id, hit):
    with connect(config) as connection:
        if session_id is None:
            # lock this session so ending it cannot race with saving a hit
            session = connection.execute(
                "SELECT * FROM training_sessions WHERE ended_at IS NULL FOR UPDATE"
            ).fetchone()
            if session is None:
                raise InactiveSession("No active session; no hit was accepted.")
            session_id = session["id"]
        else:
            session = locked_session(connection, session_id)
        if session["ended_at"] is not None:
            raise InactiveSession("This session has ended; no hits were accepted.")
        if hit["timestamp"] < session["started_at"]:
            raise SessionError("Hit timestamp is before the session start", 400)
        contact = None
        if hit["contact"] is not None:
            contact = Jsonb(hit["contact"])

        # the database blocks a repeated event id from making a second row
        saved = connection.execute(
            "INSERT INTO hits (event_id, session_id, timestamp, region, force_n, contact) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (event_id) DO NOTHING RETURNING *",
            (hit["event_id"], session_id, hit["timestamp"], hit["region"], hit["force_n"], contact),
        ).fetchone()
        if saved is not None:
            # the connection block commits before this returns to the receiver
            return saved, True
        saved = connection.execute("SELECT * FROM hits WHERE event_id=%s", (hit["event_id"],)).fetchone()
        same_hit = saved["session_id"] == session_id
        for key, value in hit.items():
            if saved[key] != value:
                same_hit = False
        if not same_hit:
            raise SessionError("event_id already exists with a different session or payload")
        return saved, False


# 5 calculate totals from saved hits instead of a separate counter
SUMMARY_SQL = """
SELECT s.*, count(h.event_id)::integer AS hit_count,
       avg(h.force_n::numeric)::double precision AS average_force_n, max(h.force_n) AS max_force_n
FROM training_sessions s LEFT JOIN hits h ON h.session_id=s.id
"""


def list_sessions(config):
    with connect(config) as connection:
        return connection.execute(SUMMARY_SQL + " GROUP BY s.id ORDER BY s.started_at DESC, s.id DESC").fetchall()


def session_detail(config, session_id):
    with connect(config) as connection:
        # read totals and hits from the same snapshot so the numbers agree
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        session = connection.execute(SUMMARY_SQL + " WHERE s.id=%s GROUP BY s.id", (session_id,)).fetchone()
        if session is None:
            raise SessionError("Session not found", 404)
        hits = connection.execute("SELECT * FROM hits WHERE session_id=%s ORDER BY timestamp, event_id", (session_id,)).fetchall()
        return {"session": session, "hits": hits}
