"""SMTP delivery with mandatory STARTTLS and socket timeouts."""

from __future__ import annotations

import smtplib
import ssl
from typing import Any, Callable

from .config import SMTPSettings


class SMTPDeliveryError(RuntimeError):
    """A safe delivery error without recipient or credential details."""


class SMTPSender:
    def __init__(
        self,
        settings: SMTPSettings,
        *,
        smtp_factory: Callable[..., Any] | None = None,
        ssl_context_factory: Callable[[], ssl.SSLContext] | None = None,
    ) -> None:
        self.settings = settings
        self._smtp_factory = smtp_factory or smtplib.SMTP
        self._ssl_context_factory = ssl_context_factory or ssl.create_default_context

    def send(self, message: Any) -> None:
        # STARTTLS is mandatory; credentials are never sent before it succeeds.
        with self._smtp_factory(
            self.settings.host,
            self.settings.port,
            timeout=self.settings.timeout_seconds,
        ) as smtp:
            smtp.ehlo()
            smtp.starttls(context=self._ssl_context_factory())
            smtp.ehlo()
            if self.settings.username:
                smtp.login(self.settings.username, self.settings.password)
            refused = smtp.send_message(message)
            if refused:
                raise SMTPDeliveryError("recipient refusal")
