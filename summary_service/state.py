"""Persistent AI quota and last-successful-summary state.

The quota is claimed and written before an SDK call. A failed call therefore
still consumes one of the 48 daily attempts. State is reloaded while holding
an OS file lock, and replaced atomically so restarts and multiple processes
cannot observe partially written JSON or spend the same reservation twice.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Iterator


DAILY_AI_ATTEMPT_LIMIT = 48
_STATE_VERSION = 1


class StateError(RuntimeError):
    """Persistent state is unavailable; AI must fail closed."""


@dataclass(frozen=True, slots=True)
class _State:
    usage_date: str
    usage_count: int
    summary_fingerprint: str | None = None
    summary: str | None = None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class StateStore:
    """Thread- and process-safe state for the configured state file.

    A corrupt, missing-after-use, or unwritable state file disables AI rather
    than risking an uncounted request. Mocked dry runs do not use this store.
    """

    def __init__(
        self,
        path: str | Path,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.path = Path(path)
        self._clock = clock or _utc_now
        self._lock = threading.RLock()
        self._broken = False
        self._state_exists = False
        self._state = self._load()

    @property
    def unhealthy(self) -> bool:
        return self._broken

    @property
    def usage_count(self) -> int:
        with self._lock:
            return self._state.usage_count

    def _today(self) -> str:
        now = self._clock()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc).date().isoformat()

    def _default_state(self) -> _State:
        return _State(usage_date=self._today(), usage_count=0)

    def _read_state(self) -> _State:
        with self.path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
        if not isinstance(raw, dict) or raw.get("version") != _STATE_VERSION:
            raise ValueError("unsupported state")
        usage = raw["ai_usage"]
        if not isinstance(usage, dict):
            raise ValueError("invalid usage")
        usage_date = usage["date"]
        usage_count = usage["count"]
        if not isinstance(usage_date, str):
            raise ValueError("invalid usage date")
        date.fromisoformat(usage_date)
        if type(usage_count) is not int or usage_count < 0:
            raise ValueError("invalid usage count")
        cache = raw.get("summary_cache") or {}
        if not isinstance(cache, dict):
            raise ValueError("invalid cache")
        fingerprint = cache.get("fingerprint")
        summary = cache.get("summary")
        if fingerprint is not None and (
            not isinstance(fingerprint, str) or not fingerprint
        ):
            raise ValueError("invalid fingerprint")
        if summary is not None and not isinstance(summary, str):
            raise ValueError("invalid summary")
        if fingerprint is not None and not summary:
            raise ValueError("empty cached summary")
        if (fingerprint is None) != (summary is None):
            raise ValueError("incomplete cache")
        return _State(
            usage_date=usage_date,
            usage_count=usage_count,
            summary_fingerprint=fingerprint,
            summary=summary,
        )

    def _load(self) -> _State:
        try:
            if not self.path.exists():
                self._state_exists = False
                return self._default_state()
            self._state_exists = True
            return self._read_state()
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            # Fail closed: resetting a damaged quota file could exceed the
            # provider limit after a restart.
            self._broken = True
            self._state_exists = True
            return self._default_state()

    def _refresh(self) -> None:
        """Reload the latest state while the interprocess lock is held."""

        try:
            if not self.path.exists():
                if self._state_exists:
                    self._broken = True
                    raise StateError("state file disappeared")
                self._state = self._default_state()
                return
            self._state_exists = True
            self._state = self._read_state()
        except StateError:
            raise
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            self._broken = True
            raise StateError("could not read state") from exc

    def _ensure_healthy(self) -> None:
        if self._broken:
            raise StateError("persistent state is unavailable")

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        """Lock a sidecar file using the standard library on Windows/POSIX."""

        lock_path = self.path.with_name(self.path.name + ".lock")
        handle = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = lock_path.open("a+b")
            if os.name == "nt":
                import msvcrt as lock_module

                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                lock_module.locking(handle.fileno(), lock_module.LK_LOCK, 1)
            else:
                import fcntl as lock_module

                lock_module.flock(handle.fileno(), lock_module.LOCK_EX)
        except Exception as exc:
            if handle is not None:
                with suppress(OSError):
                    handle.close()
            self._broken = True
            raise StateError("could not lock state") from exc

        try:
            yield
        finally:
            try:
                if os.name == "nt":
                    handle.seek(0)
                    lock_module.locking(
                        handle.fileno(), lock_module.LK_UNLCK, 1
                    )
                else:
                    lock_module.flock(handle.fileno(), lock_module.LOCK_UN)
            except Exception:
                self._broken = True
            finally:
                with suppress(OSError):
                    handle.close()

    @contextmanager
    def _operation(self) -> Iterator[None]:
        with self._lock:
            self._ensure_healthy()
            with self._file_lock():
                self._refresh()
                yield

    def _write(self, state: _State) -> None:
        temporary_path: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": _STATE_VERSION,
                "ai_usage": {
                    "date": state.usage_date,
                    "count": state.usage_count,
                },
                "summary_cache": {
                    "fingerprint": state.summary_fingerprint,
                    "summary": state.summary,
                },
            }
            descriptor, temporary_path = tempfile.mkstemp(
                prefix=self.path.name + ".",
                suffix=".tmp",
                dir=self.path.parent,
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            if os.name != "nt":
                os.chmod(temporary_path, 0o600)
            os.replace(temporary_path, self.path)
            self._state_exists = True
            temporary_path = None
        except (OSError, TypeError, ValueError) as exc:
            self._broken = True
            if temporary_path is not None:
                with suppress(OSError):
                    os.unlink(temporary_path)
            raise StateError("could not persist state") from exc

    def claim_attempt(self) -> bool:
        """Reserve one AI attempt, returning False at the daily 48 cap."""

        with self._operation():
            today = self._today()
            state = self._state
            if state.usage_date != today:
                state = replace(state, usage_date=today, usage_count=0)
            if state.usage_count >= DAILY_AI_ATTEMPT_LIMIT:
                self._state = state
                return False
            updated = replace(state, usage_count=state.usage_count + 1)
            self._write(updated)
            self._state = updated
            return True

    def cached_summary(self, fingerprint: str) -> str | None:
        with self._operation():
            if (
                self._state.summary_fingerprint == fingerprint
                and self._state.summary
            ):
                return self._state.summary
            return None

    def save_summary(self, fingerprint: str, summary: str) -> None:
        if not fingerprint or not summary.strip():
            raise ValueError("a non-empty fingerprint and summary are required")
        with self._operation():
            updated = replace(
                self._state,
                summary_fingerprint=fingerprint,
                summary=summary.strip(),
            )
            self._write(updated)
            self._state = updated
