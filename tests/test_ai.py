from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from summary_service.ai import AIClient, AIError, SYSTEM_PROMPT
from summary_service.config import AISettings
from summary_service.state import DAILY_AI_ATTEMPT_LIMIT, StateStore

from tests.support import sample_input


class FakeAPIError(Exception):
    def __init__(self, status_code: int):
        self.status_code = status_code
        super().__init__("provider failure")


def response(content):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
    )


class FakeCompletions:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeClient:
    def __init__(self, outcomes):
        self.chat = SimpleNamespace(completions=FakeCompletions(outcomes))


class AITests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.state = StateStore(Path(self.temporary.name) / "state.json")

    def tearDown(self):
        self.temporary.cleanup()

    def make_client(self, outcomes, *, retries=0):
        settings = AISettings(
            api_key="key",
            retries=retries,
            retry_backoff_seconds=0,
        )
        fake = FakeClient(outcomes)
        return AIClient(settings, self.state, client=fake), fake

    def test_success_counts_attempt_and_sends_prompt_and_figures(self):
        client, fake = self.make_client([response("Ringkasan uji")])
        result = client.summarize(sample_input())
        self.assertEqual(result, "Ringkasan uji")
        self.assertEqual(self.state.usage_count, 1)
        kwargs = fake.chat.completions.calls[0]
        self.assertEqual(kwargs["messages"][0]["content"], SYSTEM_PROMPT)
        payload_text = kwargs["messages"][1]["content"].split("\n", 1)[1]
        payload = json.loads(payload_text)
        self.assertEqual(payload["figures"]["row_count"], 2)
        self.assertEqual(payload["figures"]["numeric_totals"]["amount"], "30")

    def test_sdk_retries_are_disabled_in_constructor(self):
        fake = FakeClient([response("OK")])
        captured = {}

        def factory(**kwargs):
            captured.update(kwargs)
            return fake

        module = types.ModuleType("openai")
        module.OpenAI = factory
        settings = AISettings(api_key="key", timeout_seconds=12.5)
        with patch.dict(sys.modules, {"openai": module}):
            client = AIClient(settings, self.state)
            self.assertEqual(client.summarize(sample_input()), "OK")
        self.assertEqual(captured["max_retries"], 0)
        self.assertEqual(captured["timeout"], 12.5)
        self.assertEqual(captured["base_url"], "https://openrouter.ai/api/v1")

    def test_429_is_counted_and_not_retried(self):
        client, fake = self.make_client(
            [FakeAPIError(429), response("should not be used")], retries=2
        )
        with self.assertRaises(AIError) as raised:
            client.summarize(sample_input())
        self.assertEqual(raised.exception.reason, "provider_rate_limit")
        self.assertEqual(len(fake.chat.completions.calls), 1)
        self.assertEqual(self.state.usage_count, 1)

    def test_timeout_is_not_retried(self):
        client, fake = self.make_client([TimeoutError("timeout")])
        with self.assertRaises(AIError) as raised:
            client.summarize(sample_input())
        self.assertEqual(raised.exception.reason, "timeout")
        self.assertEqual(len(fake.chat.completions.calls), 1)

    def test_empty_reply_is_not_retried(self):
        client, fake = self.make_client([response("  ")])
        with self.assertRaises(AIError) as raised:
            client.summarize(sample_input())
        self.assertEqual(raised.exception.reason, "empty_reply")
        self.assertEqual(len(fake.chat.completions.calls), 1)

    def test_retryable_500_counts_every_attempt(self):
        sleeps = []
        settings = AISettings(api_key="key", retries=1, retry_backoff_seconds=2)
        fake = FakeClient([FakeAPIError(500), response("Recovered")])
        client = AIClient(settings, self.state, client=fake, sleep=sleeps.append)
        self.assertEqual(client.summarize(sample_input()), "Recovered")
        self.assertEqual(len(fake.chat.completions.calls), 2)
        self.assertEqual(self.state.usage_count, 2)
        self.assertEqual(sleeps, [2])

    def test_local_limit_prevents_sdk_call(self):
        for _ in range(DAILY_AI_ATTEMPT_LIMIT):
            self.assertTrue(self.state.claim_attempt())
        client, fake = self.make_client([response("should not be used")])
        with self.assertRaises(AIError) as raised:
            client.summarize(sample_input())
        self.assertEqual(raised.exception.reason, "request_limit")
        self.assertEqual(len(fake.chat.completions.calls), 0)
        self.assertEqual(self.state.usage_count, DAILY_AI_ATTEMPT_LIMIT)


if __name__ == "__main__":
    unittest.main()
