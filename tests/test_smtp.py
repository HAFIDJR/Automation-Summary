from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from summary_service.retries import retry_operation
from summary_service.smtp import SMTPSender, SMTPDeliveryError

from tests.support import make_settings


class FakeSMTP:
    def __init__(self, refused=None):
        self.refused = refused or {}
        self.events = []
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.closed = True

    def ehlo(self):
        self.events.append("ehlo")

    def starttls(self, *, context):
        self.events.append("starttls")

    def login(self, *args):
        self.events.append("login")

    def send_message(self, message):
        self.events.append("send")
        return self.refused


class SMTPSenderTests(unittest.TestCase):
    def test_starttls_login_and_send_order(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = make_settings(
                Path(directory), SMTP_TIMEOUT_SECONDS="12.5"
            )
            fake = FakeSMTP()
            captured = {}

            def factory(host, port, *, timeout):
                captured.update(host=host, port=port, timeout=timeout)
                return fake

            sender = SMTPSender(
                settings.smtp,
                smtp_factory=factory,
                ssl_context_factory=lambda: object(),
            )
            sender.send(object())
            self.assertEqual(
                fake.events, ["ehlo", "starttls", "ehlo", "login", "send"]
            )
            self.assertTrue(fake.closed)
            self.assertEqual(captured["timeout"], 12.5)

    def test_refused_recipients_are_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = make_settings(Path(directory))
            fake = FakeSMTP(refused={"to@example.test": (550, "no")})
            sender = SMTPSender(
                settings.smtp,
                smtp_factory=lambda *args, **kwargs: fake,
                ssl_context_factory=lambda: object(),
            )
            with self.assertRaises(SMTPDeliveryError):
                sender.send(object())

    def test_bounded_retry_helper(self):
        calls = []
        retries = []

        def operation():
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError("temporary")
            return "ok"

        result = retry_operation(
            operation,
            retries=2,
            backoff_seconds=0,
            on_retry=lambda attempt, exc: retries.append(attempt),
        )
        self.assertEqual(result, "ok")
        self.assertEqual(len(calls), 3)
        self.assertEqual(retries, [1, 2])


if __name__ == "__main__":
    unittest.main()
