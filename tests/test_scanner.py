import base64
import ssl
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from googleapiclient.errors import HttpError

from gmail_analyzer.scanner import GmailScanner, build_search_query, bytes_to_mb, extract_attachments, retry_api_call


class FakeExecute:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


def test_gmail_search_query_correctly_formed():
    assert build_search_query() == "has:attachment"
    assert build_search_query(25) == "has:attachment larger:25M"
    assert (
        build_search_query(
            min_size_mb=25,
            date_from="2026-06-21",
            date_to="2026-06-25",
            sender="alerts@example.com",
        )
        == "has:attachment larger:25M after:2026/6/21 before:2026/6/26 from:alerts@example.com"
    )


def test_message_size_correctly_parsed_bytes_to_mb():
    assert bytes_to_mb(1048576) == 1.0
    assert bytes_to_mb(1572864) == 1.5


def test_attachment_metadata_correctly_extracted():
    payload = {
        "parts": [
            {
                "filename": "report.pdf",
                "mimeType": "application/pdf",
                "headers": [{"name": "Content-Disposition", "value": "attachment; filename=report.pdf"}],
                "body": {"size": 2097152, "attachmentId": "att-1"},
            },
            {"filename": "", "body": {"size": 1}},
        ]
    }

    assert extract_attachments(payload) == [
        {
            "filename": "report.pdf",
            "size_bytes": 2097152,
            "size_mb": 2.0,
            "attachment_id": "att-1",
            "mime_type": "application/pdf",
            "disposition": "attachment",
            "inline": False,
        }
    ]


def test_inline_image_without_filename_is_extracted_with_generated_name():
    payload = {
        "parts": [
            {
                "filename": "",
                "mimeType": "image/png",
                "headers": [{"name": "Content-Disposition", "value": "inline"}],
                "body": {"size": 512, "attachmentId": "img-1"},
            },
            {
                "filename": "",
                "mimeType": "text/html",
                "body": {"size": 1024, "attachmentId": "body-1"},
            },
        ]
    }

    assert extract_attachments(payload) == [
        {
            "filename": "inline-image-1.png",
            "size_bytes": 512,
            "size_mb": 0.0,
            "attachment_id": "img-1",
            "mime_type": "image/png",
            "disposition": "inline",
            "inline": True,
        }
    ]


def test_min_size_filter_excludes_small_messages():
    service = Mock()
    service.users.return_value.messages.return_value.list.return_value = FakeExecute(
        {"messages": [{"id": "small"}, {"id": "large"}]}
    )
    service.users.return_value.messages.return_value.get.side_effect = [
        FakeExecute({"id": "small", "sizeEstimate": 1024, "payload": {"headers": [], "parts": []}}),
        FakeExecute({"id": "large", "sizeEstimate": 3 * 1024 * 1024, "payload": {"headers": [], "parts": []}}),
    ]

    messages = GmailScanner(service).scan(min_size_mb=1)

    assert [message["id"] for message in messages] == ["large"]


def test_message_fetch_uses_full_format_for_attachment_metadata():
    service = Mock()
    service.users.return_value.messages.return_value.get.return_value = FakeExecute(
        {"id": "message-1", "sizeEstimate": 1, "payload": {"headers": [], "parts": []}}
    )

    GmailScanner(service)._get_message("message-1")

    service.users.return_value.messages.return_value.get.assert_called_once_with(
        userId="me", id="message-1", format="full"
    )


def test_scan_stops_between_message_fetches():
    progress = Mock(processed=0)
    progress.status = "idle"
    progress.total = 0
    progress.error = None
    service = Mock()
    service.users.return_value.messages.return_value.list.return_value = FakeExecute(
        {"messages": [{"id": "one"}, {"id": "two"}]}
    )
    service.users.return_value.messages.return_value.get.return_value = FakeExecute(
        {"id": "one", "sizeEstimate": 1, "payload": {"headers": [], "parts": []}}
    )

    messages = GmailScanner(service, progress).scan(should_stop=lambda: progress.processed >= 1)

    assert [message["id"] for message in messages] == ["one"]
    assert progress.status == "cancelled"
    service.users.return_value.messages.return_value.get.assert_called_once()


def test_handles_gmail_api_pagination_next_page_token():
    service = Mock()
    service.users.return_value.messages.return_value.list.side_effect = [
        FakeExecute({"messages": [{"id": "one"}], "nextPageToken": "next"}),
        FakeExecute({"messages": [{"id": "two"}]}),
    ]
    service.users.return_value.messages.return_value.get.side_effect = [
        FakeExecute({"id": "one", "sizeEstimate": 1, "payload": {"headers": [], "parts": []}}),
        FakeExecute({"id": "two", "sizeEstimate": 1, "payload": {"headers": [], "parts": []}}),
    ]

    messages = GmailScanner(service).scan()

    assert [message["id"] for message in messages] == ["one", "two"]
    assert service.users.return_value.messages.return_value.list.call_args_list == [
        call(userId="me", q="has:attachment", pageToken=None),
        call(userId="me", q="has:attachment", pageToken="next"),
    ]


def test_rate_limiting_handled_with_exponential_backoff():
    resp = SimpleNamespace(status=429, reason="rate limited")
    error = HttpError(resp, b"rate limited")
    first = Mock()
    first.execute.side_effect = error
    second = Mock()
    second.execute.return_value = {"ok": True}
    factory = Mock(side_effect=[first, second])

    with patch("gmail_analyzer.scanner.time.sleep") as sleep, patch("gmail_analyzer.scanner.random.uniform", return_value=0):
        assert retry_api_call(factory, base_delay=1) == {"ok": True}

    sleep.assert_called_once_with(1)


def test_transport_errors_are_retried_with_exponential_backoff():
    first = Mock()
    first.execute.side_effect = ssl.SSLError("record layer failure")
    second = Mock()
    second.execute.return_value = {"ok": True}
    factory = Mock(side_effect=[first, second])

    with patch("gmail_analyzer.scanner.time.sleep") as sleep, patch("gmail_analyzer.scanner.random.uniform", return_value=0):
        assert retry_api_call(factory, base_delay=1) == {"ok": True}

    sleep.assert_called_once_with(1)


def test_get_attachment_decodes_base64url_data():
    service = Mock()
    encoded = base64.urlsafe_b64encode(b"file contents").decode("utf-8")
    service.users.return_value.messages.return_value.attachments.return_value.get.return_value = FakeExecute({"data": encoded})

    data = GmailScanner(service).get_attachment("msg-1", "att-1")

    assert data == b"file contents"
