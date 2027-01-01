# PWMS command reference

Every command you can run for the Personal Wealth Monitoring System, taken from the code on this branch.

- **[Part 1 – Command list](#part-1--command-list)** has every command with a one-line description.
- **[Part 2 – Detailed overview](#part-2--detailed-overview)** explains what each command does, its options, what it reads and writes, and what to watch out for.

## Conventions

- **Backend commands** run from `backend/` with the virtual environment active:

  ```powershell
  # Windows PowerShell
  cd backend
  .\venv\Scripts\Activate.ps1
  ```

  ```bash
  # macOS / Linux
  cd backend
  source venv/bin/activate
  ```

- **Frontend commands** run from `frontend/`.
- **PowerShell scripts** run from the repository root.
- `<id>`, `<path>` and similar values are placeholders. [Finding IDs](#finding-ids) shows how to look them up.
- `python manage.py help` lists every installed command. `python manage.py <command> --help` shows a command's options.
- Unless a section says otherwise, a command writes to the database configured in `backend/.env` (SQLite `backend/db.sqlite3` by default).

---

## Part 1 – Command list

### 1.1 Installation and first-time setup

| Command | What it does |
| --- | --- |
| `git clone https://github.com/avviiiral/Personal_Wealth_Monitoring_System.git` | Downloads the repository |
| `python -m venv venv` | Creates the backend virtual environment (`python3` on macOS/Linux) |
| `.\venv\Scripts\Activate.ps1` / `source venv/bin/activate` | Activates the virtual environment |
| `python -m pip install --upgrade pip` | Updates pip inside the virtual environment |
| `python -m pip install -r requirements.txt` | Installs the pinned backend packages |
| `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"` | Prints a new `SECRET_KEY` |
| `python manage.py migrate` | Creates or updates the database schema |
| `python manage.py createsuperuser` | Creates the first account (it becomes System Owner) |
| `python manage.py check` | Validates the Django project configuration |
| `npm ci` | Installs the exact frontend packages from `package-lock.json` |
| `npm install` | Installs frontend packages and may update `package-lock.json` |

### 1.2 Running the application

| Command | What it does |
| --- | --- |
| `python manage.py runserver` | Starts the Django development server on `127.0.0.1:8000` and the background schedulers |
| `npm start` | Starts the Angular dev server on `localhost:4200` and proxies `/api` to port 8000 |
| `npm start -- --port 4300` | Starts the Angular dev server on another port |
| `python -m waitress --host=127.0.0.1 --port=8000 config.wsgi:application` | Serves the backend with Waitress (WSGI) |
| `python -m uvicorn config.asgi:application --host 127.0.0.1 --port 8000` | Serves the backend with Uvicorn (ASGI) |
| `npm run build` | Builds the production frontend into `frontend/dist/frontend/browser/` |
| `npm run watch` | Rebuilds the frontend in development mode on every change |
| `python manage.py collectstatic` | Copies Django admin static files into `backend/staticfiles/` |

### 1.3 Database and Django maintenance

| Command | What it does |
| --- | --- |
| `python manage.py showmigrations` | Lists applied and pending migrations |
| `python manage.py makemigrations --check --dry-run` | Fails if models and migrations disagree (CI check) |
| `python manage.py check --deploy` | Lists production security warnings for the current `.env` |
| `python manage.py changepassword <username>` | Resets a user's password |
| `python manage.py shell` | Opens a Python shell with Django loaded |
| `python manage.py dbshell` | Opens the database's own command-line client |
| `python manage.py dumpdata ... -o pwms_dump.json` | Exports database contents to JSON |
| `python manage.py loaddata pwms_dump.json` | Imports a JSON export |
| `python manage.py clearsessions` | Deletes expired login sessions |
| `python manage.py pwms_reset_database --dry-run` | PostgreSQL only: shows which tables a full data reset would empty, and the SQL, without changing anything |
| `python manage.py pwms_reset_database --check-only` | PostgreSQL only: runs the reset inside a transaction and rolls it back |
| `python manage.py pwms_reset_database` | PostgreSQL only: **deletes all PWMS data, including every user account**, after you type `RESET PWMS DATA`; schema and migration history are kept |

### 1.4 Transactions and holdings

| Command | What it does |
| --- | --- |
| `python manage.py import_transactions --username <user> --file <path>` | Imports an `.xlsx`/`.csv` transaction workbook into the user's active family |
| `python manage.py rebuild_holdings --user-id <id>` | Recalculates holdings for every asset in the user's active family |
| `python manage.py rebuild_holdings --asset-id <id>` | Recalculates the holding for one asset |
| `python manage.py repair_asset_identity --user-id <id>` | **Deletes** a user's Excel-imported transactions and re-imports `backend/data/transactions.xlsx` |
| `python manage.py refresh_underlying_metadata` | Fills ISIN, sector and market cap for uploaded underlying holdings |
| `python manage.py audit_portfolio_xirr --family-id <id> --sub-class "<name>"` | Prints the exact cash flows behind a Portfolio XIRR figure |

### 1.5 Market prices and scheduled refresh

| Command | What it does |
| --- | --- |
| `python manage.py run_scheduled_refresh` | Runs the full daily refresh pipeline once |
| `python manage.py update_market_prices` | Fetches latest prices for stock, ETF, bond and SGB assets |
| `python manage.py refresh_mis_reference_prices` | Refreshes the Yahoo Finance reference prices used by MIS Notes |
| `python manage.py refresh_security_metrics` | Refreshes stock/ETF P/E, P/B, PEG, sector and market cap |
| `python manage.py fetch_market_data --symbol <SYMBOL> --asset-id <id>` | Downloads Yahoo Finance history for one asset |
| `python manage.py refresh_market_data` | Fetches one year of history for every active stock and ETF and rebuilds holdings |
| `python manage.py backfill_price_history` | Backfills price and NAV history from each asset's first transaction |

### 1.6 Security Master and identities

| Command | What it does |
| --- | --- |
| `python manage.py refresh_security_master [--apply]` | Refreshes Security Master sector and ratios from Yahoo Finance (report only without `--apply`) |
| `python manage.py link_security_master [--apply]` | Links assets to Security Master rows with the same ISIN (report only without `--apply`) |
| `python manage.py load_security_master_data [--apply]` | Loads researched values from `investments/data/security_master_lookups.json` (report only without `--apply`) |
| `python manage.py import_amfi_cap_classification --file <path> [--apply]` | Classifies Security Master rows as Large/Mid/Small Cap from an AMFI workbook |
| `python manage.py discover_security_identities` | Finds historical identifiers (old symbols, ISINs) from official exchange/depository sources |

### 1.7 Mutual funds, AMFI and SIPs

| Command | What it does |
| --- | --- |
| `python manage.py fetch_amfi_nav` | Downloads the latest AMFI NAVs into the shared AMFI master |
| `python manage.py fetch_amfi_nav --from-date YYYY-MM-DD --to-date YYYY-MM-DD` | Downloads historical AMFI NAVs for a date range |
| `python manage.py refresh_amfi_master` | Downloads the latest AMFI scheme and NAV master |
| `python manage.py refresh_investment_amfi [--isin <ISIN>]` | Refreshes NAVs for held ISINs and fills missing MIS history |
| `python manage.py fetch_mf_underlying` | Downloads the latest official mutual-fund portfolio disclosures |
| `python manage.py rebuild_mf_holdings --user-id <id>` | Rebuilds mutual-fund holdings from mutual-fund transactions |
| `python manage.py recalculate_mf_transactions --scheme-code <code>` | Re-prices a scheme's mutual-fund transactions from stored NAV history |
| `python manage.py import_mf_nav --scheme-code <code>` | Legacy NAV-history import for one scheme (360 ONE AMC only) |
| `python manage.py resolve_amfi_scheme <scheme_code>` | Shows how an AMFI scheme code maps to its NAV-history ID |
| `python manage.py sync_sip_installments --user-id <id>` | Generates and reconciles SIP installments for a user |
| `python manage.py execute_sips --user-id <id>` | Executes a user's due SIP installments |

### 1.8 Mutual Fund Intelligence

| Command | What it does |
| --- | --- |
| `python manage.py sync_mf_intelligence` | Downloads category metrics, NAV, holdings, AUM and benchmarks from CharlieAlpha |
| `python manage.py sync_mf_intelligence --category <slug>` | Syncs one category only |
| `python manage.py import_mf_cap_classification [--file <path>]` | Loads AMFI's Large/Mid/Small cap list used by MF Intelligence |

### 1.9 Portfolio News, filings and Web Push

| Command | What it does |
| --- | --- |
| `python manage.py monitor_portfolio_news` | Runs one news pass: fetch, match, score and alert |
| `python manage.py monitor_portfolio_news --loop` | Repeats the news pass every `NEWS_MONITOR_INTERVAL` seconds |
| `python manage.py ingest_exchange_filings` | Ingests NSE (and configured BSE) filings and raises alerts |
| `python manage.py diagnose_corporate_filings` | Read-only report on how stored filings match holdings |
| `python manage.py generate_web_push_keys` | Prints a new VAPID key pair for browser push |

### 1.10 Corporate actions

| Command | What it does |
| --- | --- |
| `python manage.py monitor_corporate_actions` | Fetches NSE corporate actions for held stocks and creates review items |
| `python manage.py monitor_corporate_actions --source yahoo` | Fetches Yahoo historical and announced actions for held listed equities |
| `python manage.py monitor_corporate_actions --source all` | Runs NSE, configured feed, stored filings and Yahoo Finance |
| `python manage.py monitor_corporate_actions --dry-run --report-json <path>` | Audits what would be created without writing anything |

### 1.11 Watch List and AI

| Command | What it does |
| --- | --- |
| `python manage.py refresh_watchlist` | Refreshes the Watch List mutual-fund (AMFI) and PMS (APMI) universe |
| `python manage.py prepare_watchlist_benchmark_chart` | Downloads NAV and benchmark history needed by Watch List charts |
| `python manage.py gemini_usage [--days N]` | Summarises recorded Gemini token usage |

### 1.12 Tests and quality checks

| Command | What it does |
| --- | --- |
| `python manage.py test` | Runs the full backend test suite |
| `python manage.py test <app_or_module>` | Runs selected backend tests, for example `mf_intelligence` |
| `npm test -- --watch=false` | Runs the frontend Vitest unit tests once |
| `pip-audit -r requirements.txt` | Checks backend packages for known vulnerabilities |
| `npm audit --omit=dev --audit-level=high` | Checks production frontend packages for high/critical advisories |
| `npx prettier --check "src/**/*.{ts,html,scss}"` | Checks frontend formatting against `.prettierrc` |

### 1.13 Windows Task Scheduler (optional)

| Command | What it does |
| --- | --- |
| `.\scripts\windows\register_market_price_scheduler.ps1` | Registers an hourly `update_market_prices` task |
| `.\scripts\windows\run_market_price_refresh.ps1` | Runs that refresh once, the same way the task does |
| `Get-ScheduledTaskInfo -TaskName "PWMS-Market-Price-Refresh"` | Shows the task's last and next run |
| `Start-ScheduledTask -TaskName "PWMS-Market-Price-Refresh"` | Runs the task now |
| `Unregister-ScheduledTask -TaskName "PWMS-Market-Price-Refresh" -Confirm:$false` | Removes the task |

### 1.14 Logs, backups and lookups

| Command | What it does |
| --- | --- |
| `Get-Content logs\application.log -Wait -Tail 50` / `tail -f logs/application.log` | Follows a backend log file |
| `python -c "import sqlite3,datetime; ..."` | Takes a safe SQLite backup (full command in Part 2) |
| `pg_dump` / `pg_restore` | Backs up and restores PostgreSQL |
| `python manage.py shell -c "..."` | Looks up user, family, category or product IDs |

---

## Part 2 – Detailed overview

### Background schedulers: read this first

Several commands below also run automatically inside the web server process. Running a command by hand while the server is up is usually safe, but it duplicates work the server is already doing.

The schedulers start from each app's `AppConfig.ready()` (rules in `config/scheduler_guard.py`):

- Under `python manage.py runserver`, they start only in the autoreloader's serving process (`RUN_MAIN=true`). With `runserver --noreload`, `RUN_MAIN` is not set, so none of them start except the daily corporate-action scan.
- Under Waitress, Uvicorn or any other process that is not `manage.py`, they always start. That includes a plain `python script.py` that calls `django.setup()`.
- They never start for other `manage.py` commands (`migrate`, `test`, `shell`, …) or under pytest.

| Scheduler | Cadence | Equivalent command |
| --- | --- | --- |
| Market prices | 10 s after start, then every 15 min | Similar to `update_market_prices`, but also includes `MUTUAL_FUND` assets |
| Daily refresh | Checks every 30 min, runs once per calendar day (marker `backend/data/.last_scheduled_refresh_date`) | `run_scheduled_refresh` |
| Investment AMFI | 15 s after start, then every 30 min | `refresh_investment_amfi` |
| MIS reference prices | 20 s after start, then every 30 min | `refresh_mis_reference_prices` |
| Security metrics | 15 s after start, then every 24 h | `refresh_security_metrics` |
| Security master workbook | 3 s after start, then every 24 h (15 min retry after a failure) | Regenerates `backend/data/security_master.xlsx` |
| MF underlying disclosures | 15 s after start, then daily at 06:00 IST | `fetch_mf_underlying` |
| Portfolio News | 10 s after start, then every `NEWS_MONITOR_INTERVAL` (180 s) | `monitor_portfolio_news`, then `ingest_exchange_filings` |
| Watch List | Benchmark bootstrap at start, first refresh at the next 06:00 IST, then 24 h after each run (runserver only) | `refresh_watchlist` plus benchmark history |
| Corporate actions | Daily at `corporate_actions.daily_run_time` (06:00), catch-up if started later (runserver only) | `monitor_corporate_actions --source all` |
| MF Intelligence | Daily at `mf_intelligence.auto_sync_time` (05:30), **only if** `mf_intelligence.auto_sync_enabled` is `true` (default `false`) | `sync_mf_intelligence` |

On PostgreSQL, `update_market_prices`, `run_scheduled_refresh` and the market-price scheduler share the advisory lock `pwms_refresh_pipeline`, and the Investment AMFI scheduler uses `pwms_investment_amfi_refresh`. If another process already holds the lock, the command returns straight away without doing anything and without printing a message. On SQLite the lock does nothing.

---

### 2.1 Installation and first-time setup

#### Virtual environment and dependencies

```powershell
cd backend
python -m venv venv                         # macOS/Linux: python3 -m venv venv
.\venv\Scripts\Activate.ps1                 # macOS/Linux: source venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

- Creates `backend/venv/`, which is git-ignored. The Windows Task Scheduler script expects the interpreter at `backend\venv\Scripts\python.exe`.
- `requirements.txt` pins Django 5.2.17, DRF 3.18.3, pandas 3.0.5 and numpy 2.4.6. The pinned pandas and numpy need Python 3.11 or later; CI uses 3.12. `psycopg[binary]`, `waitress` and `uvicorn` are included, so PostgreSQL and the production servers need no extra installs.
- If PowerShell refuses to run `Activate.ps1`, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

#### Create `backend/.env`

```powershell
"DEBUG=True" | Set-Content .env              # PowerShell
```

```bash
printf 'DEBUG=True\n' > .env                 # macOS/Linux
```

- `config/settings.py` loads `backend/.env` with `python-dotenv`.
- With `DEBUG=True` and no `SECRET_KEY`, a random key is generated at every start, so you are logged out on every restart. Add a fixed `SECRET_KEY=...` to keep sessions.
- With `DEBUG=False`, `SECRET_KEY` is required. Startup fails with `RuntimeError: SECRET_KEY must be configured when DEBUG=False.` otherwise.
- Do not copy `.env.example` unchanged for local HTTP use. It sets `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` and `SECURE_SSL_REDIRECT` to `True`, and browsers do not send secure cookies over `http://localhost`.

#### Generate a secret key

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Prints a 50-character key for `SECRET_KEY`. It writes nothing; paste the value into `.env` yourself.

#### `python manage.py migrate`

Applies every pending migration: Django's own apps plus the 12 PWMS apps that have models (`users`, `investments`, `market_data`, `portfolio`, `analytics`, `ai`, `mutual_funds`, `portfolio_news`, `watchlist`, `filing_intelligence`, `corporate_actions`, `mf_intelligence`). Safe to re-run; it only applies what is missing. Run it after every `git pull` that adds migrations, and back up first if you have real data.

#### `python manage.py createsuperuser`

Prompts for username, email and password. The `post_save` signal in `users/signals.py` creates a `UserProfile` with the **System Owner** role because the account has `is_superuser=True`. Then sign in, open **Settings → Family Management**, create a family and add yourself. Imports and most data screens need an active family.

#### `python manage.py check`

Runs Django's system checks and prints `System check identified no issues (0 silenced).` when the project loads. It does not touch the network or the database schema. CI runs it before the tests.

#### `npm ci` and `npm install` (from `frontend/`)

- `npm ci` deletes `node_modules/` and installs exactly what `package-lock.json` records. CI uses it. Prefer it for a clean, reproducible install.
- `npm install` installs and may rewrite `package-lock.json`.
- Angular CLI 21.2 needs Node.js `^20.19`, `^22.12` or `>=24`; CI uses Node 22.

---

### 2.2 Running the application

#### `python manage.py runserver`

```bash
python manage.py runserver              # 127.0.0.1:8000
python manage.py runserver 8001         # another port; also change frontend/proxy.conf.json
```

Starts Django's development server with auto-reload and starts the background schedulers listed above. Use it only for development. Do not expose it to the internet.

#### `npm start` (from `frontend/`)

Runs `ng serve` with the `development` configuration. That configuration uses `proxy.conf.json`, which forwards every `/api` request to `http://localhost:8000`, so the browser only talks to `http://localhost:4200`. Keep the backend running in another terminal. Open the app at `http://localhost:4200` and don't mix it with `127.0.0.1`, because the two are different origins for cookies and CSRF.

`npm start -- --port 4300` uses another port. The proxy still works, but if you call the API directly from that origin, add it to `CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS`.

#### Production-style servers

```bash
python -m waitress --host=127.0.0.1 --port=8000 config.wsgi:application
python -m uvicorn config.asgi:application --host 127.0.0.1 --port 8000
```

- Both serve the same Django app. Because they are not `manage.py`, the schedulers start in that process.
- The Watch List refresh and the daily corporate-action scan start **only** under `runserver`. Under Waitress or Uvicorn, run `refresh_watchlist` and `monitor_corporate_actions` from an external scheduler.
- Run one process. Every extra process (for example `uvicorn --workers 4`) starts its own copy of every scheduler.
- Put a reverse proxy in front that serves `frontend/dist/frontend/browser/` and forwards `/api/` to this port. `SECURE_PROXY_SSL_HEADER` trusts `X-Forwarded-Proto`, so the proxy must overwrite that header.

#### `npm run build` (from `frontend/`)

Runs `ng build`. The default configuration is `production`: optimised, hashed file names, and `environment.ts` replaced by `environment.prod.ts`. Output goes to `frontend/dist/frontend/browser/`. The build fails if the initial bundle exceeds 2 MB or a component stylesheet exceeds 27 kB. `npm run build -- --configuration development` builds without optimisation.

#### `npm run watch` (from `frontend/`)

Runs `ng build --watch --configuration development` and rebuilds on every change. It does not start a server or the API proxy; use `npm start` for normal development.

`npm run serve:ssr:frontend` exists in `package.json` but has nothing to run: `angular.json` does not enable server-side rendering, so no `dist/frontend/server/server.mjs` is built.

#### `python manage.py collectstatic`

Copies static files (in practice the Django admin's CSS and JS) into `backend/staticfiles/` (`STATIC_ROOT`). Needed only when Django admin runs behind a production server; your reverse proxy must then serve that folder at `/static/`.

---

### 2.3 Database and Django maintenance

| Command | Details |
| --- | --- |
| `python manage.py showmigrations [app]` | `[X]` marks applied migrations, `[ ]` pending ones. Read-only. |
| `python manage.py makemigrations --check --dry-run` | Exits with an error if a model change has no migration. Writes nothing. CI runs it on SQLite and PostgreSQL. |
| `python manage.py check --deploy` | Reports production warnings (HSTS, secure cookies, `DEBUG`, and so on) for the current `.env`. Run it on the real server with its real environment. |
| `python manage.py changepassword <username>` | Prompts twice for a new password. Admins can also reset passwords from **Settings → User Management**. |
| `python manage.py shell` / `shell -c "<code>"` | Python shell with Django loaded. Schedulers do not start. |
| `python manage.py dbshell` | Opens `sqlite3` or `psql`. The client program must be installed. |
| `python manage.py clearsessions` | Removes expired rows from the session table. |

**Promote an existing account to System Owner:**

```bash
python manage.py shell -c "from django.contrib.auth.models import User; u = User.objects.get(username='<username>'); u.is_superuser = True; u.is_staff = True; u.save()"
```

Saving a user with `is_superuser=True` makes the `post_save` signal set the profile role to System Owner.

**Move SQLite data to PostgreSQL.** The repository has no migration script. Django's own commands work, but rehearse on a copy first:

```bash
# with DATABASE_ENGINE=sqlite and the server stopped
python manage.py dumpdata --natural-foreign --natural-primary --exclude contenttypes --exclude auth.permission --indent 2 -o pwms_dump.json
# switch .env to DATABASE_ENGINE=postgresql, then
python manage.py migrate
python manage.py loaddata pwms_dump.json
```

The profile signal runs during `loaddata`, so check every user's role afterwards.

#### `pwms_reset_database` (destructive, PostgreSQL only)

```bash
python manage.py pwms_reset_database --dry-run              # show the plan and SQL, change nothing
python manage.py pwms_reset_database --check-only           # run the reset in a transaction, then roll it back
python manage.py pwms_reset_database                        # real reset; asks you to type RESET PWMS DATA
python manage.py pwms_reset_database --confirm --noinput    # real reset with no prompt (scripts)
```

| Option | Meaning |
| --- | --- |
| `--dry-run` | Prints the reset plan (database, schema, table count, every table name) and the generated SQL, then stops. Nothing is executed. |
| `--check-only` | Executes the generated SQL inside a transaction and always rolls it back. Use it to prove the reset would succeed, for example that no foreign key or lock blocks it. No data is deleted. |
| `--confirm` | Authorises the real reset and skips the typed confirmation. |
| `--noinput` | Disables the interactive prompt. Only accepted together with `--confirm`; on its own it stops with `--noinput requires the explicit --confirm flag.` |
| `--database` | Database alias. Only `default` exists in this project. |

`--dry-run` and `--check-only` cannot be combined.

What it does:

1. Refuses to run unless the database is **PostgreSQL**: on SQLite it stops with `PWMS reset currently supports PostgreSQL only.`. It also refuses if the active schema has no `django_migrations` table, to avoid resetting an unexpected database.
2. Lists every table in the active schema (Django-managed and unmanaged) except `django_migrations` and prints the plan.
3. Without `--confirm`, prints a warning and asks you to type `RESET PWMS DATA` exactly. Any other answer, or no input, cancels the reset.
4. Runs one `TRUNCATE ... RESTART IDENTITY CASCADE` over all those tables in a single transaction, so either everything is emptied or nothing is.
5. Runs Django's post-migrate step, which recreates content types and permissions.

What you get afterwards:

- **Every row is gone, including all user accounts**, profiles, families, transactions, holdings, prices, the AMFI NAV master, Watch List and benchmark history, MF Intelligence data, news, filings, corporate actions and sessions. ID sequences restart at 1.
- The schema and migration history are untouched, so **no `migrate` is needed**. Create a new first account with `python manage.py createsuperuser` (it becomes System Owner), then create a family in **Settings → Family Management** and re-import your data.
- Shared reference data comes back through the schedulers or the refresh commands (`fetch_amfi_nav`, `refresh_watchlist`, `prepare_watchlist_benchmark_chart`, `sync_mf_intelligence`).
- Files on disk are **not** touched: `backend/data/` (including `transactions.xlsx`, `security_master.xlsx` and the daily-refresh marker `.last_scheduled_refresh_date`), `backend/logs/` and `backend/watchlist/data/`. If the daily refresh already ran today, it waits until tomorrow; run `python manage.py run_scheduled_refresh` yourself if you need it sooner.

Before running it:

- **Take a backup** (`pg_dump`, see [2.14](#214-logs-backups-and-lookups)). There is no undo.
- **Stop the backend.** `TRUNCATE` needs an exclusive lock on every table, and a running server's schedulers keep writing data while you reset.
- Check that `backend/.env` points at the database you mean to empty. The plan prints the database and schema names, so start with `--dry-run`.

For SQLite, delete `backend/db.sqlite3` and run `python manage.py migrate` instead (see SETUP.md, section 17).

---

### 2.4 Transactions and holdings

#### `import_transactions`

```bash
python manage.py import_transactions --username <user> --file <path-to.xlsx-or-.csv>
python manage.py import_transactions --user-id <id> --file <path>
python manage.py import_transactions --all-users --file <path>
```

| Option | Meaning |
| --- | --- |
| `--file` | Workbook path. Default: `backend/data/transactions.xlsx`. |
| `--username` / `--user-id` / `--all-users` | Exactly one is required. `--all-users` imports the same file for every user. |

- Uses the same `TransactionImporter` as **Portfolio → Import** in the UI. Every worksheet is scanned for a header row with the required columns (`Family Name`, `Asset Class`, `Sub Class`, `Asset Name`, `Underlying`, `Advisors`, `ISIN`, `Date`, `Trans. Type`, `Quantity`, `Price`, `Amount`). An optional summary sheet maps rows to portfolio names.
- Rows are imported into the user's **active family**. For a user with no family, the command stops with `PermissionDenied: You must belong to an active family to access family-owned financial data.`
- Safe to re-run. Investment rows are de-duplicated by a SHA-256 `source_key` (unique per family), and mutual-fund rows by a field match. Rows already present in that family are counted as skipped duplicates.
- Mutual-fund rows become `MutualFundTransaction`s; everything else becomes `investments.Transaction`.
- The importer itself rebuilds portfolio positions and, after commit, refreshes NAVs for the imported mutual-fund schemes. Unlike the UI import, the command does **not** start the background price refresh for touched assets or the corporate-action scan. Run `update_market_prices` (and `monitor_corporate_actions` if needed) afterwards, or let the schedulers pick the assets up.

#### `rebuild_holdings`

```bash
python manage.py rebuild_holdings --user-id <id>
python manage.py rebuild_holdings --asset-id <id>
```

- `--asset-id` recalculates one asset's `Holding` row from its transactions and prints quantity, invested value, current value and unrealised P&L.
- `--user-id` recalculates every active asset in that user's **active family**.
- One of the two is required. It writes only derived holding rows, never transactions.
- Use it when holdings look wrong after an import or a manual database fix.

#### `repair_asset_identity` (destructive)

```bash
python manage.py repair_asset_identity --user-id <id>
python manage.py repair_asset_identity            # every user with Excel-imported transactions
```

For each selected user, inside one database transaction:

1. Deletes **all** of that user's transactions whose source is `EXCEL`.
2. Deletes assets left with no transactions, and their `PortfolioPosition` rows.
3. Re-imports `backend/data/transactions.xlsx` with the current identity rules, then rebuilds portfolio positions.

Manual transactions and mutual-fund records are not touched. If `backend/data/transactions.xlsx` is missing, steps 1–2 still happen and the command only prints a warning. The transactions stay deleted until you import the workbook again. **Back up the database before running it.**

#### `refresh_underlying_metadata`

Loops over every uploaded underlying holding (`AssetUnderlyingHolding`) in all families and resolves ISIN, sector and market-cap type from the stock name. It saves rows whose values changed and reports how many are still unresolved. Takes no options.

#### `audit_portfolio_xirr`

```bash
python manage.py audit_portfolio_xirr --family-id <id> --sub-class "<Sub Class>" [--asset-name "<Asset Name>"] [--family-name "<Family Member>"] [--asset-class "<Asset Class>"] [--advisor "<Advisor>"]
```

- Read-only diagnostics. It builds the portfolio tree for the family, selects the currently held rows matching the filters, and prints every transaction with its signed cash flow (or `SKIPPED`).
- Adds today's current value as the terminal inflow and prints the resulting XIRR.
- `--family-id` and `--sub-class` are required. Filters must match the stored labels exactly.
- Fails if no currently held rows match.

---

### 2.5 Market prices and scheduled refresh

#### `run_scheduled_refresh`

```bash
python manage.py run_scheduled_refresh
python manage.py run_scheduled_refresh --skip monitor_portfolio_news --skip monitor_corporate_actions
```

Runs these steps in order. A failing step is reported and the rest continue:

| # | Step (name accepted by `--skip`) | Scope |
| --- | --- | --- |
| 1 | `update_market_prices` | All users |
| 2 | `refresh_mis_reference_prices` | Shared |
| 3 | `sync_owned_amfi_navs` (internal step) | Each active user: copies the latest master NAVs into the user's mutual-fund schemes |
| 4 | `sync_sip_installments` | Each active user |
| 5 | `execute_sips` | Each active user |
| 6 | `refresh_watchlist_universe` (internal step) | AMFI Watch List universe |
| 7 | `refresh_watchlist_performance` (internal step) | Watch List performance snapshots |
| 8 | `refresh_security_master` with `--apply` | All Security Master rows |
| 9 | `monitor_portfolio_news` | All active families |
| 10 | `monitor_corporate_actions` | Default `--source nse` |

- The daily-refresh scheduler calls this command once per day. Running it by hand does **not** write the daily marker file, so the scheduler still runs it later that day.
- `--skip` only matches the names above. The `--skip fetch_amfi_nav` example in the command's help text has no effect, because `fetch_amfi_nav` is not a step.
- It needs network access (Yahoo Finance, AMFI, APMI, Google News, NSE) and can take a long time.
- On PostgreSQL it holds the `pwms_refresh_pipeline` lock.

#### `update_market_prices`

```bash
python manage.py update_market_prices
python manage.py update_market_prices --user-id <id>
```

- Selects assets with category `STOCK`, `ETF` or `BOND`, or whose name contains `SOVEREIGN GOLD BOND` or ` ETF`. `--user-id` limits that to assets owned by one user.
- Changes the category to `ETF` for selected assets whose name contains ` ETF` but are stored under another category.
- If an asset's ISIN is missing from `backend/data/security_master.xlsx`, it first regenerates that workbook (NSE download plus Yahoo Finance lookup).
- For each asset, fetches the latest price (Yahoo Finance, or the bond/SGB providers), stores `MarketPrice` rows and rebuilds the holding.
- Mutual-fund NAVs are **not** refreshed here; use the AMFI commands.
- It is the command the Windows hourly task runs. On PostgreSQL it skips silently when another refresh holds `pwms_refresh_pipeline`.

#### `refresh_mis_reference_prices`

Downloads recent Yahoo Finance history for the MIS Notes reference rates (for example Nifty 50 `^NSEI` and USD/INR `USDINR=X`, plus tickers users registered in MIS Notes) and saves them. MIS reports then read the stored history instead of calling Yahoo while you wait. Prints refreshed, failed and saved counts.

#### `refresh_security_metrics`

Refreshes P/E, P/B, PEG, sector and market-cap fields for stocks and ETFs from Yahoo Finance and prints refreshed, skipped and failed counts. The security-metrics scheduler runs the same command at start-up and every 24 hours.

#### `fetch_market_data`

```bash
python manage.py fetch_market_data --symbol RELIANCE.NS --asset-id <id> [--period 1y]
```

Downloads Yahoo Finance history for the given symbol and stores it as `MarketPrice` rows for that asset. `--symbol` and `--asset-id` are both required. `--period` takes Yahoo periods such as `1mo`, `3mo`, `6mo`, `1y` (default) or `5y`. Use it to backfill or fix one asset when automatic symbol resolution picks the wrong ticker.

#### `refresh_market_data`

For every active `STOCK` and `ETF` asset in all families, fetches one year of history, rebuilds the holding and prints a per-asset report (resolved Yahoo symbol, records, current price and value, or the error). Takes no options. It is heavier than `update_market_prices` and does not cover bonds or SGBs.

#### `backfill_price_history`

```bash
python manage.py backfill_price_history [--user-id <id>]
```

For active `STOCK`, `ETF` and `MUTUAL_FUND` assets (optionally only those owned by one user), downloads history from each asset's earliest transaction date: Yahoo Finance daily prices for stocks and ETFs, AMFI historical NAV for mutual funds. Existing `MarketPrice` rows are updated in place, so it is safe to re-run. Bonds are not covered because their source only publishes the latest trade.

---

### 2.6 Security Master and identities

#### `refresh_security_master`

```bash
python manage.py refresh_security_master                # report only
python manage.py refresh_security_master --apply        # save
python manage.py refresh_security_master --limit 10     # first 10 rows only
```

- For every `SecurityMaster` row that resolves to a Yahoo ticker, fetches `sector`, `pe_ratio`, `pb_ratio`, `peg_ratio` and `roe`, and prints old → new values.
- With `--apply`, it overwrites those five fields. It never touches AMC name, credit rating, YTM, duration, maturity or cap type.
- Waits one second between requests. Rows that cannot be resolved or fetched are listed, not guessed.
- `run_scheduled_refresh` runs it with `--apply`.

#### `link_security_master`

```bash
python manage.py link_security_master [--user-id <id>]           # report only
python manage.py link_security_master --apply [--user-id <id>]   # save
```

Sets the missing `Asset.security_master` link when a `SecurityMaster` row with the same owner and ISIN exists. It copies no financial values. It also reports assets without an ISIN and assets with an ISIN but no matching row.

#### `load_security_master_data`

```bash
python manage.py load_security_master_data                     # report only
python manage.py load_security_master_data --apply             # fill empty fields
python manage.py load_security_master_data --apply --overwrite # also replace existing values
```

Reads `backend/investments/data/security_master_lookups.json` and, matched by ISIN, fills `sector`, `cap_type`, `pe_ratio`, `pb_ratio`, `roe`, `amc_name`, `credit_rating`, `ytm`, `modified_duration` and `average_maturity`. By default it fills only empty fields, so manual corrections survive. Each change is printed with the entry's sources and "as of" date.

#### `import_amfi_cap_classification`

```bash
python manage.py import_amfi_cap_classification --file <AMFI-workbook.xlsx>                     # report only
python manage.py import_amfi_cap_classification --file <AMFI-workbook.xlsx> --apply             # fill empty cap_type
python manage.py import_amfi_cap_classification --file <AMFI-workbook.xlsx> --apply --overwrite # replace existing
```

- `--file` is **required**; the command does not download anything.
- Ranks companies by average market cap: 1–100 Large Cap, 101–250 Mid Cap, the rest Small Cap. It then sets `SecurityMaster.cap_type` by ISIN.
- `--user-id` limits it to one user's rows. Headers are matched by synonyms, so a new AMFI layout may need code changes.
- This is the portfolio Security Master classifier. MF Intelligence uses its own list, loaded by `import_mf_cap_classification`.

#### `discover_security_identities`

```bash
python manage.py discover_security_identities [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--exchange NSE|BSE|NSDL|CDSL] [--asset-id <id>] [--dry-run] [--force-refresh]
```

Checks official exchange and depository evidence for identifiers each traded asset used in the past (renamed symbols, changed ISINs) and records them as dated `SecurityIdentifierMapping` rows, with progress kept in `SecurityIdentityDiscoveryCheckpoint`, so imports and corporate actions can match old names. The default range is 2000-01-01 to today across all sources. `--dry-run` reports what would be created, and `--force-refresh` ignores saved checkpoints. No BSE history feed is integrated, so `--exchange BSE` only prints a warning.

---

### 2.7 Mutual funds, AMFI and SIPs

#### `fetch_amfi_nav`

```bash
python manage.py fetch_amfi_nav
python manage.py fetch_amfi_nav --from-date 2025-10-01 --to-date 2026-10-05
python manage.py fetch_amfi_nav --user-id <id>
```

- Without dates, downloads AMFI's latest NAV file into the shared `AMFIMasterScheme`/`AMFIMasterNAV` tables.
- With both dates (`YYYY-MM-DD`), imports historical NAVs for that range in batches. Both dates are required together.
- `--user-id` (legacy) also copies the latest master NAVs into that user's family schemes.
- The portfolio values mutual funds from `AMFIMasterNAV` by ISIN.

#### `refresh_amfi_master`

Same download as `fetch_amfi_nav` without options (latest AMFI scheme and NAV master). It prints schemes and NAV records processed and fails with a clear error if AMFI is unreachable.

#### `refresh_investment_amfi`

```bash
python manage.py refresh_investment_amfi
python manage.py refresh_investment_amfi --isin INF... --isin INF...
```

Refreshes the latest AMFI NAVs only for ISINs that appear in investments (or the ISINs you pass, repeatable), then runs the MIS history prefetch. The prefetch checks stored coverage (about five years) and downloads only missing ranges. It prints requested, matched and unmatched ISINs and history request counts. The Investment AMFI scheduler runs the same refresh every 30 minutes.

#### `fetch_mf_underlying`

```bash
python manage.py fetch_mf_underlying [--scheme-id <id>] [--owner-id <user-id>]
```

Downloads the latest official AMFI/AMC portfolio disclosures (fund holdings) for active mutual-fund schemes. They feed look-through analytics and news matching. `--scheme-id` fetches one scheme, and `--owner-id` limits it to schemes owned by one user. The underlying scheduler runs it at start-up and daily at 06:00 IST.

#### `rebuild_mf_holdings`

```bash
python manage.py rebuild_mf_holdings --user-id <id>
python manage.py rebuild_mf_holdings --scheme-id <id>
```

Recalculates `MutualFundHolding` (units, invested value, average NAV, current NAV and value, unrealised P&L) from `MutualFundTransaction`s, for one scheme or all of a user's schemes. One option is required.

#### `recalculate_mf_transactions`

```bash
python manage.py recalculate_mf_transactions --scheme-code <AMFI scheme code>
```

For every transaction of the scheme, looks up the stored NAV for the transaction date and rewrites `nav` and `units = amount ÷ NAV`, printing old → new values. It runs in one database transaction and stops on the first date without a NAV. It finds the scheme with a single lookup by scheme code, so it fails if several families hold a scheme with the same code.

#### `import_mf_nav` (legacy)

```bash
python manage.py import_mf_nav --scheme-code <code> [--from-date YYYY-MM-DD] [--to-date YYYY-MM-DD]
```

Downloads NAV history from AMFI's `DownloadNAVHistoryReport_Po.aspx` in 90-day windows into `MutualFundNAV`. The AMC code is hard-coded to 360 ONE (62), and the default dates are 2026-01-01 to 2026-08-07. Prefer `fetch_amfi_nav --from-date … --to-date …` for everything else.

#### `resolve_amfi_scheme`

```bash
python manage.py resolve_amfi_scheme <scheme_code>
```

Read-only. Prints the master and family scheme names and ISINs and the NAV-history ID that AMFI's history API uses for that scheme, with the match method. Use it when a historical NAV download fails for a scheme.

#### `sync_sip_installments` and `execute_sips`

```bash
python manage.py sync_sip_installments --user-id <id>
python manage.py execute_sips --user-id <id>
```

- `--user-id` is **required** for both.
- `sync_sip_installments` creates missing installments for each SIP the user owns, marks due ones and reconciles them with recorded transactions.
- `execute_sips` takes each active SIP in the user's active family that has a due installment. For each one it executes the next installment at the historical NAV for its scheduled date, records the mutual-fund transaction, reconciles the installment and moves the schedule forward. Then it rebuilds the affected holdings. It prints "No SIP installments are currently due." when there is nothing to do.
- `run_scheduled_refresh` runs both for every active user.

---

### 2.8 Mutual Fund Intelligence

Market-wide reference data for the **MF Intelligence** page (`/mf-intelligence`). It has no owner or family columns. See [docs/MF_INTELLIGENCE.md](./docs/MF_INTELLIGENCE.md).

#### `sync_mf_intelligence`

```bash
python manage.py sync_mf_intelligence                              # every category, Regular plans
python manage.py sync_mf_intelligence --category multi-cap         # one category (repeat --category for more)
python manage.py sync_mf_intelligence --plan Both                  # Regular and Direct
python manage.py sync_mf_intelligence --force                      # ignore freshness rules
python manage.py sync_mf_intelligence --limit 20 --skip-holdings --skip-aum
```

| Option | Meaning |
| --- | --- |
| `--category SLUG` | Category to sync; repeatable. Default: all. Unknown slugs are recorded as errors. |
| `--plan Regular\|Direct\|Both` | Plans whose NAV, holdings and AUM are fetched. Default `Regular`. ETF categories always use their single plan. |
| `--force` | Refetch NAV, holdings, AUM, benchmarks and the cap list even if fresh. |
| `--limit N` | Fetch at most N funds (testing aid). |
| `--workers N` | Concurrent fetch threads. Default `mf_intelligence.fetch_workers` (4). |
| `--skip-nav`, `--skip-holdings`, `--skip-aum`, `--skip-benchmarks`, `--skip-cap-list` | Leave out a step. |

What it does, in order:

1. Category catalogue and scheme master from CharlieAlpha (`https://api.charliealpha.in/v1`). Schemes no longer listed are retired.
2. Risk/return metrics and category medians for each selected category (one call per category, always).
3. For each target scheme: NAV history (once per day), holdings disclosure (when older than 7 days) and AUM history (when older than 30 days).
4. Benchmark list and history (once per day).
5. AMFI Large/Mid/Small cap list. If AMFI is unavailable, an index-membership proxy is built from NIFTY 100 / Midcap 150 tracker holdings, at most every 30 days.

- Requests are rate-limited to 40 per 10 seconds and 429/5xx responses are retried.
- Each run is recorded in `MFSyncRun` (status `success`, `partial` or `failed`, stats and up to 200 errors). The command prints the result and the first 20 errors.
- Only one sync runs per process at a time. It refuses to start while the page's sync or the daily scheduler is running in the **same** process, but it cannot see a sync running inside the web server, so avoid running both at once.
- Runs left in `running` for more than `stale_run_hours` (6) are marked failed at the start of the next sync.
- Admins and above can start the same sync from the page (`POST /api/mf-intelligence/sync/`). Viewers can only read.
- Log lines go to `backend/logs/application.log`.

#### `import_mf_cap_classification`

```bash
python manage.py import_mf_cap_classification                                        # download newest AMFI list
python manage.py import_mf_cap_classification --force                                # re-download
python manage.py import_mf_cap_classification --file AverageMarketCapitalization30Jun2026.xlsx
```

- Without `--file`, tries AMFI's `AverageMarketCapitalization<DD><Mon><YYYY>.xlsx` for recent half-year ends and stores the newest period not yet loaded. It fails with a message asking for `--file` if no workbook can be downloaded.
- With `--file`, parses a workbook you downloaded and stores its rows in `MFStockClassification`. The period end is read from the title row.
- `sync_mf_intelligence` runs the download step automatically unless `--skip-cap-list` is passed.

---

### 2.9 Portfolio News, filings and Web Push

#### `monitor_portfolio_news`

```bash
python manage.py monitor_portfolio_news
python manage.py monitor_portfolio_news --loop
```

- One pass for every active family: builds the holdings registry (direct holdings plus uploaded underlyings), generates queries, fetches Google News RSS, matches and de-duplicates articles, analyses them with the local rule-based analyzer, scores alerts and sends Web Push for new High/Critical alerts.
- Prints users, holdings, queries, articles retrieved/matched/stored, duplicates, analyses, alerts created and notifications sent. `Alerts created: 0` is normal when there is no new matching news.
- Needs no Gemini key.
- Limits come from `NEWS_MONITOR_LOOKBACK_DAYS` (3), `NEWS_MONITOR_MAX_ARTICLES_PER_HOLDING` (15), `NEWS_MONITOR_MAX_BATCH_ARTICLES` (50), `NEWS_MONITOR_MIN_RELEVANCE_SCORE` (30), `NEWS_MONITOR_MIN_ALERT_SCORE` (2.0) and `NEWS_MONITOR_ANALYSIS_DELAY_SECONDS` (0).
- `--loop` repeats forever, sleeping `NEWS_MONITOR_INTERVAL` seconds (180) between passes. A failed pass is logged and retried next time. Stop it with Ctrl+C. Don't use it while the web server is running, because the Portfolio News scheduler already does the same work.
- Logs go to `backend/logs/news.log`.

#### `ingest_exchange_filings`

```bash
python manage.py ingest_exchange_filings                        # NSE and BSE, last 24 hours
python manage.py ingest_exchange_filings --exchange nse --hours 48
python manage.py ingest_exchange_filings --exchange nse --dry-run
```

| Option | Meaning |
| --- | --- |
| `--exchange nse\|bse` | Repeatable. Default: both. |
| `--hours N` | Look-back window. Default 24. |
| `--dry-run` | Fetch, skip duplicates and classify, but store nothing. Holding matching is **not** run in a dry run. |

- NSE uses the public NSE corporate-announcements endpoint unless `EXCHANGE_FILING_FEED_URL_NSE` points to an authorised feed.
- BSE needs `EXCHANGE_FILING_FEED_URL_BSE`. Without it, BSE is counted as a provider failure and NSE still runs.
- Stored filings are classified by deterministic rules, matched to holdings and watch lists, and turned into Portfolio News alerts.
- Prints `filings_fetched`, `filings_stored`, `duplicates`, `matched`, `alerts_created`, `provider_failures` and `unmatched`.
- The command ignores `FILING_INTELLIGENCE_ENABLED` and `NEWS_CORPORATE_FILINGS_ENABLED`; those switches only control the scheduler.
- Logs go to `backend/logs/filings.log`.

#### `diagnose_corporate_filings`

```bash
python manage.py diagnose_corporate_filings [--hours 24] [--exchange nse] [--limit 10]
```

Read-only. Compares filings stored in the window against active STOCK/ETF assets, holdings, watch lists and existing alerts, and prints coverage counts plus up to `--limit` unmatched examples. Use it when filings arrive but no alerts appear.

#### `generate_web_push_keys`

Generates a new P-256 VAPID key pair and prints three lines for `backend/.env`: `WEB_PUSH_VAPID_PUBLIC_KEY`, `WEB_PUSH_VAPID_PRIVATE_KEY` and `WEB_PUSH_VAPID_SUBJECT`. The subject is a `mailto:admin@example.com` placeholder; replace it with your address. It writes nothing itself. Web Push is enabled when both keys are set; restart Django afterwards. Browser subscriptions are tied to the public key they were created with, so after changing keys each browser has to subscribe again.

---

### 2.10 Corporate actions

#### `monitor_corporate_actions`

```bash
python manage.py monitor_corporate_actions                                  # NSE, held stocks
python manage.py monitor_corporate_actions --source yahoo --since 2026-01-01 --until 2027-01-01 --dry-run --report-json yahoo-audit.json
python manage.py monitor_corporate_actions --source all --dry-run --report-json all-audit.json
python manage.py monitor_corporate_actions --source both --hours 72
python manage.py monitor_corporate_actions --since 2026-01-01 --until 2026-03-31
python manage.py monitor_corporate_actions --dry-run --report-json audit.json
```

| Option | Meaning |
| --- | --- |
| `--source nse` (default) | Queries NSE's corporate-actions data once per held NSE stock symbol, for `nse_history_days` (365) or from `--since`. |
| `--source feed` | Reads `corporate_actions.feed_url` from `pwms_config.json`. Fails if it is not set. |
| `--source filings` | Derives actions from stored exchange filings. |
| `--source both` | NSE, the feed (when configured) and filings; preserves the pre-existing behaviour. |
| `--source yahoo` | Fetches historical dividends/splits and announced Yahoo corporate actions for currently held listed stocks. Yahoo is supplementary and does not provide a dependable source ISIN for every event. |
| `--source all` | Runs NSE, the configured feed (if present), stored filings and Yahoo Finance. Used by the automatic scan. |
| `--hours N` | Look-back for feed and filings. Default `lookback_hours` (168). |
| `--since`, `--until` | Explicit `YYYY-MM-DD` range. Cannot be combined with `--hours`. |
| `--dry-run` | Builds and prints the audit without writing. |
| `--report-json PATH` | Writes the audit as JSON. Allowed only with `--dry-run`. |

- Recognised events with a valid ex-date are saved as `CorporateAction` rows with status `PENDING`. Exchange sources are matched by exact ISIN to direct, mutual-fund-underlying and PMS-underlying exposures.
- Yahoo is a supplementary, unofficial data source. It can provide historical dividends/splits and announced dividend/split/bonus actions, but coverage of rights issues, mergers, demergers and buybacks is not dependable. Yahoo events are never assigned an ISIN by copying a portfolio mapping; exact symbol candidates require explicit identity approval.
- Nothing in the portfolio changes until the user approves the event on the **Corporate Actions** page. Approval creates the supported `BONUS`, `SPLIT` or `DIVIDEND` transactions.
- Set `corporate_actions.enabled` to `false` to disable the monitor, or `corporate_actions.yahoo_enabled` to `false` to disable Yahoo ingestion. `yahoo_request_delay_seconds`, `yahoo_max_symbols_per_run` and `yahoo_announcement_days_ahead` control request pacing and coverage.
- Also runs automatically: after each UI import, daily at 06:00 under `runserver`, and as the last step of `run_scheduled_refresh`, using `--source all`.

---

### 2.11 Watch List and AI

#### `refresh_watchlist`

Refreshes the Watch List research universe: mutual funds from AMFI scheme data and PMS strategies from the APMI listing (plus any `WATCHLIST_PMS_SOURCE_URLS`). It prints the result of each. Takes no options. Performance snapshots are refreshed by `run_scheduled_refresh` and the Watch List background worker, not by this command.

#### `prepare_watchlist_benchmark_chart`

```bash
python manage.py prepare_watchlist_benchmark_chart
python manage.py prepare_watchlist_benchmark_chart --product-id <id> --period 3Y
```

- Without `--product-id`, imports AMFI NAV history (five years plus 31 days) for every watch-listed mutual fund.
- With `--product-id`, imports history only for that product, over `--period` (`1M`, `3M`, `6M`, `1Y`, `3Y`, `5Y`; default `5Y`).
- In both cases, it then makes sure the shared benchmark history exists for Nifty 50, Nifty 100, Nifty Midcap 150, Nifty Smallcap 250 (Nifty TRI from niftyindices.com) and BSE 500 TRI. See [backend/watchlist/BENCHMARKS.md](./backend/watchlist/BENCHMARKS.md).
- Chart requests themselves never download data.

#### `gemini_usage`

```bash
python manage.py gemini_usage [--days 30]
```

Read-only. Sums calls and prompt, output, cached and total tokens from `GeminiUsageLog` over the window, broken down by endpoint. Only AI Portfolio Chat calls Gemini in the current code.

---

### 2.12 Tests and quality checks

#### Backend tests

```bash
python manage.py test                                   # everything
python manage.py test mf_intelligence                   # one app
python manage.py test portfolio.test_mis_report -v 2    # one module, verbose
```

- Django's test runner creates a throw-away test database. The schedulers do not start.
- CI runs `python manage.py check`, `makemigrations --check --dry-run` and `test --verbosity 2` on both SQLite and PostgreSQL 16, with `DEBUG=True`, a placeholder `SECRET_KEY` and `ALLOWED_HOSTS=localhost,127.0.0.1,testserver`.
- `pytest` is not in `requirements.txt` and the repository has no pytest configuration. Use `manage.py test`.

#### Frontend tests and build

```bash
npm test -- --watch=false     # Vitest via @angular/build:unit-test, single run
npm run build                 # production build; CI runs both
```

The spec files cover the app shell, analytics, portfolio, watch list and MF Intelligence (component and utilities).

#### Dependency audits

```bash
# from backend/ (install the tool first: python -m pip install pip-audit)
pip-audit -r requirements.txt

# from frontend/
npm audit --omit=dev --audit-level=high
```

`.github/workflows/security-audit.yml` runs both on pushes and pull requests that touch `backend/` or `frontend/`, every Monday at 05:23 UTC, and on demand. The npm audit covers production dependencies only.

#### Formatting

```bash
npx prettier --check "src/**/*.{ts,html,scss}"   # from frontend/
npx prettier --write <file>
```

`prettier` is a dev dependency with settings in `frontend/.prettierrc`. CI does not run it, and the current code is not fully formatted (`--check` reports about 75 files on this branch). Run `--write` only on the files you change, so your diff doesn't reformat unrelated code.

#### CI branch rules

`backend-checks.yml` runs on pull requests and on pushes to `main`, `feature/**`, `fix/**`, `audit/**` and `hardening/**` that change `backend/`, `frontend/` or the workflow. A branch named `feat/...` gets CI only through a pull request.

---

### 2.13 Windows Task Scheduler (optional)

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\windows\register_market_price_scheduler.ps1
```

- `register_market_price_scheduler.ps1` creates or replaces the task **PWMS-Market-Price-Refresh**.
  - The task runs `run_market_price_refresh.ps1` every hour, starting one minute after registration, and is also started immediately.
  - Missed runs start when the machine is available, a run is stopped after 30 minutes, and overlapping runs are ignored.
  - It is registered for the current user without a stored password, so Windows runs it only while that user is signed in.
- `run_market_price_refresh.ps1` runs `backend\venv\Scripts\python.exe manage.py update_market_prices` from `backend\`. It appends output to `backend\logs\scheduled_market_price_refresh.log` and exits with the command's exit code. It stops with an error if the virtual environment is missing.
- Check, run now or remove:

  ```powershell
  Get-ScheduledTask -TaskName "PWMS-Market-Price-Refresh"
  Get-ScheduledTaskInfo -TaskName "PWMS-Market-Price-Refresh"
  Start-ScheduledTask -TaskName "PWMS-Market-Price-Refresh"
  Unregister-ScheduledTask -TaskName "PWMS-Market-Price-Refresh" -Confirm:$false
  ```

While Django is running, its own market-price scheduler already refreshes every 15 minutes. The hourly task matters when the web server is not running.

---

### 2.14 Logs, backups and lookups

#### Follow the logs

```powershell
Get-Content logs\application.log -Wait -Tail 50     # PowerShell, from backend/
```

```bash
tail -f logs/application.log                        # macOS/Linux, from backend/
```

Logs are written to `backend/logs/` (git-ignored) as rotating files (10 MB, five backups):

| File | Contents |
| --- | --- |
| `application.log` | Everything not listed below (including MF Intelligence, corporate actions, analytics, AI) plus Django warnings |
| `errors.log` | ERROR-level messages from every area |
| `price_updates.log` | `market_data`: price, NAV and scheduler activity |
| `transactions.log` | `portfolio.views`: transaction API operations |
| `portfolio.log` | `portfolio` calculations |
| `mutual_funds.log` | `mutual_funds` |
| `watchlist.log` | `watchlist` |
| `news.log` | `portfolio_news` |
| `filings.log` | `filing_intelligence` |
| `authentication.log` | `users` |
| `imports.log` | `investments` (imports, Security Master) |
| `scheduled_market_price_refresh.log` | Output of the Windows task |

Every message also goes to the console.

#### Back up and restore

```bash
# SQLite, from backend/ (works while the server runs; respects WAL mode)
python -c "import sqlite3,datetime; s=sqlite3.connect('db.sqlite3'); d=sqlite3.connect(f'backup-{datetime.date.today()}.sqlite3'); s.backup(d); d.close(); s.close()"

# PostgreSQL
pg_dump -U pwms_user -h localhost -Fc pwms > pwms-backup.dump
pg_restore -U pwms_user -h localhost -d pwms --clean pwms-backup.dump
```

To restore SQLite, stop the server and replace `db.sqlite3` with the backup file. `*.sqlite3` files are git-ignored. Also keep a private copy of `backend/.env`.

#### Finding IDs

```bash
python manage.py shell -c "from django.contrib.auth.models import User; print(list(User.objects.values_list('id', 'username')))"
python manage.py shell -c "from users.models import FamilyGroup; print(list(FamilyGroup.objects.values_list('id', 'name')))"
python manage.py shell -c "from mf_intelligence.models import MFCategory; print(list(MFCategory.objects.values_list('slug', 'name')))"
python manage.py shell -c "from watchlist.models import InvestmentProduct; print(list(InvestmentProduct.objects.values_list('id', 'name')[:50]))"
```

User IDs are also shown in **Settings → User Management**. MF Intelligence category slugs exist only after the first `sync_mf_intelligence`.
