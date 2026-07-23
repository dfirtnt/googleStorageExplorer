from __future__ import annotations

from typing import Any


def paginate(messages: list[dict[str, Any]], page: int = 1, per_page: int = 50) -> dict[str, Any]:
    page = max(page, 1)
    per_page = max(min(per_page, 200), 1)
    start = (page - 1) * per_page
    end = start + per_page
    return {
        "messages": messages[start:end],
        "page": page,
        "per_page": per_page,
        "total": len(messages),
    }


def filter_messages(
    messages: list[dict[str, Any]],
    min_size_mb: float | None = None,
    sender: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict[str, Any]]:
    filtered = []
    sender_value = (sender or "").lower().strip()
    for message in messages:
        if min_size_mb is not None and message.get("size_mb", 0) < min_size_mb:
            continue
        if sender_value and sender_value not in message.get("from", "").lower():
            continue
        date_value = message.get("date", "")[:10]
        if date_from and date_value and date_value < date_from:
            continue
        if date_to and date_value and date_value > date_to:
            continue
        filtered.append(message)
    return filtered


def messages_response(
    messages: list[dict[str, Any]],
    page: int = 1,
    per_page: int = 50,
    min_size_mb: float | None = None,
    sender: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    filtered = filter_messages(messages, min_size_mb, sender, date_from, date_to)
    total_bytes = sum(item.get("size_bytes", 0) for item in filtered)
    response = paginate(filtered, page, per_page)
    response["summary"] = {
        "total_messages": len(filtered),
        "total_size_bytes": total_bytes,
        "total_size_mb": round(total_bytes / (1024 * 1024), 2),
        "total_size_gb": round(total_bytes / (1024 * 1024 * 1024), 2),
    }
    return response
