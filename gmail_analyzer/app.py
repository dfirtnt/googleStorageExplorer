from __future__ import annotations

import io
import os
import secrets
import threading
import uuid
import zipfile
from pathlib import Path

from flask import Flask, jsonify, redirect, render_template, request, send_file, session, url_for
from googleapiclient.discovery import build

from .auth import AuthorizationRequiredError, CredentialsMissingError, build_web_flow, load_saved_credentials
from .reporter import messages_response
from .scanner import GmailScanner, ScanProgress


os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", secrets.token_hex(32))

STATE = {
    "job_id": None,
    "messages": [],
    "progress": ScanProgress(),
    "service": None,
    "error": None,
    "cancel_event": threading.Event(),
}
STATE_LOCK = threading.Lock()


def get_gmail_service():
    with STATE_LOCK:
        if STATE["service"] is not None:
            return STATE["service"]

    credentials = load_saved_credentials()
    service = build("gmail", "v1", credentials=credentials)
    with STATE_LOCK:
        STATE["service"] = service
    return service


def scan_worker(
    job_id: str,
    min_size_mb: float | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    sender: str | None = None,
    cancel_event: threading.Event | None = None,
) -> None:
    cancel_event = cancel_event or threading.Event()
    try:
        service = get_gmail_service()
        progress = ScanProgress(status="scanning")
        with STATE_LOCK:
            STATE["job_id"] = job_id
            STATE["progress"] = progress
            STATE["error"] = None
        messages = GmailScanner(service, progress).scan(
            min_size_mb=min_size_mb,
            date_from=date_from,
            date_to=date_to,
            sender=sender,
            should_stop=cancel_event.is_set,
        )
        with STATE_LOCK:
            STATE["messages"] = messages
            STATE["progress"] = progress
    except CredentialsMissingError as exc:
        with STATE_LOCK:
            STATE["progress"].status = "error"
            STATE["progress"].error = str(exc)
            STATE["error"] = str(exc)
    except Exception as exc:
        with STATE_LOCK:
            STATE["progress"].status = "error"
            STATE["progress"].error = "Gmail scan failed. Check the terminal for details."
            STATE["error"] = str(exc)
        raise


@app.route("/")
def index():
    credentials_missing = not Path("credentials.json").exists()
    token_missing = not Path("token.json").exists()
    return render_template("index.html", credentials_missing=credentials_missing, token_missing=token_missing)


@app.route("/authorize")
def authorize():
    flow = build_web_flow(redirect_uri=url_for("oauth2callback", _external=True))
    authorization_url, state = flow.authorization_url(access_type="offline", prompt="consent")
    session["oauth_state"] = state
    session["oauth_code_verifier"] = flow.code_verifier
    return redirect(authorization_url)


@app.route("/oauth2callback")
def oauth2callback():
    flow = build_web_flow(
        redirect_uri=url_for("oauth2callback", _external=True),
        state=session.get("oauth_state"),
        code_verifier=session.get("oauth_code_verifier"),
    )
    flow.fetch_token(authorization_response=request.url)
    credentials = flow.credentials
    Path("token.json").write_text(credentials.to_json(), encoding="utf-8")
    session.pop("oauth_state", None)
    session.pop("oauth_code_verifier", None)
    with STATE_LOCK:
        STATE["service"] = None
    return redirect(url_for("index"))


@app.get("/api/scan")
def api_scan():
    if not Path("token.json").exists():
        return jsonify({"error": "authorization_required", "auth_url": url_for("authorize")}), 401
    min_size = request.args.get("min_size", type=float)
    date_from = request.args.get("date_from")
    date_to = request.args.get("date_to")
    sender = request.args.get("sender")
    job_id = str(uuid.uuid4())
    cancel_event = threading.Event()
    with STATE_LOCK:
        STATE["cancel_event"] = cancel_event
    thread = threading.Thread(target=scan_worker, args=(job_id, min_size, date_from, date_to, sender, cancel_event), daemon=True)
    thread.start()
    return jsonify({"job_id": job_id})


@app.post("/api/scan/stop")
def api_scan_stop():
    with STATE_LOCK:
        progress = STATE["progress"]
        cancel_event = STATE["cancel_event"]
        if progress.status not in {"scanning", "stopping"}:
            return jsonify({"stopped": False, "status": progress.status})
        cancel_event.set()
        progress.status = "stopping"
        return jsonify({"stopped": True, "status": progress.status})


@app.get("/api/status")
def api_status():
    with STATE_LOCK:
        progress = STATE["progress"].as_dict()
        progress["job_id"] = STATE["job_id"]
    return jsonify(progress)


@app.get("/api/messages")
def api_messages():
    with STATE_LOCK:
        messages = list(STATE["messages"])
    response = messages_response(
        messages,
        page=request.args.get("page", 1, type=int),
        per_page=request.args.get("per_page", 50, type=int),
        min_size_mb=request.args.get("min_size", type=float),
        sender=request.args.get("sender"),
        date_from=request.args.get("date_from"),
        date_to=request.args.get("date_to"),
    )
    return jsonify(response)


def find_attachment(message_id: str, attachment_id: str):
    with STATE_LOCK:
        for message in STATE["messages"]:
            if message["id"] == message_id:
                for attachment in message.get("attachments", []):
                    if attachment["attachment_id"] == attachment_id:
                        return attachment
    return None


@app.get("/api/attachment")
def api_attachment():
    message_id = request.args.get("message_id", "")
    attachment_id = request.args.get("attachment_id", "")
    attachment = find_attachment(message_id, attachment_id)
    if not attachment:
        return jsonify({"error": "Attachment not found"}), 404
    try:
        data = GmailScanner(get_gmail_service()).get_attachment(message_id, attachment_id)
    except AuthorizationRequiredError:
        return jsonify({"error": "authorization_required", "auth_url": url_for("authorize")}), 401
    return send_file(io.BytesIO(data), as_attachment=True, download_name=attachment["filename"])


@app.get("/api/bulk-download")
def api_bulk_download():
    selected_ids = [value for value in request.args.get("message_ids", "").split(",") if value]
    if not selected_ids:
        return jsonify({"error": "message_ids is required"}), 400

    with STATE_LOCK:
        selected = [message for message in STATE["messages"] if message["id"] in set(selected_ids)]

    try:
        scanner = GmailScanner(get_gmail_service())
    except AuthorizationRequiredError:
        return jsonify({"error": "authorization_required", "auth_url": url_for("authorize")}), 401
    archive = io.BytesIO()
    failures = []
    with zipfile.ZipFile(archive, mode="w", compression=zipfile.ZIP_DEFLATED) as zip_file:
        for message in selected:
            for attachment in message.get("attachments", []):
                safe_name = attachment["filename"].replace("/", "_").replace("\\", "_")
                archive_name = f"{message['id']}/{safe_name}"
                try:
                    data = scanner.get_attachment(message["id"], attachment["attachment_id"])
                except Exception as exc:
                    failures.append(f"{archive_name}: {type(exc).__name__}: {exc}")
                    continue
                zip_file.writestr(archive_name, data)
        if failures:
            zip_file.writestr(
                "download-errors.txt",
                "Some attachments could not be downloaded after retries.\n\n" + "\n".join(failures),
            )
    archive.seek(0)
    return send_file(archive, as_attachment=True, download_name="gmail-attachments.zip", mimetype="application/zip")


@app.post("/api/delete")
def api_delete():
    body = request.get_json(silent=True) or {}
    message_ids = body.get("message_ids") or []
    if not isinstance(message_ids, list) or not message_ids:
        return jsonify({"error": "message_ids must be a non-empty list"}), 400
    try:
        GmailScanner(get_gmail_service()).trash_messages(message_ids)
    except AuthorizationRequiredError:
        return jsonify({"error": "authorization_required", "auth_url": url_for("authorize")}), 401
    with STATE_LOCK:
        STATE["messages"] = [message for message in STATE["messages"] if message["id"] not in set(message_ids)]
    return jsonify(
        {
            "deleted_count": len(message_ids),
            "warning": "Messages moved to Trash. Empty Gmail Trash to free storage.",
        }
    )
