import io
import zipfile
from unittest.mock import Mock

import pytest

from gmail_analyzer import app as app_module
from gmail_analyzer.app import STATE, STATE_LOCK, app
from gmail_analyzer.scanner import ScanProgress


@pytest.fixture(autouse=True)
def reset_state():
    with STATE_LOCK:
        STATE["job_id"] = None
        STATE["messages"] = []
        STATE["progress"] = ScanProgress()
        STATE["service"] = None
        STATE["error"] = None
        STATE["cancel_event"] = app_module.threading.Event()
    yield


@pytest.fixture
def client():
    app.config.update(TESTING=True)
    return app.test_client()


def test_api_messages_returns_correct_json_structure(client):
    with STATE_LOCK:
        STATE["messages"] = [
            {
                "id": "msg-1",
                "date": "2026-06-26",
                "from": "sender@example.com",
                "subject": "hello",
                "size_bytes": 1048576,
                "size_mb": 1.0,
                "has_attachment": True,
                "attachments": [],
            }
        ]

    response = client.get("/api/messages")

    assert response.status_code == 200
    data = response.get_json()
    assert data["messages"][0]["id"] == "msg-1"
    assert data["summary"]["total_messages"] == 1
    assert data["summary"]["total_size_mb"] == 1.0


def test_api_delete_moves_correct_message_ids_to_trash(client, monkeypatch):
    service = Mock()
    monkeypatch.setattr(app_module, "get_gmail_service", lambda: service)

    response = client.post("/api/delete", json={"message_ids": ["one", "two"]})

    assert response.status_code == 200
    assert service.users.return_value.messages.return_value.trash.call_args_list[0].kwargs["id"] == "one"
    assert service.users.return_value.messages.return_value.trash.call_args_list[1].kwargs["id"] == "two"
    assert "Empty Gmail Trash" in response.get_json()["warning"]


def test_api_delete_rejects_empty_message_ids_list_with_400(client):
    response = client.post("/api/delete", json={"message_ids": []})

    assert response.status_code == 400


def test_bulk_download_returns_valid_zip_file_containing_correct_attachments(client, monkeypatch):
    with STATE_LOCK:
        STATE["messages"] = [
            {
                "id": "msg-1",
                "attachments": [
                    {"filename": "report.pdf", "attachment_id": "att-1", "size_mb": 1, "size_bytes": 1}
                ],
            }
        ]
    service = Mock()
    monkeypatch.setattr(app_module, "get_gmail_service", lambda: service)
    monkeypatch.setattr(app_module.GmailScanner, "get_attachment", lambda self, message_id, attachment_id: b"pdf")

    response = client.get("/api/bulk-download?message_ids=msg-1")

    assert response.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(response.data))
    assert archive.read("msg-1/report.pdf") == b"pdf"


def test_bulk_download_includes_all_attachments_for_message(client, monkeypatch):
    with STATE_LOCK:
        STATE["messages"] = [
            {
                "id": "msg-1",
                "attachments": [
                    {"filename": "one.pdf", "attachment_id": "att-1", "size_mb": 1, "size_bytes": 1},
                    {"filename": "two.csv", "attachment_id": "att-2", "size_mb": 1, "size_bytes": 1},
                ],
            }
        ]

    service = Mock()
    monkeypatch.setattr(app_module, "get_gmail_service", lambda: service)

    def fake_get_attachment(self, message_id, attachment_id):
        return f"{message_id}:{attachment_id}".encode("utf-8")

    monkeypatch.setattr(app_module.GmailScanner, "get_attachment", fake_get_attachment)

    response = client.get("/api/bulk-download?message_ids=msg-1")

    assert response.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(response.data))
    assert sorted(archive.namelist()) == ["msg-1/one.pdf", "msg-1/two.csv"]
    assert archive.read("msg-1/one.pdf") == b"msg-1:att-1"
    assert archive.read("msg-1/two.csv") == b"msg-1:att-2"


def test_bulk_download_includes_error_manifest_when_attachment_fails(client, monkeypatch):
    with STATE_LOCK:
        STATE["messages"] = [
            {
                "id": "msg-1",
                "attachments": [
                    {"filename": "one.pdf", "attachment_id": "att-1", "size_mb": 1, "size_bytes": 1},
                    {"filename": "two.csv", "attachment_id": "att-2", "size_mb": 1, "size_bytes": 1},
                ],
            }
        ]

    service = Mock()
    monkeypatch.setattr(app_module, "get_gmail_service", lambda: service)

    def fake_get_attachment(self, message_id, attachment_id):
        if attachment_id == "att-2":
            raise OSError("download failed")
        return b"ok"

    monkeypatch.setattr(app_module.GmailScanner, "get_attachment", fake_get_attachment)

    response = client.get("/api/bulk-download?message_ids=msg-1")

    assert response.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(response.data))
    assert sorted(archive.namelist()) == ["download-errors.txt", "msg-1/one.pdf"]
    assert archive.read("msg-1/one.pdf") == b"ok"
    assert "msg-1/two.csv" in archive.read("download-errors.txt").decode("utf-8")


def test_api_status_returns_correct_progress_during_and_after_scan(client):
    with STATE_LOCK:
        STATE["job_id"] = "job-1"
        STATE["progress"] = ScanProgress(status="scanning", processed=3, total=10)

    scanning = client.get("/api/status").get_json()
    assert scanning["status"] == "scanning"
    assert scanning["processed"] == 3

    with STATE_LOCK:
        STATE["progress"] = ScanProgress(status="complete", processed=10, total=10)

    complete = client.get("/api/status").get_json()
    assert complete["status"] == "complete"
    assert complete["processed"] == 10


def test_api_scan_passes_filters_to_background_worker(client, monkeypatch, tmp_path):
    token_path = tmp_path / "token.json"
    token_path.write_text("{}", encoding="utf-8")
    captured = {}

    class ImmediateThread:
        def __init__(self, target, args, daemon):
            captured["target"] = target
            captured["args"] = args
            captured["daemon"] = daemon

        def start(self):
            pass

    monkeypatch.setattr(app_module.Path, "exists", lambda self: True if str(self) == "token.json" else token_path.exists())
    monkeypatch.setattr(app_module.threading, "Thread", ImmediateThread)

    response = client.get(
        "/api/scan?min_size=25&date_from=2026-06-21&date_to=2026-06-25&sender=alerts@example.com"
    )

    assert response.status_code == 200
    assert captured["daemon"] is True
    assert captured["args"][1:5] == (25.0, "2026-06-21", "2026-06-25", "alerts@example.com")


def test_api_scan_stop_sets_cancel_event(client):
    cancel_event = app_module.threading.Event()
    with STATE_LOCK:
        STATE["progress"] = ScanProgress(status="scanning", processed=10, total=100)
        STATE["cancel_event"] = cancel_event

    response = client.post("/api/scan/stop")

    assert response.status_code == 200
    assert response.get_json() == {"stopped": True, "status": "stopping"}
    assert cancel_event.is_set()


def test_api_scan_stop_when_not_scanning_returns_current_status(client):
    with STATE_LOCK:
        STATE["progress"] = ScanProgress(status="idle")

    response = client.post("/api/scan/stop")

    assert response.status_code == 200
    assert response.get_json() == {"stopped": False, "status": "idle"}


def test_index_shows_graceful_credentials_missing_message(client, monkeypatch):
    monkeypatch.setattr(app_module.Path, "exists", lambda self: False)

    response = client.get("/")

    assert response.status_code == 200
    assert b"credentials.json is missing" in response.data


def test_oauth_callback_restores_saved_code_verifier(client, monkeypatch, tmp_path):
    captured = {}
    credentials = Mock()
    credentials.to_json.return_value = '{"token": "value"}'
    flow = Mock()
    flow.credentials = credentials

    def fake_build_web_flow(**kwargs):
        captured.update(kwargs)
        return flow

    monkeypatch.setattr(app_module, "build_web_flow", fake_build_web_flow)
    monkeypatch.chdir(tmp_path)

    with client.session_transaction() as user_session:
        user_session["oauth_state"] = "state-1"
        user_session["oauth_code_verifier"] = "verifier-1"

    response = client.get("/oauth2callback?state=state-1&code=code-1")

    assert response.status_code == 302
    assert captured["state"] == "state-1"
    assert captured["code_verifier"] == "verifier-1"
    flow.fetch_token.assert_called_once()
