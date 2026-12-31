"""HTML and MIME email construction."""

from __future__ import annotations

import html
import itertools
import os
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path
from typing import Iterable

from .models import TableData, display_value


@dataclass(frozen=True, slots=True)
class EmailContent:
    message: EmailMessage
    html: str
    subject: str
    recipients: tuple[str, ...]


def _with_breaks(value: str) -> str:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    return html.escape(normalized, quote=True).replace("\n", "<br>\n")


def render_html(
    table: TableData, *, summary: str, notice: str, subject: str
) -> str:
    """Render an email body, escaping every dynamic value."""

    header = "".join(
        f'<th scope="col">{html.escape(column, quote=True)}</th>'
        for column in table.columns
    )
    body_rows: list[str] = []
    for row in table.rows:
        if len(row) != len(table.columns):
            raise ValueError("A row does not match the selected column count")
        cells = "".join(
            f"<td>{html.escape(display_value(value), quote=True)}</td>"
            for value in row
        )
        body_rows.append(f"<tr>{cells}</tr>")

    summary_section = ""
    if summary:
        summary_section = (
            '<section class="summary"><h2>Ringkasan</h2><p>'
            + _with_breaks(summary)
            + "</p></section>"
        )
    notice_section = ""
    if notice:
        notice_section = (
            '<p class="notice" role="note">' + _with_breaks(notice) + "</p>"
        )

    return f"""<!doctype html>
<html lang="id">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(subject, quote=True)}</title>
  <style>
    body {{ font-family: Arial, Helvetica, sans-serif; color: #1f2937; margin: 24px; }}
    h1 {{ font-size: 22px; }} h2 {{ font-size: 17px; }}
    .summary {{ margin-bottom: 18px; }}
    .notice {{ padding: 10px; background: #fff7ed; border-left: 4px solid #ea580c; }}
    table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
    th, td {{ border: 1px solid #d1d5db; padding: 7px; text-align: left; vertical-align: top; }}
    th {{ background: #f3f4f6; }}
  </style>
</head>
<body>
  <h1>Ringkasan data</h1>
  {notice_section}
  {summary_section}
  <table>
    <caption>Data tabel (baris hasil query)</caption>
    <thead><tr>{header}</tr></thead>
    <tbody>{''.join(body_rows)}</tbody>
  </table>
</body>
</html>
"""


def _check_header(value: str, name: str) -> None:
    if "\r" in value or "\n" in value:
        raise ValueError(f"{name} contains a newline")


def build_email(
    *,
    table: TableData,
    summary: str,
    notice: str,
    subject: str,
    sender: str,
    recipients: Iterable[str],
    generated_at: datetime,
) -> EmailContent:
    recipient_tuple = tuple(recipients)
    if not recipient_tuple:
        raise ValueError("At least one recipient is required")
    _check_header(subject, "subject")
    _check_header(sender, "sender")
    for recipient in recipient_tuple:
        _check_header(recipient, "recipient")
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=timezone.utc)

    rendered = render_html(table, summary=summary, notice=notice, subject=subject)
    message = EmailMessage(policy=policy.SMTP)
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = ", ".join(recipient_tuple)
    message["Date"] = format_datetime(generated_at.astimezone(timezone.utc))
    message["Message-ID"] = make_msgid("summary-service")

    plain_parts: list[str] = []
    if summary:
        plain_parts.append(summary)
    if notice:
        plain_parts.append(notice)
    plain_parts.append("Tabel data tersedia pada versi HTML email ini.")
    message.set_content("\n\n".join(plain_parts), subtype="plain", charset="utf-8")
    message.add_alternative(rendered, subtype="html", charset="utf-8")
    return EmailContent(
        message=message,
        html=rendered,
        subject=subject,
        recipients=recipient_tuple,
    )


def save_dry_run_html(
    content: EmailContent, directory: str | Path, generated_at: datetime
) -> Path:
    """Write a new HTML artifact without overwriting an earlier dry run."""

    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=timezone.utc)
    directory_path = Path(directory)
    directory_path.mkdir(parents=True, exist_ok=True)
    stamp = generated_at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for sequence in itertools.count():
        suffix = "" if sequence == 0 else f"-{sequence}"
        path = directory_path / f"{stamp}-dry-run{suffix}.html"
        try:
            descriptor = os.open(
                path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(content.html)
            return path
        except FileExistsError:
            continue
        except Exception:
            with suppress(OSError):
                path.unlink()
            raise
    raise RuntimeError("unreachable dry-run state")  # pragma: no cover
