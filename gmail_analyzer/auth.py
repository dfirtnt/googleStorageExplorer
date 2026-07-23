from __future__ import annotations

from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow, InstalledAppFlow


SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
]


class CredentialsMissingError(FileNotFoundError):
    """Raised when the local OAuth client secrets file is missing."""


class AuthorizationRequiredError(RuntimeError):
    """Raised when the user has not completed OAuth yet."""


def load_saved_credentials(
    token_path: str | Path = "token.json",
    scopes: list[str] | None = None,
):
    scopes = scopes or SCOPES
    token_file = Path(token_path)
    if not token_file.exists():
        raise AuthorizationRequiredError("Google authorization is required before scanning Gmail.")

    creds = Credentials.from_authorized_user_file(str(token_file), scopes)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token_file.write_text(creds.to_json(), encoding="utf-8")

    if creds and creds.valid:
        return creds

    raise AuthorizationRequiredError("Google authorization has expired. Reconnect Google and try again.")


def load_credentials(
    token_path: str | Path = "token.json",
    credentials_path: str | Path = "credentials.json",
    scopes: list[str] | None = None,
):
    scopes = scopes or SCOPES
    token_file = Path(token_path)
    credentials_file = Path(credentials_path)
    creds = None

    if token_file.exists():
        creds = Credentials.from_authorized_user_file(str(token_file), scopes)

    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())

    if creds and creds.valid:
        return creds

    if not credentials_file.exists():
        raise CredentialsMissingError(
            "credentials.json was not found. Download it from Google Cloud Console and place it next to app.py."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(credentials_file), scopes)
    creds = flow.run_local_server(port=0)
    token_file.write_text(creds.to_json(), encoding="utf-8")
    return creds


def build_web_flow(
    credentials_path: str | Path = "credentials.json",
    scopes: list[str] | None = None,
    redirect_uri: str | None = None,
    state: str | None = None,
    code_verifier: str | None = None,
) -> Flow:
    credentials_file = Path(credentials_path)
    if not credentials_file.exists():
        raise CredentialsMissingError(
            "credentials.json was not found. Download it from Google Cloud Console and place it next to app.py."
        )
    flow = Flow.from_client_secrets_file(
        str(credentials_file),
        scopes or SCOPES,
        redirect_uri=redirect_uri,
        state=state,
        code_verifier=code_verifier,
    )
    return flow
