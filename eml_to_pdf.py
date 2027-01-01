import base64
import getpass
import html
import io
import re
import sys
from email import policy
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import unquote

from playwright.sync_api import sync_playwright

try:
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import DependencyError, FileNotDecryptedError, WrongPasswordError
except ImportError:
    PdfReader = PdfWriter = None
    DependencyError = FileNotDecryptedError = WrongPasswordError = Exception

# ================= CONFIGURATION =================
INPUT_DIR = Path(r"G:\GmailDownloads")
OUTPUT_DIR = Path(r"G:\GmailDownloads\PDFs")

# Skip .eml files that already have a matching .pdf in OUTPUT_DIR.
# Set to False if you already generated email PDFs earlier and want to re-run
# to extract and unlock attachments.
SKIP_EXISTING = False

# False = faster & safer (blocks remote images and tracking pixels)
# True  = loads external images/logos over HTTP/HTTPS
LOAD_EXTERNAL_RESOURCES = False

# Page size: "A4" or "Letter"
PAGE_FORMAT = "A4"

# -------- Attachment & PDF Unlock Settings --------
# Saves attachments into OUTPUT_DIR\attachments\<email_name>\
SAVE_ATTACHMENTS = True

# Automatically decrypt password-protected PDF attachments before saving
UNLOCK_PDF_ATTACHMENTS = True

# Optional: path to a local text file (one password per line, '#' lines ignored).
# Keep this file OUTSIDE Google Drive (G:\), e.g., Path(r"C:\Temp\pdf_passwords.txt")
# Leave as None to enter everything privately at runtime.
PASSWORDS_FILE: Path | None = None

# If no candidate matches a locked PDF attachment, prompt once for that file
PROMPT_FOR_UNMATCHED = True

# True  = save the original encrypted PDF if unlocking is skipped or fails
# False = omit locked PDFs that could not be unlocked
SAVE_LOCKED_FALLBACK = True
# =================================================


def safe_get_text(part) -> str:
    """Decode text safely even if an email declares an invalid or unusual charset."""
    try:
        content = part.get_content()
        return content if isinstance(content, str) else str(content)
    except (LookupError, UnicodeDecodeError, ValueError):
        payload = part.get_payload(decode=True) or b""
        charset = part.get_content_charset() or "utf-8"
        try:
            return payload.decode(charset, errors="replace")
        except LookupError:
            return payload.decode("utf-8", errors="replace")


def extract_email_parts(msg):
    """Extract headers, HTML/plain bodies, inline CID images, and attachments."""
    headers = {
        "Subject": str(msg.get("Subject", "(No Subject)")),
        "From": str(msg.get("From", "")),
        "To": str(msg.get("To", "")),
        "Cc": str(msg.get("Cc", "")),
        "Date": str(msg.get("Date", "")),
    }

    cid_map: dict[str, str] = {}
    attachments: list[tuple[str, bytes]] = []

    html_part = msg.get_body(preferencelist=("html",))
    text_part = msg.get_body(preferencelist=("plain",))
    html_body = safe_get_text(html_part) if html_part else ""
    text_body = safe_get_text(text_part) if text_part else ""

    for part in msg.walk():
        if part.is_multipart() or part is html_part or part is text_part:
            continue

        filename = part.get_filename()
        disposition = (part.get_content_disposition() or "").lower()
        content_id = (part.get("Content-ID") or "").strip().strip("<>")
        payload = part.get_payload(decode=True)

        if payload is None:
            continue

        if content_id and disposition != "attachment":
            mime_type = part.get_content_type() or "application/octet-stream"
            b64 = base64.b64encode(payload).decode("ascii")
            cid_map[content_id.lower()] = f"data:{mime_type};base64,{b64}"
        elif disposition == "attachment" or filename:
            attachments.append((filename or "unnamed_attachment", payload))

    return headers, html_body, text_body, cid_map, attachments


def inline_cid_images(html_content: str, cid_map: dict[str, str]) -> str:
    """Replace cid:... references with inline base64 data URIs."""
    if not cid_map:
        return html_content

    def replacer(match: re.Match) -> str:
        raw_cid = unquote(match.group(1)).strip().lower()
        return cid_map.get(raw_cid, match.group(0))

    return re.sub(
        r"(?<![a-zA-Z0-9_-])cid:([^\"'\s)>]+)",
        replacer,
        html_content,
        flags=re.IGNORECASE,
    )


def build_html_document(
    headers: dict[str, str],
    html_body: str,
    text_body: str,
    cid_map: dict[str, str],
    attachment_names: list[str],
) -> str:
    """Combine metadata headers and body into a printable HTML document."""
    rows = []
    for label in ("From", "To", "Cc", "Date"):
        value = headers.get(label, "").strip()
        if value:
            rows.append(
                f'<tr>'
                f'<td style="font-weight:600;color:#444;padding:2px 10px 2px 0;'
                f'vertical-align:top;white-space:nowrap;">{label}:</td>'
                f'<td style="color:#111;padding:2px 0;word-break:break-word;">'
                f'{html.escape(value)}</td>'
                f'</tr>'
            )

    if attachment_names:
        att_list = ", ".join(html.escape(name) for name in attachment_names)
        rows.append(
            f'<tr>'
            f'<td style="font-weight:600;color:#444;padding:6px 10px 2px 0;'
            f'vertical-align:top;white-space:nowrap;">Attachments:</td>'
            f'<td style="color:#333;padding:6px 0 2px 0;word-break:break-word;">'
            f'{att_list}</td>'
            f'</tr>'
        )

    header_block = (
        f'<div style="font-family:Arial,Helvetica,sans-serif;font-size:12px;'
        f'color:#111;background:#f7f7f7;border:1px solid #ddd;'
        f'border-radius:4px;padding:12px 16px;margin:0 0 18px 0;">'
        f'<div style="font-size:16px;font-weight:700;margin:0 0 8px 0;'
        f'word-break:break-word;">{html.escape(headers["Subject"])}</div>'
        f'<table style="border-collapse:collapse;width:100%;font-size:12px;">'
        f'{"".join(rows)}</table></div>'
    )

    if html_body.strip():
        processed_body = inline_cid_images(html_body, cid_map)
        body_open = re.search(r"<body\b[^>]*>", processed_body, flags=re.IGNORECASE)
        if body_open:
            insert_pos = body_open.end()
            return processed_body[:insert_pos] + header_block + processed_body[insert_pos:]
        body_html = processed_body
    else:
        safe_text = html.escape(text_body or "(Empty message body)")
        body_html = (
            f'<pre style="font-family:Arial,Helvetica,sans-serif;font-size:12.5px;'
            f'line-height:1.5;white-space:pre-wrap;word-wrap:break-word;margin:0;">'
            f'{safe_text}</pre>'
        )

    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<style>img { max-width: 100%; height: auto; }</style>'
        f'</head><body style="margin:0;padding:0;font-family:Arial,Helvetica,sans-serif;">'
        f'{header_block}{body_html}</body></html>'
    )


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return cleaned or "unnamed_attachment"


# -------- PDF Unlock Helpers --------
def add_candidate(
    candidates: list[tuple[str, str]],
    seen: set[str],
    label: str,
    value: str,
    *,
    allow_empty: bool = False,
) -> None:
    if not value and not allow_empty:
        return
    if value in seen:
        return
    seen.add(value)
    candidates.append((label, value))


def load_passwords_file(path: Path) -> list[tuple[str, str]]:
    if not path.exists():
        sys.exit(f"PASSWORDS_FILE not found: {path}")
    items: list[tuple[str, str]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        pw = raw.strip("\r\n")
        if not pw or pw.lstrip().startswith("#"):
            continue
        items.append((f"file line #{line_no}", pw))
    return items


def build_candidates() -> list[tuple[str, str]]:
    """Build a deduplicated list of (rule_label, password) pairs without saving to disk."""
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()

    # Try blank password first (handles permissions-only / owner locks)
    add_candidate(candidates, seen, "permissions-only (blank)", "", allow_empty=True)

    if PASSWORDS_FILE is not None:
        for label, pw in load_passwords_file(PASSWORDS_FILE):
            add_candidate(candidates, seen, label, pw)

    print("Enter optional details to auto-build PDF attachment passwords.")
    print("(Typing is hidden for privacy; press Enter to skip any field.)\n")

    pan_raw = getpass.getpass("PAN number (e.g. ABCDE1234F): ")
    dob_raw = getpass.getpass("Date of birth (DDMMYYYY or DD-MM-YYYY): ")
    name_raw = getpass.getpass("Account holder name (first 4 letters used): ")
    mobile_raw = getpass.getpass("Registered mobile number: ")

    pan = re.sub(r"\s+", "", pan_raw)
    dob_digits = re.sub(r"\D", "", dob_raw)
    name_clean = re.sub(r"[^A-Za-z]", "", name_raw)
    name4 = name_clean[:4]
    mobile_digits = re.sub(r"\D", "", mobile_raw)
    mobile_last4 = mobile_digits[-4:] if len(mobile_digits) >= 4 else ""

    if dob_raw and len(dob_digits) != 8:
        print("  Note: DOB did not contain 8 digits (expected DDMMYYYY); skipping DOB combos.")
        dob_digits = ""

    dd = mm = yyyy = yy = ""
    if dob_digits:
        dd, mm, yyyy = dob_digits[:2], dob_digits[2:4], dob_digits[4:]
        yy = yyyy[2:]

    print("\nAdd any extra standalone passwords (one per line; press Enter when done):")
    custom_idx = 1
    while True:
        extra = getpass.getpass(f"  Extra password #{custom_idx} (Enter to finish): ")
        if not extra:
            break
        add_candidate(candidates, seen, f"custom #{custom_idx}", extra)
        custom_idx += 1

    if pan:
        add_candidate(candidates, seen, "PAN (UPPER)", pan.upper())
        add_candidate(candidates, seen, "PAN (lower)", pan.lower())

    if dob_digits:
        add_candidate(candidates, seen, "DOB (DDMMYYYY)", f"{dd}{mm}{yyyy}")
        add_candidate(candidates, seen, "DOB (DDMMYY)", f"{dd}{mm}{yy}")
        add_candidate(candidates, seen, "DOB (YYYYMMDD)", f"{yyyy}{mm}{dd}")
        add_candidate(candidates, seen, "DOB (DD-MM-YYYY)", f"{dd}-{mm}-{yyyy}")
        add_candidate(candidates, seen, "DOB (DD/MM/YYYY)", f"{dd}/{mm}/{yyyy}")

    if pan and dob_digits:
        add_candidate(candidates, seen, "PAN(UPPER)+DDMMYYYY", pan.upper() + dob_digits)
        add_candidate(candidates, seen, "PAN(lower)+DDMMYYYY", pan.lower() + dob_digits)
        add_candidate(candidates, seen, "PAN(UPPER)+DDMMYY", pan.upper() + dd + mm + yy)
        add_candidate(candidates, seen, "PAN(lower)+DDMMYY", pan.lower() + dd + mm + yy)
        add_candidate(candidates, seen, "PAN(UPPER)+DDMM", pan.upper() + dd + mm)
        add_candidate(candidates, seen, "PAN(lower)+DDMM", pan.lower() + dd + mm)
        add_candidate(candidates, seen, "PAN(UPPER)+YYYYMMDD", pan.upper() + yyyy + mm + dd)
        add_candidate(candidates, seen, "DDMMYYYY+PAN(UPPER)", dob_digits + pan.upper())

    if name4 and dob_digits:
        add_candidate(candidates, seen, "NAME4(UPPER)+DDMM", name4.upper() + dd + mm)
        add_candidate(candidates, seen, "NAME4(lower)+DDMM", name4.lower() + dd + mm)
        add_candidate(candidates, seen, "NAME4(Title)+DDMM", name4.capitalize() + dd + mm)
        add_candidate(candidates, seen, "NAME4(UPPER)+DDMMYYYY", name4.upper() + dob_digits)
        add_candidate(candidates, seen, "NAME4(lower)+DDMMYYYY", name4.lower() + dob_digits)
        add_candidate(candidates, seen, "NAME4(UPPER)+DDMMYY", name4.upper() + dd + mm + yy)
        add_candidate(candidates, seen, "NAME4(UPPER)+YYYY", name4.upper() + yyyy)
        add_candidate(candidates, seen, "NAME4(lower)+YYYY", name4.lower() + yyyy)

    if name4 and mobile_last4:
        add_candidate(candidates, seen, "NAME4(UPPER)+MOBILE4", name4.upper() + mobile_last4)
        add_candidate(candidates, seen, "NAME4(lower)+MOBILE4", name4.lower() + mobile_last4)

    if mobile_digits:
        add_candidate(candidates, seen, "Mobile (full)", mobile_digits)
    if mobile_last4:
        add_candidate(candidates, seen, "Mobile (last 4)", mobile_last4)

    print(f"\nLoaded {len(candidates)} password candidate(s).\n")
    return candidates


def is_pdf_attachment(filename: str, payload: bytes) -> bool:
    return filename.lower().endswith(".pdf") or b"%PDF-" in payload[:1024]


def try_decrypt(reader, password: str) -> bool:
    try:
        return bool(reader.decrypt(password))
    except (WrongPasswordError, FileNotDecryptedError):
        return False


def write_unlocked_bytes(reader) -> bytes:
    """Serialize a decrypted PdfReader to unencrypted PDF bytes."""
    try:
        out = io.BytesIO()
        writer = PdfWriter(clone_from=reader)
        writer.write(out)
        return out.getvalue()
    except Exception:
        out = io.BytesIO()
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        writer.write(out)
        return out.getvalue()


def unlock_pdf_bytes(
    pdf_bytes: bytes,
    display_name: str,
    candidates: list[tuple[str, str]],
    prompt_unmatched: bool,
    manual_counter: list[int],
) -> tuple[bytes, str, str | None]:
    """
    Attempt to decrypt PDF bytes using candidate passwords.
    Returns (output_bytes, status, detail_label).
    status: "not_encrypted" | "unlocked" | "still_locked" | "error"
    """
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        if not reader.is_encrypted:
            return pdf_bytes, "not_encrypted", None

        matched_idx = None
        matched_label = None

        for c_idx, (label, pw) in enumerate(candidates):
            if try_decrypt(reader, pw):
                matched_idx = c_idx
                matched_label = label
                break

        if matched_idx is not None:
            winner = candidates.pop(matched_idx)
            candidates.insert(0, winner)
        elif prompt_unmatched:
            while True:
                manual_pw = getpass.getpass(
                    f"  Locked PDF '{display_name}' did not match candidates. "
                    "Enter password (Enter to skip): "
                )
                if not manual_pw:
                    break
                if try_decrypt(reader, manual_pw):
                    matched_label = f"manual #{manual_counter[0]}"
                    manual_counter[0] += 1
                    candidates.insert(0, (matched_label, manual_pw))
                    break
                print("    Did not unlock this PDF. Try again or press Enter to skip.")

        if matched_label is None:
            return pdf_bytes, "still_locked", None

        return write_unlocked_bytes(reader), "unlocked", matched_label

    except DependencyError:
        raise
    except Exception as exc:
        return pdf_bytes, "error", str(exc)


def main():
    if not INPUT_DIR.exists():
        sys.exit(f"Input folder not found: {INPUT_DIR}")

    unlock_enabled = SAVE_ATTACHMENTS and UNLOCK_PDF_ATTACHMENTS
    if unlock_enabled and PdfReader is None:
        sys.exit(
            'Missing pypdf package for PDF unlocking. '
            'Run: python -m pip install "pypdf[crypto]"'
        )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    eml_files = sorted(INPUT_DIR.glob("*.eml"))

    if not eml_files:
        print(f"No .eml files found in '{INPUT_DIR}'.")
        return

    pending_emls = [
        p for p in eml_files
        if not (SKIP_EXISTING and (OUTPUT_DIR / f"{p.stem}.pdf").exists())
    ]
    skipped = len(eml_files) - len(pending_emls)

    if not pending_emls:
        print(
            f"All {len(eml_files)} .eml file(s) already have PDFs in '{OUTPUT_DIR}'. "
            "Set SKIP_EXISTING = False to re-process and unlock attachments."
        )
        return

    print(
        f"Found {len(eml_files)} .eml file(s) "
        f"({len(pending_emls)} to process, {skipped} skipped).\n"
    )

    candidates = build_candidates() if unlock_enabled else []
    manual_counter = [1]

    converted = 0
    failed = 0
    unlocked_pdfs = 0
    still_locked_files: list[str] = []
    failed_pdfs: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context()
        page = context.new_page()

        if not LOAD_EXTERNAL_RESOURCES:
            def block_remote(route):
                if route.request.url.startswith(("http://", "https://")):
                    route.abort()
                else:
                    route.continue_()

            page.route("**/*", block_remote)

        for idx, eml_path in enumerate(pending_emls, start=1):
            pdf_path = OUTPUT_DIR / f"{eml_path.stem}.pdf"

            try:
                raw_bytes = eml_path.read_bytes()
                msg = BytesParser(policy=policy.default).parsebytes(raw_bytes)
                headers, html_body, text_body, cid_map, attachments = extract_email_parts(msg)

                if SAVE_ATTACHMENTS and attachments:
                    att_dir = OUTPUT_DIR / "attachments" / eml_path.stem
                    att_dir.mkdir(parents=True, exist_ok=True)
                    for att_name, att_bytes in attachments:
                        base_target = att_dir / sanitize_filename(att_name)
                        target = base_target
                        counter = 1
                        while target.exists():
                            target = att_dir / f"{base_target.stem}_{counter}{base_target.suffix}"
                            counter += 1

                        if unlock_enabled and is_pdf_attachment(att_name, att_bytes):
                            display_name = f"{eml_path.name} -> {att_name}"
                            out_bytes, status, detail = unlock_pdf_bytes(
                                att_bytes,
                                display_name,
                                candidates,
                                PROMPT_FOR_UNMATCHED,
                                manual_counter,
                            )

                            if status == "unlocked":
                                target.write_bytes(out_bytes)
                                unlocked_pdfs += 1
                                print(f"  [Unlocked PDF via {detail}] {target.name}")
                            elif status == "still_locked":
                                still_locked_files.append(f"{eml_path.stem}/{target.name}")
                                if SAVE_LOCKED_FALLBACK:
                                    target.write_bytes(att_bytes)
                                    print(f"  [Saved still locked] {target.name}")
                                else:
                                    print(f"  [Skipped locked PDF] {target.name}")
                            elif status == "error":
                                failed_pdfs.append(f"{eml_path.stem}/{target.name}: {detail}")
                                if SAVE_LOCKED_FALLBACK:
                                    target.write_bytes(att_bytes)
                                print(f"  [PDF unlock error, saved original] {target.name}: {detail}")
                            else:
                                target.write_bytes(att_bytes)
                        else:
                            target.write_bytes(att_bytes)

                doc_html = build_html_document(
                    headers,
                    html_body,
                    text_body,
                    cid_map,
                    [name for name, _ in attachments],
                )

                page.set_content(doc_html, wait_until="load", timeout=15000)
                page.pdf(
                    path=str(pdf_path),
                    format=PAGE_FORMAT,
                    print_background=True,
                    margin={"top": "12mm", "right": "12mm", "bottom": "12mm", "left": "12mm"},
                )
                converted += 1
                print(f"[{idx}/{len(pending_emls)}] Converted: {pdf_path.name}")

            except DependencyError as exc:
                sys.exit(
                    f"Missing crypto dependency for AES-encrypted PDFs: {exc}\n"
                    'Run: python -m pip install "pypdf[crypto]"'
                )
            except Exception as exc:
                failed += 1
                print(f"[{idx}/{len(pending_emls)}] Failed '{eml_path.name}': {exc}")

        browser.close()

    print(
        f"\nDone. Emails converted: {converted} | Skipped: {skipped} | Failed: {failed} | "
        f"PDF attachments unlocked: {unlocked_pdfs} | Still locked: {len(still_locked_files)} | "
        f"Attachment unlock errors: {len(failed_pdfs)}"
    )
    if still_locked_files:
        print("\nAttachments still locked:")
        for item in still_locked_files:
            print(f"  - {item}")


if __name__ == "__main__":
    main()