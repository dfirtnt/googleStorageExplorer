from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from gmail_analyzer.auth import CredentialsMissingError, load_credentials


def test_oauth_token_loading_from_token_json(tmp_path):
    token_path = tmp_path / "token.json"
    token_path.write_text("{}", encoding="utf-8")
    credentials = Mock(valid=True, expired=False)

    with patch("gmail_analyzer.auth.Credentials.from_authorized_user_file", return_value=credentials) as loader:
        assert load_credentials(token_path=token_path, credentials_path=tmp_path / "credentials.json") is credentials

    loader.assert_called_once()


def test_oauth_flow_triggered_when_token_json_missing(tmp_path):
    credentials_path = tmp_path / "credentials.json"
    credentials_path.write_text("{}", encoding="utf-8")
    credentials = Mock(valid=True)
    credentials.to_json.return_value = '{"token": "value"}'
    flow = Mock()
    flow.run_local_server.return_value = credentials

    with patch("gmail_analyzer.auth.InstalledAppFlow.from_client_secrets_file", return_value=flow):
        assert load_credentials(token_path=tmp_path / "token.json", credentials_path=credentials_path) is credentials

    flow.run_local_server.assert_called_once_with(port=0)
    assert (tmp_path / "token.json").read_text(encoding="utf-8") == '{"token": "value"}'


def test_credentials_missing_raises_user_facing_error(tmp_path):
    with pytest.raises(CredentialsMissingError, match="credentials.json"):
        load_credentials(token_path=tmp_path / "token.json", credentials_path=tmp_path / "credentials.json")
