import hmac
import os
import secrets
from datetime import datetime
from threading import Lock

from flask import Flask, jsonify, request, send_from_directory, session

import db
from core.email_queue import EmailQueue
from core.email_worker import start_email_worker
from core.log_search import range_query
from core.state_machine import TRANSITIONS
from core.tree import PipeNode, build_tree
from mailer import get_email_mode
from service import StatusService


ETA_STATES = {"SCHEDULED_SHUTDOWN", "CLOSED", "UNDER_REPAIR", "AWAITING_LEAK_TEST"}
REQUIRED_ETA_STATES = {"SCHEDULED_SHUTDOWN", "UNDER_REPAIR", "AWAITING_LEAK_TEST"}
REQUIRED_REASON_STATES = {"SCHEDULED_SHUTDOWN", "CLOSED"}


def _normalize_datetime_local(value, field_name):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a date and time.")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M")
    except ValueError as error:
        raise ValueError(f"{field_name} must use the date and time picker format.") from error
    normalized = parsed.strftime("%Y-%m-%dT%H:%M")
    if normalized != value:
        raise ValueError(f"{field_name} must use the date and time picker format.")
    return normalized


def _normalize_history_bound(value, end):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("History dates must be text.")
    if len(value) == 10:
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError as error:
            raise ValueError("Use YYYY-MM-DD for history dates.") from error
        return f"{value}T23:59:59" if end else f"{value}T00:00:00"
    for date_format in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            parsed = datetime.strptime(value, date_format)
            return parsed.strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            continue
    raise ValueError("Use YYYY-MM-DD or YYYY-MM-DDTHH:MM for history bounds.")


def _serialize_pipe(pipe: PipeNode) -> dict:
    cause = pipe.cause
    return {
        "id": pipe.id,
        "name": pipe.name,
        "level": pipe.level,
        "parent_id": pipe.parent_id,
        "state": pipe.state,
        "allowed_next_states": sorted(TRANSITIONS.get(pipe.state, set())),
        "partial_level": pipe.partial_level,
        "turns": pipe.turns,
        "reason": pipe.reason,
        "eta": pipe.eta,
        "scheduled_start": pipe.scheduled_start,
        "since": pipe.since,
        "effective": pipe.effective,
        "cause_pipe_id": cause.id if cause else None,
        "cause_name": cause.name if cause else None,
        "coordinates": pipe.coordinates,
        "valve_coordinates": pipe.valve_coordinates,
    }


def _subscription_area_name(pipe: PipeNode) -> str:
    names = []
    current = pipe
    while current is not None and current.level > 0:
        names.append(current.name)
        current = current.parent
    return ", ".join(reversed(names))


def create_app(database_path=None, seed_path=None, config=None) -> Flask:
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
        ADMIN_USERNAME=os.environ.get("ADMIN_USERNAME"),
        ADMIN_PASSWORD=os.environ.get("ADMIN_PASSWORD"),
        DATABASE_PATH=database_path or os.environ.get("DATABASE_PATH") or db.DB_PATH,
        DEV_MODE=(os.environ.get("DEV_MODE") or "off").strip().lower() == "on",
    )
    if config:
        app.config.update(config)
    dev_mode_value = app.config.get("DEV_MODE", "off")
    app.config["DEV_MODE"] = (
        dev_mode_value is True
        or str(dev_mode_value).strip().lower() == "on"
    )

    database_path = app.config["DATABASE_PATH"]
    db.initialize(database_path, seed_path or db.SEED_PATH)
    pipes = build_tree(db.load_pipes(database_path))
    log_entries = db.load_log(database_path)
    log_entries_by_pipe = {}
    for entry in log_entries:
        log_entries_by_pipe.setdefault(entry["pipe_id"], []).append(entry)
    subscribers_by_zone = db.load_subscribers(database_path)
    unsubscribe_tokens_by_zone = db.load_subscriber_tokens(database_path)
    email_queue = EmailQueue()
    service = StatusService(
        pipes,
        subscribers_by_zone,
        email_queue,
        log_entries,
        unsubscribe_tokens_by_zone,
    )
    shared_lock = Lock()
    app.extensions["water_alert"] = {
        "pipes": pipes,
        "log_entries": log_entries,
        "log_entries_by_pipe": log_entries_by_pipe,
        "subscribers_by_zone": subscribers_by_zone,
        "unsubscribe_tokens_by_zone": unsubscribe_tokens_by_zone,
        "email_queue": email_queue,
        "service": service,
        "lock": shared_lock,
    }

    def is_admin() -> bool:
        return session.get("is_admin") is True

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/api/pipes")
    def get_pipes():
        with shared_lock:
            return jsonify([_serialize_pipe(pipe) for pipe in pipes.values()])

    @app.post("/api/subscribe")
    def subscribe():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Expected a JSON object"}), 400
        email = data.get("email")
        purok_id = data.get("purok_id")
        if not isinstance(email, str) or not isinstance(purok_id, str):
            return jsonify({"error": "Email and purok are required"}), 400

        with shared_lock:
            pipe = pipes.get(purok_id)
            if pipe is None:
                return jsonify({"error": "Unknown purok"}), 404
            if pipe.level != 2:
                return jsonify({"error": "Only purok pipes can be subscribed to"}), 400
            try:
                unsubscribe_token = db.add_subscriber(
                    email, purok_id, database_path
                )
            except db.DuplicateSubscriberError as error:
                return jsonify({"error": str(error)}), 409
            except ValueError as error:
                return jsonify({"error": str(error)}), 400
            normalized_email = email.strip().lower()
            service.register_subscriber(
                purok_id, normalized_email, unsubscribe_token
            )
            return jsonify({
                "message": f"Subscribed to {_subscription_area_name(pipe)}",
                "purok_id": purok_id,
                "email": normalized_email,
                "unsubscribe_token": unsubscribe_token,
            }), 201

    def remove_subscription(token):
        with shared_lock:
            removed = db.remove_subscriber(token, database_path)
            if removed is None:
                return None
            purok_id, email = removed
            service.unregister_subscriber(purok_id, email)
            pipe = pipes.get(purok_id)
            return (
                _subscription_area_name(pipe)
                if pipe is not None else "this area"
            )

    @app.post("/api/unsubscribe")
    def unsubscribe_from_browser():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Expected a JSON object"}), 400
        token = data.get("unsubscribe_token")
        if not isinstance(token, str) or not token:
            return jsonify({"error": "An unsubscribe token is required"}), 400
        area_name = remove_subscription(token)
        if area_name is None:
            return jsonify({"message": "You are already unsubscribed."}), 200
        return jsonify({"message": f"You have been unsubscribed from {area_name}."})

    @app.get("/unsubscribe/<token>")
    def unsubscribe(token):
        area_name = remove_subscription(token)
        if area_name is None:
            return "You are already unsubscribed.", 200, {
                "Content-Type": "text/plain; charset=utf-8"
            }
        return f"You have been unsubscribed from {area_name}.", 200, {
            "Content-Type": "text/plain; charset=utf-8"
        }

    @app.get("/api/pipes/<pipe_id>/history")
    def get_pipe_history(pipe_id):
        with shared_lock:
            if pipe_id not in pipes:
                return jsonify({"error": "Pipe not found"}), 404
            try:
                start_ts = _normalize_history_bound(request.args.get("from"), False)
                end_ts = _normalize_history_bound(request.args.get("to"), True)
            except ValueError as error:
                return jsonify({"error": str(error)}), 400
            entries = range_query(
                log_entries_by_pipe.get(pipe_id, []),
                start_ts,
                end_ts,
            )
            newest_first = sorted(
                entries,
                key=lambda entry: (entry["timestamp"], entry["id"]),
                reverse=True,
            )
            return jsonify(newest_first)

    @app.get("/api/session")
    def get_session():
        return jsonify({
            "is_admin": is_admin(),
            "dev_mode": app.config["DEV_MODE"],
        })

    @app.post("/api/admin/clear-history")
    def clear_history():
        if not is_admin():
            return jsonify({"error": "Admin login required"}), 401
        if not app.config["DEV_MODE"]:
            return jsonify({"error": "History clearing is disabled"}), 403
        with shared_lock:
            db.clear_log(database_path)
            service.clear_log()
            log_entries_by_pipe.clear()
            return jsonify({"cleared": True})

    @app.post("/api/login")
    def login():
        username = app.config.get("ADMIN_USERNAME")
        password = app.config.get("ADMIN_PASSWORD")
        if not username or not password:
            return jsonify({"error": "Admin credentials are not configured"}), 503
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Expected a JSON object"}), 400
        submitted_username = data.get("username")
        submitted_password = data.get("password")
        if not isinstance(submitted_username, str) or not isinstance(submitted_password, str):
            return jsonify({"error": "Username and password are required"}), 400
        if not (
            hmac.compare_digest(submitted_username, username)
            and hmac.compare_digest(submitted_password, password)
        ):
            return jsonify({"error": "Invalid username or password"}), 401
        session.clear()
        session["is_admin"] = True
        session["admin_id"] = username
        return jsonify({"is_admin": True})

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify({"is_admin": False})

    @app.post("/api/pipes/<pipe_id>/status")
    def change_pipe_status(pipe_id):
        if not is_admin():
            return jsonify({"error": "Admin login required"}), 401
        with shared_lock:
            pipe = pipes.get(pipe_id)
            if pipe is None:
                return jsonify({"error": "Pipe not found"}), 404
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                return jsonify({"error": "Expected a JSON object"}), 400
            state = data.get("state")
            if not isinstance(state, str) or state not in TRANSITIONS:
                return jsonify({"error": "Choose a valid pipe status"}), 400
            if state not in TRANSITIONS.get(pipe.state, set()):
                return jsonify({
                    "error": "That status is not a valid next step for this pipe"
                }), 400
            reason = data.get("reason", "")
            if not isinstance(reason, str):
                return jsonify({"error": "Reason must be text"}), 400
            reason = reason.strip()
            if state in REQUIRED_REASON_STATES and not reason:
                return jsonify({"error": "A reason is required for this status"}), 400

            eta = data.get("eta")
            scheduled_start = data.get("scheduled_start")
            if eta not in (None, "") and state not in ETA_STATES:
                return jsonify({"error": "An end or test time does not apply to this status"}), 400
            if scheduled_start not in (None, "") and state != "SCHEDULED_SHUTDOWN":
                return jsonify({"error": "A planned start only applies to a scheduled shutdown"}), 400
            try:
                eta = _normalize_datetime_local(eta, "End or test time")
                scheduled_start = _normalize_datetime_local(scheduled_start, "Planned start")
            except ValueError as error:
                return jsonify({"error": str(error)}), 400
            if state in REQUIRED_ETA_STATES and eta is None:
                return jsonify({"error": "An end or test time is required for this status"}), 400
            if state == "SCHEDULED_SHUTDOWN" and scheduled_start is None:
                return jsonify({"error": "A planned start is required for a scheduled shutdown"}), 400
            if (
                state == "SCHEDULED_SHUTDOWN"
                and eta is not None
                and scheduled_start is not None
                and datetime.strptime(eta, "%Y-%m-%dT%H:%M")
                < datetime.strptime(scheduled_start, "%Y-%m-%dT%H:%M")
            ):
                return jsonify({
                    "error": "The expected end must be on or after the planned start"
                }), 400

            level_or_turns = data.get("level_or_turns")
            if state == "PARTIALLY_OPEN" and level_or_turns is None:
                return jsonify({"error": "Valve turns are required for partial opening"}), 400
            if state != "PARTIALLY_OPEN" and level_or_turns is not None:
                return jsonify({"error": "Valve turns only apply to partial opening"}), 400
            log_count = len(log_entries)
            try:
                changes = service.change_pipe_status(
                    pipe_id,
                    state,
                    reason,
                    eta=eta,
                    scheduled_start=scheduled_start,
                    level_or_turns=level_or_turns,
                    admin_id=session.get("admin_id"),
                    defer_emails=True,
                )
            except ValueError as error:
                return jsonify({"error": str(error)}), 400
            if len(log_entries) != log_count:
                entry = log_entries[-1]
                db.save_change(pipe, entry, database_path)
                log_entries_by_pipe.setdefault(pipe_id, []).append(entry)
                service.queue_change_emails(
                    pipe_id,
                    entry["from_state"],
                    entry["to_state"],
                    changes,
                )
            return jsonify({
                "changes": changes,
                "pipes": [_serialize_pipe(item) for item in pipes.values()],
            })

    return app


if __name__ == "__main__":
    print(f"Email mode: {get_email_mode().upper()}")
    application = create_app()
    worker_thread, worker_stop = start_email_worker(
        application.extensions["water_alert"]["email_queue"],
        application.extensions["water_alert"]["lock"],
    )
    try:
        application.run(host="127.0.0.1", use_reloader=False)
    finally:
        worker_stop.set()
        worker_thread.join(timeout=1)
