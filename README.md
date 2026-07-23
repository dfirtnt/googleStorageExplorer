# Gmail Storage Analyzer

Gmail Storage Analyzer is a local Flask web app that scans Gmail message metadata, sorts messages with attachments by size, and lets you preview attachment metadata, download attachments, and move messages to Trash.

The app runs on your computer only. It does not use a database and does not store or log email body content.

## Set Up Google Access

1. Go to [Google Cloud Console](https://console.cloud.google.com/).
2. Create a new project.
3. In the project, open **APIs & Services**.
4. Select **Enable APIs and Services**.
5. Search for **Gmail API** and enable it.
6. Open **OAuth consent screen** and create a consent screen for a desktop/local app.
7. Open **Credentials**.
8. Select **Create Credentials**.
9. Choose **OAuth client ID**.
10. Choose **Web application**.
11. Download the JSON file.
11. Add this authorized redirect URI:

```text
http://127.0.0.1:5000/oauth2callback
```

12. Download the JSON file.
13. Rename it to `credentials.json`.
14. Put `credentials.json` in this folder, next to `app.py`.

The app asks for these Gmail permissions:

- Read Gmail metadata and attachments.
- Move selected messages to Trash.

## Install and Run

1. Open a terminal in this folder.
2. Install dependencies:

```bash
pip3 install -r requirements.txt
```

3. Start the app:

```bash
python3 app.py
```

4. Open your browser to:

```text
http://localhost:5000
```

5. Click **Connect Google**.
6. Approve the Google sign-in and consent flow.
7. After approval, the app saves `token.json` locally so future runs do not need the browser flow unless the token expires or is revoked.
8. Click **Scan Gmail**.

## Using the App

- The table sorts by message size, largest first.
- Use filters for date range, minimum size, and sender.
- Use **Preview** to show attachment filenames and sizes.
- Use **Download** to download an attachment.
- Select rows to download attachments as a zip or move messages to Trash in bulk.

## Delete Behavior

Delete means **move to Gmail Trash**. The app never permanently deletes messages.

Storage is not actually freed until you empty Gmail Trash yourself:

1. Open Gmail.
2. Open **Trash**.
3. Review the messages.
4. Empty Trash when you are sure.

The app will always show this warning after delete actions:

```text
Messages moved to Trash. Empty Gmail Trash to free storage.
```

## Files That Must Stay Private

These files are ignored by git and should not be committed:

- `credentials.json`
- `token.json`

## Run Tests

```bash
python3 -m pytest
```
