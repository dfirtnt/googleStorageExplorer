from gmail_analyzer.reporter import messages_response


def test_pagination_returns_correct_slice_of_results():
    messages = [{"id": str(number), "size_bytes": 1, "size_mb": 1} for number in range(75)]

    response = messages_response(messages, page=2, per_page=50)

    assert response["total"] == 75
    assert len(response["messages"]) == 25
    assert response["messages"][0]["id"] == "50"


def test_sender_date_and_min_size_filters():
    messages = [
        {"id": "1", "from": "a@example.com", "date": "2026-06-20", "size_mb": 2, "size_bytes": 2},
        {"id": "2", "from": "b@example.com", "date": "2026-06-25", "size_mb": 20, "size_bytes": 20},
    ]

    response = messages_response(messages, min_size_mb=10, sender="b@", date_from="2026-06-24", date_to="2026-06-26")

    assert [message["id"] for message in response["messages"]] == ["2"]
