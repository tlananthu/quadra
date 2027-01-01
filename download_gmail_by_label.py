import base64
import re
import sys
from email import policy
from email.parser import BytesHeaderParser
from email.utils import parsedate_to_datetime
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# ================= CONFIGURATION =================
# Labels to download from (case-insensitive; supports nested labels like "Work/Invoices")
SOURCE_LABELS = ["Contract_Note"]

# "ANY" = download if email has ANY of the labels above (OR)
# "ALL" = download only if email has ALL of the labels above (AND)
MATCH_MODE = "ANY"

# New label applied after a successful download (created automatically if missing)
TARGET_LABEL = "Gmail_Downloaded"

# Destination folder on your G: drive
# For Google Drive for Desktop, this is usually: Path(r"G:\My Drive\GmailDownloads")
OUTPUT_DIR = Path(r"G:\GmailDownloads")

# Skip emails that already carry TARGET_LABEL
SKIP_IF_TARGET_LABEL_EXISTS = True

# Set to True to also remove SOURCE_LABELS after downloading (moves rather than tags)
REMOVE_SOURCE_LABELS = False

# OAuth files (keep these private; never share or commit to Git)
CREDENTIALS_FILE = Path("credentials.json")
TOKEN_FILE = Path("token.json")

# Permits reading messages, listing/creating labels, and modifying message labels
SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
# =================================================


def get_gmail_service(credentials_path: Path, token_path: Path):
    """Authenticate via OAuth 2.0 and return a Gmail API service client."""
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except RefreshError:
                # Happens if the OAuth Testing-mode token expired or was revoked
                creds = None

        if not creds:
            if not credentials_path.exists():
                raise FileNotFoundError(
                    f"Missing '{credentials_path}'. Download your OAuth Desktop client JSON "
                    "from Google Cloud Console and place it beside this script."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
            creds = flow.run_local_server(port=0)

        token_path.write_text(creds.to_json(), encoding="utf-8")

    return build("gmail", "v1", credentials=creds)


def fetch_labels_map(service) -> dict[str, str]:
    """Map lowercased label names and IDs to canonical Gmail label IDs."""
    resp = service.users().labels().list(userId="me").execute(num_retries=3)
    label_map: dict[str, str] = {}
    for lbl in resp.get("labels", []):
        label_map[lbl["name"].lower()] = lbl["id"]
        label_map[lbl["id"].lower()] = lbl["id"]
    return label_map


def get_or_create_label(service, label_name: str, label_map: dict[str, str]) -> str:
    """Return an existing label ID or create the label if it does not exist."""
    existing_id = label_map.get(label_name.lower())
    if existing_id:
        return existing_id

    created = (
        service.users()
        .labels()
        .create(
            userId="me",
            body={
                "name": label_name,
                "labelListVisibility": "labelShow",
                "messageListVisibility": "show",
            },
        )
        .execute(num_retries=3)
    )
    print(f"Created new Gmail label: '{created['name']}' (id={created['id']})")
    return created["id"]


def list_message_ids(service, label_ids: list[str]) -> set[str]:
    """List all message IDs containing every label ID in label_ids."""
    msg_ids: set[str] = set()
    page_token = None

    while True:
        resp = (
            service.users()
            .messages()
            .list(
                userId="me",
                labelIds=label_ids,
                pageToken=page_token,
                maxResults=500,
            )
            .execute(num_retries=3)
        )
        for msg in resp.get("messages", []):
            msg_ids.add(msg["id"])

        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    return msg_ids


def sanitize_filename(text: str, max_length: int = 60) -> str:
    """Clean a string so it is valid for Windows paths."""
    cleaned = re.sub(r"[\r\n\t]+", " ", text)
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        return "no-subject"
    return cleaned[:max_length].rstrip(" .")


def build_filename(raw_bytes: bytes, msg_id: str) -> str:
    """Build a collision-free .eml filename from Date, Subject, and Gmail message ID."""
    headers = BytesHeaderParser(policy=policy.default).parsebytes(raw_bytes)

    try:
        raw_subject = str(headers.get("Subject", "no-subject"))
    except Exception:
        raw_subject = "no-subject"

    date_prefix = "unknown-date"
    try:
        raw_date = headers.get("Date", "")
        if raw_date:
            dt = parsedate_to_datetime(str(raw_date))
            if dt.tzinfo is not None:
                dt = dt.astimezone()
            date_prefix = dt.strftime("%Y-%m-%d_%H%M%S")
    except (ValueError, TypeError, IndexError):
        pass

    subject_part = sanitize_filename(raw_subject)
    return f"{date_prefix}_{subject_part}_{msg_id}.eml"


def main():
    mode = MATCH_MODE.upper()
    if mode not in ("ANY", "ALL"):
        sys.exit("MATCH_MODE must be 'ANY' or 'ALL'.")

    if OUTPUT_DIR.drive and not Path(OUTPUT_DIR.drive + "\\").exists():
        sys.exit(
            f"Drive {OUTPUT_DIR.drive} is not available. "
            "Check that your G: drive is mounted and try again."
        )
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    service = get_gmail_service(CREDENTIALS_FILE, TOKEN_FILE)
    label_map = fetch_labels_map(service)

    missing = [name for name in SOURCE_LABELS if name.lower() not in label_map]
    if missing:
        if mode == "ALL":
            sys.exit(f"Label(s) not found for MATCH_MODE='ALL': {', '.join(missing)}")
        print(f"Warning: Label(s) not found (skipping): {', '.join(missing)}")

    source_label_ids = list(
        dict.fromkeys(
            label_map[name.lower()] for name in SOURCE_LABELS if name.lower() in label_map
        )
    )
    if not source_label_ids:
        sys.exit("No valid source labels found. Check SOURCE_LABELS and try again.")

    target_label_id = get_or_create_label(service, TARGET_LABEL, label_map)

    # Gather matching message IDs (deduplicated automatically via set)
    if mode == "ALL":
        candidate_ids = list_message_ids(service, source_label_ids)
    else:
        candidate_ids = set()
        for lid in source_label_ids:
            candidate_ids |= list_message_ids(service, [lid])

    if SKIP_IF_TARGET_LABEL_EXISTS:
        already_labeled = list_message_ids(service, [target_label_id])
        candidate_ids -= already_labeled

    if not candidate_ids:
        print("No new emails found matching your label criteria.")
        return

    print(f"Found {len(candidate_ids)} email(s) to download into '{OUTPUT_DIR}'.")

    remove_ids = (
        [lid for lid in source_label_ids if lid != target_label_id]
        if REMOVE_SOURCE_LABELS
        else []
    )
    downloaded = 0
    failed = 0

    for msg_id in sorted(candidate_ids):
        try:
            msg = (
                service.users()
                .messages()
                .get(userId="me", id=msg_id, format="raw")
                .execute(num_retries=3)
            )
            raw_b64 = msg["raw"]
            raw_b64 += "=" * (-len(raw_b64) % 4)
            raw_bytes = base64.urlsafe_b64decode(raw_b64)

            file_path = OUTPUT_DIR / build_filename(raw_bytes, msg_id)
            file_path.write_bytes(raw_bytes)

            modify_body: dict[str, list[str]] = {"addLabelIds": [target_label_id]}
            if remove_ids:
                modify_body["removeLabelIds"] = remove_ids

            service.users().messages().modify(
                userId="me", id=msg_id, body=modify_body
            ).execute(num_retries=3)

            downloaded += 1
            print(f"[{downloaded}/{len(candidate_ids)}] Saved: {file_path.name}")

        except (HttpError, OSError, KeyError) as exc:
            failed += 1
            print(f"Error processing message {msg_id}: {exc}")

    print(f"\nDone. Downloaded & labeled: {downloaded} | Failed: {failed}")


if __name__ == "__main__":
    main()