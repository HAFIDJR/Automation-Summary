# Automation Summary

A production-oriented Python service that reads a configurable SQL Server summary table, asks OpenRouter for a short Indonesian business summary, and emails an HTML report every 30 minutes.

## Behavior

- Runs once at startup, then at the next local `:00` and `:30` boundary. Runs are sequential in one scheduler thread, so they cannot overlap. Set `SCHEDULE_TIMEZONE=UTC` for unattended/session-0 Windows tasks.
- Uses a SELECT-only query with explicitly selected columns and a parameterized `TOP (?)` row limit. Optional `DB_START_DATE`/`DB_END_DATE` filters use the configured date column and parameterized values. Empty result sets are logged and skipped without calling AI or SMTP.
- Calculates row count, configured numeric-column totals, and a latest date/timestamp locally in Python. The AI receives those figures and the selected rows as JSON; it is never asked to calculate them. Figures describe the limited snapshot returned by `DB_ROW_LIMIT`, not an unrestricted table aggregate.
- The purchase recap configuration totals only `d_qty`, `d_netto_exc`, `d_netto`, `ret_d_qty`, `ret_d_netto_exc`, `ret_d_netto`, and `t_exped_sd_fee_amt`; return figures remain separate. The BE API and its `dbo.InsertRecapPurchasing` write procedure are not called.
- Reuses the last successful AI summary when the canonical data fingerprint is unchanged. The fingerprint and summary survive restarts.
- Persists every real AI attempt before calling the SDK. The daily counter resets at 00:00 UTC and stops real AI calls at 48 attempts, leaving headroom below the provider's 50-request limit.
- Disables OpenAI SDK automatic retries (`max_retries=0`). Optional manual retries are limited to transient connection/5xx failures; 429, timeout, empty/invalid replies, and the local daily cap are not retried immediately.
- On AI failure, still sends the escaped data table with a short Indonesian notice. Database and SMTP operations have bounded retries and timeouts.
- Logs to console and a rotating UTF-8 file. Log messages contain no passwords, API keys, provider response bodies, or row values.
- `--dry-run` runs once, uses a mocked AI reply, and writes HTML instead of sending. `--dry-run --live-ai` uses the real provider and consumes quota, but does not alter the production summary cache.

## Project layout

```text
summary_service/
  __main__.py       CLI, dotenv loading, signal handling
  config.py         validated environment settings and safe SQL identifiers
  database.py       pyodbc SELECT query and connection/query timeouts
  metrics.py        local totals and other figures
  models.py         table data, AI payload, serialization, fingerprinting
  ai.py             OpenRouter adapter and persistent attempt accounting
  state.py          atomic quota/cache persistence
  emailing.py       escaped HTML and multipart MIME email
  smtp.py           STARTTLS SMTP delivery
  retries.py        bounded retry helper
  service.py        run coordinator and half-hour scheduler
  logging_setup.py  console + RotatingFileHandler
tests/              unittest suite with mocked database, AI, and SMTP
.env.example        all configuration placeholders
requirements.txt    pinned Python 3.14-compatible dependencies
```

## Python 3.14 dependency check

Target Python is **3.14.2**. The pinned releases were checked against PyPI metadata and artifacts:

| Package | Pin | CPython 3.14 evidence |
| --- | --- | --- |
| [pyodbc](https://pypi.org/project/pyodbc/5.5.0/) | `5.5.0` | Publishes `cp314` Windows and other platform wheels. |
| [openai](https://pypi.org/project/openai/3.76.1/) | `3.76.1` | Declares Python 3.14 classifier and `Requires-Python >=3.10`. |
| [python-dotenv](https://pypi.org/project/python-dotenv/1.2.5/) | `1.2.5` | Declares Python 3.14 classifier and `Requires-Python >=3.10`. |

Use 64-bit Python and the matching 64-bit Microsoft ODBC Driver for SQL Server. The service itself is run from the repository root; no package installation of the project is required.

## Windows setup

### 1. Install prerequisites

1. Install **Python 3.14.2 (64-bit)** and ensure `py.exe` is available.
2. Install **Microsoft ODBC Driver 18 for SQL Server (64-bit)**. The default driver name is `ODBC Driver 18 for SQL Server`; change `DB_DRIVER` if your installed name differs.
3. Create a virtual environment and install the exact pins:

   ```powershell
   cd C:\path\to\Automation-Summary
   py -3.14 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
   ```

4. Copy the template and fill in the real values:

   ```powershell
   copy .env.example .env
   notepad .env
   ```

   `.env` is ignored by Git. Restrict its NTFS permissions to the service account and administrators.

### 2. Configure the table and read-only database access

Replace the example values in `.env`:

```dotenv
DB_SERVER=sql-host,1433
DB_DATABASE=QL_MIS_GOES
DB_USER=summary_reader
DB_PASSWORD=your-sql-password
DB_TABLE=dbo.QL_r_recap_purchasing
DB_SELECT_COLUMNS=recap_id,type_h,source_view,h_id,h_type,h_date,h_no,h_tax_no,h_note,h_status,d_id,m_company_id,m_depo_id,m_division_id,m_supp_id,m_item_id,d_qty,d_netto,d_netto_exc,ret_d_qty,ret_d_netto,ret_d_netto_exc,t_exped_sd_fee_amt
DB_ORDER_BY=h_date DESC
DB_ROW_LIMIT=1000
DB_SUM_COLUMNS=d_qty,d_netto_exc,d_netto,ret_d_qty,ret_d_netto_exc,ret_d_netto,t_exped_sd_fee_amt
DB_DATE_COLUMN=h_date
DB_START_DATE=
DB_END_DATE=
```

- `DB_TABLE` must be `schema.table` with simple SQL identifiers. `DB_SELECT_COLUMNS` is a comma-separated list of actual column names; no `*`, expressions, or arbitrary SQL is accepted.
- `DB_ORDER_BY` is optional and uses terms such as `updated_at DESC, id ASC`. Every ordering column must also be selected. Leave it blank if no ordering is needed.
- `DB_ROW_LIMIT` is bounded to 10,000 rows (the recap example uses 1000). The limit is sent as a SQL parameter, not interpolated.
- `DB_SUM_COLUMNS` must be a subset of `DB_SELECT_COLUMNS`; leave it blank to disable numeric totals. `DB_DATE_COLUMN` must also be selected when date filters are used. Date-only start values begin at `00:00:00`, and date-only end values end at `23:59:59`; blank filters mean no date restriction.
- The generated SQL contains only `SELECT`. Create/grant the SQL login a **SELECT-only** permission on the database/table; do not grant `INSERT`, `UPDATE`, `DELETE`, or DDL permissions. For Always On/read-only routing, optionally set `DB_APPLICATION_INTENT=ReadOnly`; leave it blank on servers that do not support that routing mode and rely on the SELECT-only login.
- `DB_ENCRYPT=yes` and `DB_TRUST_SERVER_CERTIFICATE=no` are the secure defaults. Only disable certificate validation for an explicitly controlled test environment.

Configure SMTP with STARTTLS (usually port 587), an app password, sender, and comma/semicolon-separated recipients:

```dotenv
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USERNAME=summary@example.com
SMTP_PASSWORD=your-smtp-app-password
SMTP_FROM=summary@example.com
SMTP_TO=first@example.com,second@example.com
```

All timeouts, retry counts, log paths, AI settings, and state/dry-run paths are documented in `.env.example`.

### 3. Test without sending email

```powershell
python -m summary_service --dry-run
```

This still queries the real database, but uses mocked AI and does not require live AI or SMTP credentials. It writes a new file under `dry_runs/` and prints/logs its path. Dry-run HTML contains real row data, so protect and delete those test files when no longer needed.

To test the real AI path without sending email:

```powershell
python -m summary_service --dry-run --live-ai
```

This consumes persistent AI quota and does not update the production summary cache. Without `--live-ai`, the mocked dry run does not consume quota or change the cache.

Run one real send with:

```powershell
python -m summary_service --once
```

### 4. Run automatically on Windows

The application owns the half-hour schedule; do not add separate 30-minute Task Scheduler triggers that could start duplicate processes.

**Recommended: NSSM Windows service.** Install [NSSM](https://nssm.cc/) separately, then run from an elevated PowerShell:

```powershell
nssm install AutomationSummary "C:\path\to\.venv\Scripts\python.exe" "-m summary_service"
nssm set AutomationSummary AppDirectory "C:\path\to\Automation-Summary"
nssm set AutomationSummary AppStdout "C:\path\to\Automation-Summary\logs\nssm-stdout.log"
nssm set AutomationSummary AppStderr "C:\path\to\Automation-Summary\logs\nssm-stderr.log"
nssm start AutomationSummary
```

Use the same service account that can read `.env`, the state directory, and the log directory. NSSM runs the Python process as a Windows service; configure its restart policy according to your operational requirements.

**Alternative: Task Scheduler.** Create one task with:

- **General:** a descriptive name; run as the service account. Use “Run whether user is logged on or not” only if that account is configured appropriately.
- **Triggers:** one `At log on` or `At startup` trigger to start the long-running application. The application itself schedules subsequent runs.
- **Actions:** start `C:\path\to\.venv\Scripts\python.exe` with arguments `-m summary_service` and **Start in** set to `C:\path\to\Automation-Summary`.
- **Settings:** choose “If running, do not start a new instance.” For a task running in session 0, use `SCHEDULE_TIMEZONE=UTC` so its schedule does not depend on an interactive user's timezone.

### 5. Operations and recovery

- Keep `state/summary-service-state.json` (or the configured `AI_STATE_FILE`) and back it up with the service configuration. It preserves both the UTC daily counter and the last successful summary cache. Do not delete it while the service is running.
- Logs rotate at `LOG_MAX_BYTES` with `LOG_BACKUP_COUNT` backups. The state file contains the cached summary, so apply appropriate NTFS permissions to it as well.
- If a run fails, the continuous process remains alive and tries the next scheduled boundary. `--once`/`--dry-run` return a nonzero status for a failed run; an empty table is a successful skip.
- For DB/ODBC errors, verify the 64-bit driver and SQL login permissions. For SMTP errors, verify STARTTLS, port 587, app password, and certificate trust. For AI errors, inspect only the safe log reason; do not put API keys or row data into logs.

## Tests

The tests use only the standard library and mocked services; they do not need SQL Server, OpenRouter, SMTP, or Python packages installed:

```powershell
python -m unittest discover -s tests -v
```

The suite covers configuration validation, SQL generation/resource cleanup, local figures, quota persistence/reset, retry policy, cache reuse, empty-row skips, HTML escaping, STARTTLS ordering, dry runs, and recovery after failed runs.
