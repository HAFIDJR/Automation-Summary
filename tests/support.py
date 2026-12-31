"""Shared test helpers; no real services are contacted."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from summary_service.config import Settings
from summary_service.metrics import build_summary_input
from summary_service.models import TableData


def make_settings(directory: Path, **overrides: str) -> Settings:
    env = {
        "DB_SERVER": "db.example.test",
        "DB_DATABASE": "app",
        "DB_USER": "reader",
        "DB_PASSWORD": "db-secret",
        "DB_TABLE": "dbo.Sales",
        "DB_SELECT_COLUMNS": "name,amount,updated_at",
        "DB_ORDER_BY": "updated_at DESC",
        "DB_ROW_LIMIT": "2",
        "DB_RETRIES": "0",
        "OPENROUTER_API_KEY": "openrouter-secret",
        "SMTP_HOST": "smtp.example.test",
        "SMTP_USERNAME": "sender@example.test",
        "SMTP_PASSWORD": "smtp-secret",
        "SMTP_FROM": "sender@example.test",
        "SMTP_TO": "one@example.test,two@example.test",
        "SMTP_RETRIES": "0",
        "LOG_FILE": str(directory / "service.log"),
        "AI_STATE_FILE": str(directory / "state.json"),
        "DRY_RUN_DIRECTORY": str(directory / "dry-runs"),
    }
    env.update(overrides)
    return Settings.from_env(env)


def sample_input():
    return build_summary_input(
        ("name", "amount"),
        (("A", 10), ("B", 20)),
    )


class FakeDatabase:
    def __init__(
        self, table: TableData | None = None, error: Exception | None = None
    ) -> None:
        self.table = table if table is not None else TableData(("name", "amount"), (("A", 10),))
        self.error = error
        self.calls = 0

    def fetch(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.table


class FakeAI:
    def __init__(
        self, result: Any = "Ringkasan uji", error: Exception | None = None
    ) -> None:
        self.result = result
        self.error = error
        self.calls = 0
        self.inputs = []

    def summarize(self, summary_input):
        self.calls += 1
        self.inputs.append(summary_input)
        if self.error:
            raise self.error
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeSMTPSender:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.messages = []

    def send(self, message):
        if self.error:
            raise self.error
        self.messages.append(message)
