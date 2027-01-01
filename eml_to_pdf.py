import base64
import html
import re
import sys
from email import policy
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import unquote

from playwright.sync_api import sync_playwright

# ================= CONFIGURATION =================
INPUT_DIR = Path(r"G:\GmailDownloads")
OUTPUT_DIR = Path(r"G:\GmailDownloads\PDFs")

# Skip .eml files that already have a matching .pdf in OUTPUT_DIR
SKIP_EXISTING = True

# False = faster & safer (blocks remote images and tracking pixels)
# True  = loads external images/logos over HTTP/HTTPS
LOAD_EXTERNAL_RESOURCES = False

# Set True to also save email attachments into OUTPUT_DIR\attachments\<email_name>\
SAVE_ATTACHMENTS = False

# Page size: "A4" or "Letter"
PAGE_FORMAT = "A4"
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


def main():
    if not INPUT_DIR.exists():
        sys.exit(f"Input folder not found: {INPUT_DIR}")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    eml_files = sorted(INPUT_DIR.glob("*.eml"))

    if not eml_files:
        print(f"No .eml files found in '{INPUT_DIR}'.")
        return

    print(f"Found {len(eml_files)} .eml file(s) in '{INPUT_DIR}'.")
    converted = 0
    skipped = 0
    failed = 0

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

        for idx, eml_path in enumerate(eml_files, start=1):
            pdf_path = OUTPUT_DIR / f"{eml_path.stem}.pdf"
            if SKIP_EXISTING and pdf_path.exists():
                skipped += 1
                continue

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
                print(f"[{idx}/{len(eml_files)}] Converted: {pdf_path.name}")

            except Exception as exc:
                failed += 1
                print(f"[{idx}/{len(eml_files)}] Failed '{eml_path.name}': {exc}")

        browser.close()

    print(
        f"\nDone. Converted: {converted} | "
        f"Skipped (already existed): {skipped} | Failed: {failed}"
    )


if __name__ == "__main__":
    main()