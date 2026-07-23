from __future__ import annotations

import base64
import random
import ssl
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Callable

from googleapiclient.errors import HttpError
from httplib2 import ServerNotFoundError


RETRIABLE_STATUS_CODES = {403, 429, 500, 502, 503, 504}


@dataclass
class ScanProgress:
    status: str = "idle"
    processed: int = 0
    total: int = 0
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "processed": self.processed,
            "total": self.total,
            "error": self.error,
        }


def gmail_date(date_value: str) -> str | None:
    if not date_value:
        return None
    try:
        parsed = datetime.strptime(date_value, "%Y-%m-%d")
    except ValueError:
        return None
    return f"{parsed.year}/{parsed.month}/{parsed.day}"


def build_search_query(
    min_size_mb: float | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    sender: str | None = None,
) -> str:
    parts = ["has:attachment"]
    if min_size_mb and min_size_mb > 0:
        parts.append(f"larger:{int(min_size_mb)}M")
    gmail_date_from = gmail_date(date_from or "")
    if gmail_date_from:
        parts.append(f"after:{gmail_date_from}")
    if date_to:
        try:
            parsed_to = datetime.strptime(date_to, "%Y-%m-%d") + timedelta(days=1)
            parts.append(f"before:{parsed_to.year}/{parsed_to.month}/{parsed_to.day}")
        except ValueError:
            pass
    sender_value = (sender or "").strip()
    if sender_value:
        parts.append(f"from:{sender_value}")
    return " ".join(parts)


def bytes_to_mb(size_bytes: int | None) -> float:
    if not size_bytes:
        return 0.0
    return round(size_bytes / (1024 * 1024), 2)


def extract_headers(headers: list[dict[str, str]]) -> dict[str, str]:
    wanted = {"Date": "date", "From": "from", "Subject": "subject"}
    output = {"date": "", "from": "", "subject": ""}
    for header in headers:
        name = header.get("name", "")
        if name in wanted:
            output[wanted[name]] = header.get("value", "")
    return output


def normalize_date(date_value: str) -> str:
    if not date_value:
        return ""
    try:
        return parsedate_to_datetime(date_value).isoformat()
    except (TypeError, ValueError):
        return date_value


def part_header(part: dict[str, Any], header_name: str) -> str:
    for header in part.get("headers", []) or []:
        if header.get("name", "").lower() == header_name.lower():
            return header.get("value", "")
    return ""


def extension_for_mime(mime_type: str) -> str:
    extensions = {
        "image/gif": ".gif",
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/tiff": ".tiff",
        "image/bmp": ".bmp",
        "image/svg+xml": ".svg",
    }
    return extensions.get(mime_type.lower(), ".img")


def extract_attachments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    attachments: list[dict[str, Any]] = []
    inline_image_count = 0

    def visit(part: dict[str, Any]) -> None:
        nonlocal inline_image_count
        body = part.get("body", {})
        filename = part.get("filename") or ""
        attachment_id = body.get("attachmentId")
        mime_type = part.get("mimeType") or ""
        is_inline_image = mime_type.lower().startswith("image/") and bool(attachment_id)
        if attachment_id and (filename or is_inline_image):
            if not filename:
                inline_image_count += 1
                filename = f"inline-image-{inline_image_count}{extension_for_mime(mime_type)}"
            size_bytes = int(body.get("size") or 0)
            disposition = part_header(part, "Content-Disposition").split(";")[0].strip().lower()
            attachments.append(
                {
                    "filename": filename,
                    "size_bytes": size_bytes,
                    "size_mb": bytes_to_mb(size_bytes),
                    "attachment_id": attachment_id,
                    "mime_type": mime_type,
                    "disposition": disposition or ("inline" if is_inline_image else "attachment"),
                    "inline": is_inline_image or disposition == "inline",
                }
            )
        for child in part.get("parts", []) or []:
            visit(child)

    visit(payload or {})
    return attachments


def retry_api_call(callable_factory: Callable[[], Any], max_attempts: int = 5, base_delay: float = 0.5) -> Any:
    last_error = None
    for attempt in range(max_attempts):
        try:
            return callable_factory().execute()
        except HttpError as exc:
            last_error = exc
            status = getattr(exc.resp, "status", None)
            if status not in RETRIABLE_STATUS_CODES or attempt == max_attempts - 1:
                raise
            sleep_for = base_delay * (2**attempt) + random.uniform(0, 0.1)
            time.sleep(sleep_for)
        except (ssl.SSLError, TimeoutError, ConnectionError, ServerNotFoundError) as exc:
            last_error = exc
            if attempt == max_attempts - 1:
                raise
            sleep_for = base_delay * (2**attempt) + random.uniform(0, 0.1)
            time.sleep(sleep_for)
    if last_error:
        raise last_error


class GmailScanner:
    def __init__(self, service, progress: ScanProgress | None = None):
        self.service = service
        self.progress = progress or ScanProgress()

    def scan(
        self,
        min_size_mb: float | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        sender: str | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> list[dict[str, Any]]:
        should_stop = should_stop or (lambda: False)
        self.progress.status = "scanning"
        self.progress.processed = 0
        self.progress.total = 0
        self.progress.error = None
        message_refs = self._list_message_refs(build_search_query(min_size_mb, date_from, date_to, sender), should_stop)
        self.progress.total = len(message_refs)
        if should_stop():
            self.progress.status = "cancelled"
            return []

        messages = []
        for ref in message_refs:
            if should_stop():
                break
            message = self._get_message(ref["id"])
            record = self._format_message(message)
            if not min_size_mb or record["size_mb"] >= min_size_mb:
                messages.append(record)
            self.progress.processed += 1

        messages.sort(key=lambda item: item["size_bytes"], reverse=True)
        self.progress.status = "cancelled" if should_stop() else "complete"
        return messages

    def _list_message_refs(self, query: str, should_stop: Callable[[], bool] | None = None) -> list[dict[str, str]]:
        should_stop = should_stop or (lambda: False)
        refs: list[dict[str, str]] = []
        page_token = None
        while True:
            if should_stop():
                return refs
            response = retry_api_call(
                lambda page_token=page_token: self.service.users()
                .messages()
                .list(userId="me", q=query, pageToken=page_token)
            )
            refs.extend(response.get("messages", []))
            page_token = response.get("nextPageToken")
            if not page_token:
                return refs

    def _get_message(self, message_id: str) -> dict[str, Any]:
        return retry_api_call(
            lambda: self.service.users().messages().get(userId="me", id=message_id, format="full")
        )

    def _format_message(self, message: dict[str, Any]) -> dict[str, Any]:
        payload = message.get("payload", {})
        headers = extract_headers(payload.get("headers", []))
        attachments = extract_attachments(payload)
        return {
            "id": message["id"],
            "date": normalize_date(headers["date"]),
            "from": headers["from"],
            "subject": headers["subject"],
            "size_bytes": int(message.get("sizeEstimate") or 0),
            "size_mb": bytes_to_mb(int(message.get("sizeEstimate") or 0)),
            "has_attachment": bool(attachments),
            "attachments": attachments,
        }

    def get_attachment(self, message_id: str, attachment_id: str) -> bytes:
        response = retry_api_call(
            lambda: self.service.users()
            .messages()
            .attachments()
            .get(userId="me", messageId=message_id, id=attachment_id)
        )
        return base64.urlsafe_b64decode(response["data"].encode("utf-8"))

    def trash_messages(self, message_ids: list[str]) -> None:
        for message_id in message_ids:
            retry_api_call(lambda message_id=message_id: self.service.users().messages().trash(userId="me", id=message_id))
