"""Environment configuration and validation.

No secret value is included in a validation error or in a dataclass repr.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Mapping


class ConfigError(ValueError):
    """A safe, user-facing configuration error."""


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_OPENROUTER_URL = "https://openrouter.ai/api/v1"
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _value(
    env: Mapping[str, str], key: str, default: str | None = None, *, required: bool = False
) -> str:
    raw = env.get(key, default)
    if raw is None:
        raise ConfigError(f"{key} is required")
    result = raw.strip()
    if required and not result:
        raise ConfigError(f"{key} is required")
    return result


def _path(env: Mapping[str, str], key: str, default: str) -> Path:
    raw = _value(env, key, default)
    if not raw:
        raise ConfigError(f"{key} must not be empty")
    return Path(raw)


def _raw_value(
    env: Mapping[str, str], key: str, default: str = "", *, required: bool = False
) -> str:
    raw = env.get(key, default)
    if raw is None or (required and raw == ""):
        raise ConfigError(f"{key} is required")
    # Passwords and API keys are intentionally not stripped: whitespace can be
    # part of a secret and must be passed through unchanged.
    return raw


def _integer(
    env: Mapping[str, str],
    key: str,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    raw = _value(env, key, str(default))
    try:
        result = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be an integer") from exc
    if not minimum <= result <= maximum:
        raise ConfigError(f"{key} must be between {minimum} and {maximum}")
    return result


def _number(
    env: Mapping[str, str],
    key: str,
    default: float,
    *,
    minimum: float,
    maximum: float,
) -> float:
    raw = _value(env, key, str(default))
    try:
        result = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be a number") from exc
    if not minimum <= result <= maximum:
        raise ConfigError(f"{key} must be between {minimum} and {maximum}")
    return result


def _date_filter(env: Mapping[str, str], key: str, *, end: bool = False) -> str:
    """Normalize an optional ISO date/datetime for a parameterized SQL filter."""

    raw = _value(env, key, "")
    if not raw:
        return ""
    try:
        if _DATE_ONLY.fullmatch(raw):
            parsed = datetime.strptime(raw, "%Y-%m-%d")
            if end:
                return parsed.strftime("%Y-%m-%d 23:59:59")
            return parsed.strftime("%Y-%m-%d 00:00:00")
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be an ISO date or datetime") from exc
    if parsed.tzinfo is not None:
        raise ConfigError(f"{key} must not include a timezone")
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def _boolean(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = _value(env, key, "true" if default else "false").lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{key} must be true or false")


def _identifier(value: str, key: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise ConfigError(f"{key} contains an invalid SQL identifier")
    return value


def _identifiers(value: str, key: str) -> tuple[str, ...]:
    parts = tuple(part.strip() for part in value.split(","))
    if not parts or any(not part for part in parts):
        raise ConfigError(f"{key} must be a comma-separated list")
    return tuple(_identifier(part, key) for part in parts)


def _address(value: str, key: str) -> str:
    if (
        not value
        or value.count("@") != 1
        or any(char in value for char in "\r\n")
        or any(char.isspace() for char in value)
    ):
        raise ConfigError(f"{key} contains an invalid email address")
    local, domain = value.rsplit("@", 1)
    if not local or not domain or domain.startswith(".") or domain.endswith("."):
        raise ConfigError(f"{key} contains an invalid email address")
    return value


def _addresses(value: str, key: str) -> tuple[str, ...]:
    parts = tuple(part.strip() for part in re.split(r"[,;]", value) if part.strip())
    if not parts:
        return ()
    return tuple(_address(part, key) for part in parts)


def _odbc_value(value: str) -> str:
    # Bracing protects semicolons and closing braces in connection-string
    # values. The value is never logged.
    return "{" + value.replace("}", "}}") + "}"


@dataclass(frozen=True, slots=True)
class DatabaseSettings:
    driver: str
    server: str
    database: str
    username: str
    password: str = field(repr=False)
    table_schema: str
    table_name: str
    select_columns: tuple[str, ...]
    order_by: tuple[tuple[str, str], ...] = ()
    row_limit: int = 100
    connect_timeout_seconds: int = 5
    query_timeout_seconds: int = 30
    encrypt: bool = True
    trust_server_certificate: bool = False
    application_intent: str = ""
    retries: int = 2
    retry_backoff_seconds: float = 1.0
    sum_columns: tuple[str, ...] = ()
    date_column: str = ""
    start_date: str = ""
    end_date: str = ""

    @property
    def full_table_name(self) -> str:
        return f"{self.table_schema}.{self.table_name}"

    def connection_string(self) -> str:
        parts = [
            f"DRIVER={_odbc_value(self.driver)}",
            f"SERVER={_odbc_value(self.server)}",
            f"DATABASE={_odbc_value(self.database)}",
            f"UID={_odbc_value(self.username)}",
            f"PWD={_odbc_value(self.password)}",
            f"Encrypt={'yes' if self.encrypt else 'no'}",
            f"TrustServerCertificate={'yes' if self.trust_server_certificate else 'no'}",
        ]
        if self.application_intent:
            parts.append(f"ApplicationIntent={self.application_intent}")
        return ";".join(parts) + ";"


@dataclass(frozen=True, slots=True)
class AISettings:
    api_key: str = field(default="", repr=False)
    model: str = "openrouter/free"
    base_url: str = _OPENROUTER_URL
    timeout_seconds: float = 30.0
    retries: int = 0
    retry_backoff_seconds: float = 1.0
    state_file: Path = Path("state/summary-service-state.json")


@dataclass(frozen=True, slots=True)
class SMTPSettings:
    host: str = ""
    port: int = 587
    username: str = ""
    password: str = field(default="", repr=False)
    from_address: str = ""
    recipients: tuple[str, ...] = ()
    timeout_seconds: float = 15.0
    retries: int = 2
    retry_backoff_seconds: float = 1.0


@dataclass(frozen=True, slots=True)
class LoggingSettings:
    level: str = "INFO"
    file: Path = Path("logs/summary-service.log")
    max_bytes: int = 1_048_576
    backup_count: int = 3


@dataclass(frozen=True, slots=True)
class Settings:
    database: DatabaseSettings
    ai: AISettings
    smtp: SMTPSettings
    logging: LoggingSettings
    schedule_timezone: str = "Local"
    dry_run_directory: Path = Path("dry_runs")

    def validate(self, *, send: bool, live_ai: bool) -> None:
        """Validate settings needed for the selected operating mode."""

        if live_ai and not self.ai.api_key.strip():
            raise ConfigError("OPENROUTER_API_KEY is required for live AI")
        if send:
            if not self.smtp.host:
                raise ConfigError("SMTP_HOST is required when sending email")
            if not self.smtp.from_address:
                raise ConfigError("SMTP_FROM is required when sending email")
            if not self.smtp.recipients:
                raise ConfigError("SMTP_TO is required when sending email")
            if not self.smtp.username.strip() or not self.smtp.password.strip():
                raise ConfigError(
                    "SMTP_USERNAME and SMTP_PASSWORD are required when sending email"
                )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env

        driver = _value(
            env, "DB_DRIVER", "ODBC Driver 18 for SQL Server", required=True
        )
        server = _value(env, "DB_SERVER", required=True)
        database_name = _value(env, "DB_DATABASE", required=True)
        username = _value(env, "DB_USER", required=True)
        password = _raw_value(env, "DB_PASSWORD", required=True)

        table = _value(env, "DB_TABLE", required=True)
        table_parts = table.split(".")
        if len(table_parts) != 2:
            raise ConfigError("DB_TABLE must use the form schema.table")
        table_schema = _identifier(table_parts[0], "DB_TABLE")
        table_name = _identifier(table_parts[1], "DB_TABLE")
        select_columns = _identifiers(
            _value(env, "DB_SELECT_COLUMNS", required=True), "DB_SELECT_COLUMNS"
        )
        if len(set(select_columns)) != len(select_columns):
            raise ConfigError("DB_SELECT_COLUMNS must not contain duplicates")

        order_by: list[tuple[str, str]] = []
        order_raw = _value(env, "DB_ORDER_BY", "")
        if order_raw:
            seen_order_columns: set[str] = set()
            for term in order_raw.split(","):
                pieces = term.strip().split()
                if len(pieces) == 1:
                    column, direction = pieces[0], "ASC"
                elif len(pieces) == 2 and pieces[1].upper() in {"ASC", "DESC"}:
                    column, direction = pieces[0], pieces[1].upper()
                else:
                    raise ConfigError(
                        "DB_ORDER_BY must contain column [ASC|DESC] terms"
                    )
                column = _identifier(column, "DB_ORDER_BY")
                if column not in select_columns:
                    raise ConfigError(
                        "DB_ORDER_BY columns must also be in DB_SELECT_COLUMNS"
                    )
                if column in seen_order_columns:
                    raise ConfigError("DB_ORDER_BY must not contain duplicates")
                seen_order_columns.add(column)
                order_by.append((column, direction))

        application_intent_raw = _value(env, "DB_APPLICATION_INTENT", "")
        application_intent = ""
        if application_intent_raw:
            if application_intent_raw.lower() != "readonly":
                raise ConfigError("DB_APPLICATION_INTENT may only be ReadOnly")
            application_intent = "ReadOnly"

        sum_raw = _value(env, "DB_SUM_COLUMNS", "")
        sum_columns = _identifiers(sum_raw, "DB_SUM_COLUMNS") if sum_raw else ()
        if len(set(sum_columns)) != len(sum_columns):
            raise ConfigError("DB_SUM_COLUMNS must not contain duplicates")
        if any(column not in select_columns for column in sum_columns):
            raise ConfigError("DB_SUM_COLUMNS columns must also be in DB_SELECT_COLUMNS")

        date_column = _value(env, "DB_DATE_COLUMN", "")
        if date_column:
            date_column = _identifier(date_column, "DB_DATE_COLUMN")
            if date_column not in select_columns:
                raise ConfigError(
                    "DB_DATE_COLUMN must also be in DB_SELECT_COLUMNS"
                )
        start_date = _date_filter(env, "DB_START_DATE")
        end_date = _date_filter(env, "DB_END_DATE", end=True)
        if (start_date or end_date) and not date_column:
            raise ConfigError(
                "DB_DATE_COLUMN is required when DB_START_DATE or DB_END_DATE is set"
            )
        if start_date and end_date and start_date > end_date:
            raise ConfigError("DB_START_DATE must not be after DB_END_DATE")

        db_settings = DatabaseSettings(
            driver=driver,
            server=server,
            database=database_name,
            username=username,
            password=password,
            table_schema=table_schema,
            table_name=table_name,
            select_columns=select_columns,
            order_by=tuple(order_by),
            row_limit=_integer(
                env, "DB_ROW_LIMIT", 100, minimum=1, maximum=10_000
            ),
            connect_timeout_seconds=_integer(
                env, "DB_CONNECT_TIMEOUT_SECONDS", 5, minimum=1, maximum=300
            ),
            query_timeout_seconds=_integer(
                env, "DB_QUERY_TIMEOUT_SECONDS", 30, minimum=1, maximum=3600
            ),
            encrypt=_boolean(env, "DB_ENCRYPT", True),
            trust_server_certificate=_boolean(
                env, "DB_TRUST_SERVER_CERTIFICATE", False
            ),
            application_intent=application_intent,
            sum_columns=sum_columns,
            date_column=date_column,
            start_date=start_date,
            end_date=end_date,
            retries=_integer(env, "DB_RETRIES", 2, minimum=0, maximum=5),
            retry_backoff_seconds=_number(
                env,
                "DB_RETRY_BACKOFF_SECONDS",
                1.0,
                minimum=0,
                maximum=60,
            ),
        )

        base_url = _value(env, "OPENROUTER_BASE_URL", _OPENROUTER_URL).rstrip("/")
        if base_url != _OPENROUTER_URL:
            raise ConfigError("OPENROUTER_BASE_URL must be the OpenRouter API URL")
        model = _value(env, "OPENROUTER_MODEL", "openrouter/free")
        if not model or any(char in model for char in "\r\n"):
            raise ConfigError("OPENROUTER_MODEL is invalid")
        ai_settings = AISettings(
            api_key=_raw_value(env, "OPENROUTER_API_KEY"),
            model=model,
            base_url=base_url,
            timeout_seconds=_number(
                env, "AI_TIMEOUT_SECONDS", 30.0, minimum=0.1, maximum=300
            ),
            retries=_integer(env, "AI_RETRIES", 0, minimum=0, maximum=3),
            retry_backoff_seconds=_number(
                env, "AI_RETRY_BACKOFF_SECONDS", 1.0, minimum=0, maximum=60
            ),
            state_file=_path(env, "AI_STATE_FILE", "state/summary-service-state.json"),
        )

        smtp_username = _value(env, "SMTP_USERNAME", "")
        smtp_password = _raw_value(env, "SMTP_PASSWORD")
        if bool(smtp_username) != bool(smtp_password):
            raise ConfigError("SMTP_USERNAME and SMTP_PASSWORD must be supplied together")
        smtp_settings = SMTPSettings(
            host=_value(env, "SMTP_HOST", ""),
            port=_integer(env, "SMTP_PORT", 587, minimum=1, maximum=65535),
            username=smtp_username,
            password=smtp_password,
            from_address=_value(env, "SMTP_FROM", ""),
            recipients=_addresses(_value(env, "SMTP_TO", ""), "SMTP_TO"),
            timeout_seconds=_number(
                env, "SMTP_TIMEOUT_SECONDS", 15.0, minimum=0.1, maximum=300
            ),
            retries=_integer(env, "SMTP_RETRIES", 2, minimum=0, maximum=5),
            retry_backoff_seconds=_number(
                env, "SMTP_RETRY_BACKOFF_SECONDS", 1.0, minimum=0, maximum=60
            ),
        )
        if smtp_settings.from_address:
            _address(smtp_settings.from_address, "SMTP_FROM")

        level = _value(env, "LOG_LEVEL", "INFO").upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ConfigError("LOG_LEVEL is invalid")
        logging_settings = LoggingSettings(
            level=level,
            file=_path(env, "LOG_FILE", "logs/summary-service.log"),
            max_bytes=_integer(
                env, "LOG_MAX_BYTES", 1_048_576, minimum=1024, maximum=100_000_000
            ),
            backup_count=_integer(
                env, "LOG_BACKUP_COUNT", 3, minimum=1, maximum=20
            ),
        )

        timezone_name = _value(env, "SCHEDULE_TIMEZONE", "Local")
        if timezone_name.lower() == "local":
            timezone_name = "Local"
        elif timezone_name.upper() == "UTC":
            timezone_name = "UTC"
        else:
            raise ConfigError("SCHEDULE_TIMEZONE must be Local or UTC")

        return cls(
            database=db_settings,
            ai=ai_settings,
            smtp=smtp_settings,
            logging=logging_settings,
            schedule_timezone=timezone_name,
            dry_run_directory=_path(env, "DRY_RUN_DIRECTORY", "dry_runs"),
        )
