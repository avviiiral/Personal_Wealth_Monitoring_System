<div align="center">

# 🚀 PWMS Setup Guide

### From a brand-new machine to a running Personal Wealth Monitoring System

⏱️ **About 20 minutes** &nbsp;·&nbsp; 🧑‍💻 **No Django or Angular experience needed** &nbsp;·&nbsp; 🪟🍎🐧 **Windows · macOS · Linux**

[← Back to the README](./README.md)

</div>

---

This guide takes you from nothing installed to a working PWMS instance (backend + frontend) that you can log into, then covers importing data, everyday use, optional PostgreSQL, running it in a production-style setup, backups, and troubleshooting.

Commands are shown for **Windows (PowerShell)** first, with the **macOS / Linux** equivalent wherever it differs.

## 📑 Contents

|                                                                           |                                                                      |
| ------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| [1 · What you're installing](#1--what-youre-installing)                   | [10 · Optional: PostgreSQL](#10--optional-postgresql)                |
| [2 · Prerequisites](#2--prerequisites)                                    | [11 · Production-style deployment](#11--production-style-deployment) |
| [3 · Get the code](#3--get-the-code)                                      | [12 · Updating PWMS](#12--updating-pwms)                             |
| [4 · Backend setup](#4--backend-setup)                                    | [13 · Backups and restore](#13--backups-and-restore)                 |
| [5 · Frontend setup](#5--frontend-setup)                                  | [14 · Running the tests](#14--running-the-tests)                     |
| [6 · First login, users and families](#6--first-login-users-and-families) | [15 · Troubleshooting](#15--troubleshooting)                         |
| [7 · Getting your data in](#7--getting-your-data-in)                      | [16 · Cheat sheet](#16--cheat-sheet)                                 |
| [8 · Background jobs](#8--background-jobs)                                | [17 · Reset or uninstall](#17--reset-or-uninstall)                   |
| [9 · Everyday startup](#9--everyday-startup)                              | [8.2 · Background Web Push](#82--background-web-push-notifications) |
| [Command reference (commands.md)](./commands.md)                          | [8.3 · MF Intelligence data](#83--mf-intelligence-data)              |

---

## 1 · What you're installing

PWMS is two programs that run side by side:

```
Backend  = Django (Python)   stores data, exposes the API, runs on  :8000
Frontend = Angular (Node.js) the website you use,            runs on  :4200
```

Both must be running at the same time — the website in your browser talks to the backend over HTTP.

```mermaid
flowchart LR
    U["Your browser"] -->|"loads the app"| F["Frontend - Angular<br/>npm start - port 4200"]
    U -->|"API calls with session cookie"| B["Backend - Django<br/>runserver - port 8000"]
    B --> D[("SQLite file<br/>backend/db.sqlite3")]
    B -.->|"optional"| G["Gemini API"]
```

**The whole journey at a glance**

```mermaid
flowchart LR
    A["Install<br/>prerequisites"] --> B["Clone<br/>the repo"]
    B --> C["Backend<br/>venv · deps · .env · migrate"]
    C --> D["Create<br/>first user"]
    D --> E["Start backend<br/>port 8000"]
    E --> F["Frontend<br/>npm ci · npm start"]
    F --> G["Log in<br/>and import data"]
```

---

## 2 · Prerequisites

| Tool                            | Version                                              | Used for                        | Verify with                                      |
| ------------------------------- | ---------------------------------------------------- | ------------------------------- | ------------------------------------------------ |
| **Git**                         | any recent                                           | Cloning the repository          | `git --version`                                  |
| **Python**                      | **3.12** recommended (3.11+ works)                   | Backend                         | `python --version`                               |
| **Node.js**                     | **22 LTS** recommended (`^20.19`, `^22.12` or `>=24`) | Angular dev server and build    | `node --version`                                 |
| **npm**                         | ships with Node.js                                   | Frontend packages               | `npm --version`                                  |
| **Browser**                     | Chrome or Edge recommended                           | The app + browser notifications | —                                                |
| **Gemini API key** _(optional)_ | —                                                    | AI Portfolio Chat only          | [Google AI Studio](https://aistudio.google.com/) |
| **PostgreSQL** _(optional)_     | recent                                               | Alternative to SQLite           | `psql --version`                                 |

### Install the tools

**Windows** — with `winget` (or download the installers from the official sites):

```powershell
winget install Git.Git
winget install Python.Python.3.12
winget install OpenJS.NodeJS.LTS
```

> On the Python installer, tick **"Add python.exe to PATH"**. Close and reopen PowerShell after installing.

**macOS** — with [Homebrew](https://brew.sh):

```bash
brew install git python@3.12 node
```

**Linux (Debian / Ubuntu)**

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip build-essential
# Node.js: use nvm or NodeSource so you get a current LTS (apt's default is often too old)
```

### Verify everything

```bash
git --version
python --version      # macOS / Linux: python3 --version
node --version
npm --version
```

Each command should print a version number. If one says _"not recognized"_ or _"command not found"_, that tool isn't installed correctly yet — fix it and **reopen your terminal** before continuing.

---

## 3 · Get the code

Pick a folder for the project and clone it:

```bash
cd D:\                     # or any folder you like (macOS / Linux: cd ~/projects)
git clone https://github.com/avviiiral/Personal_Wealth_Monitoring_System.git
cd Personal_Wealth_Monitoring_System
```

The repository root contains `backend/`, `frontend/`, `docs/`, `scripts/`, this guide, the README and [commands.md](./commands.md) (every command you can run). Make sure you're on the branch you intend to run:

```bash
git branch --show-current      # prints the current branch, for example main
git pull
```

---

## 4 · Backend setup

Everything in this section runs from the **`backend`** folder.

```bash
cd backend
```

### 4.1 Create and activate a virtual environment

**Windows (PowerShell)**

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

**macOS / Linux**

```bash
python3 -m venv venv
source venv/bin/activate
```

Your prompt should now start with `(venv)`. Every command in this section assumes the environment is active — if you close and reopen the terminal, run the activate line again first.

> [!TIP]
> **PowerShell refuses to run the activation script?** Run this once, then retry:
>
> ```powershell
> Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
> ```

### 4.2 Install the Python dependencies

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Use the full `requirements.txt` as-is (no `--no-deps`) — some packages, such as `feedparser` (used by the Portfolio News agent), need their own transitive dependencies to work correctly.

### 4.3 Create your `.env` file

The backend reads its settings from **`backend/.env`**. For local development you need almost nothing, because every setting has a safe default baked into `config/settings.py`.

> [!WARNING]
> **Don't copy `.env.example` unchanged for local development.** That file is a _production-style_ template — it sets `SECURE_SSL_REDIRECT=True`, `SESSION_COOKIE_SECURE=True` and `CSRF_COOKIE_SECURE=True`. Browsers reject `Secure` cookies over plain `http://localhost`, so login would silently fail. Use the minimal file below instead.

**Local development (recommended)** — create `backend/.env` with just:

```ini
DEBUG=True
GEMINI_API_KEY=paste-your-key-here
```

You can create it from your terminal:

```powershell
# Windows PowerShell
@"
DEBUG=True
GEMINI_API_KEY=paste-your-key-here
"@ | Set-Content .env
```

```bash
# macOS / Linux
printf 'DEBUG=True\nGEMINI_API_KEY=paste-your-key-here\n' > .env
```

- **Gemini key:** get one from [Google AI Studio](https://aistudio.google.com/). It is only needed for **AI Portfolio Chat**. Everything else, including Portfolio News (which uses a local rule-based analyzer), works without it. You can leave the line out entirely and add it later.
- **Sessions across restarts:** with `DEBUG=True` and no `SECRET_KEY`, Django generates a new key at every start, so you are logged out after each restart. Add `SECRET_KEY=<generated-key>` to keep sessions (see [section 11.1](#111-production-env) for the generator command).
- **Never commit `.env`.** It is already listed in `.gitignore`.
- For a real deployment, start from `.env.example` instead — see [section 11](#11--production-style-deployment). The full variable list is in the [README](./README.md#environment-configuration).

### 4.3a Centralized non-secret configuration

PWMS keeps provider URLs, benchmark periods, market hours, scheduler timings, news rules, logging limits, corporate-action settings, MF Intelligence API and auto-sync settings and other non-secret application settings in:

```text
backend/config/pwms_config.json
backend/config/pwms_config.py
```

The JSON file is committed because it contains configuration rather than credentials. Environment-specific secrets and deployment settings remain in `backend/.env`.

You can override selected JSON values without editing the file by setting `PWMS_CONFIG_OVERRIDES` to a JSON object. The override is merged into the base configuration at startup. For example:

```ini
PWMS_CONFIG_OVERRIDES={"benchmarks":{"minimum_daily_coverage_ratio":0.6}}
```

Keep overrides small and deployment-specific. Do not put passwords, API keys or private credentials in this JSON configuration; use `backend/.env` instead.

Important benchmark defaults include:

| Setting | Default | Purpose |
| --- | ---: | --- |
| `benchmarks.minimum_history_rows` | `20` | Minimum observations before a benchmark series is accepted as sufficiently populated |
| `benchmarks.minimum_daily_coverage_ratio` | `0.5` | Minimum expected observation density relative to calendar days |
| `benchmarks.nifty_request_timeout_seconds` | `60` | Timeout for each Nifty TRI request |
| `benchmarks.nifty_bootstrap_timeout_seconds` | `15` | Timeout for the Nifty historical-data page bootstrap request |

These checks are especially important for Watch List indexed-performance charts. A source response that contains only a few annual/anchor observations is treated as incomplete and is refreshed/retried rather than rendered as a sparse line.

### 4.4 Create the database

PWMS uses **SQLite** by default — there is no database server to install. Apply the migrations to create the schema:

```bash
python manage.py migrate
```

You should see a long list of `Applying ... OK` lines. This is safe to re-run at any time; it never deletes existing data.

### 4.5 Verify the backend

```bash
python manage.py check
```

Expected: `System check identified no issues (0 silenced).`

### 4.6 Create your first user

PWMS enforces roles on every request, so you need an account before you can do anything. The **first account should be a System Owner** — the highest role, the only one that can create families and see every family's data — so you can create everyone else from inside the app.

```bash
python manage.py createsuperuser
```

Follow the prompts (username, email, password).

A `post_save` signal (`users/signals.py`) gives every account created with `is_superuser=True` the **System Owner** role. Once you've logged in ([section 6](#6--first-login-users-and-families)), open **Settings → Account** and confirm your **Role** reads **System Owner**. If it shows something lower, mark the account as a Django superuser; saving it makes the signal promote the profile:

```bash
python manage.py shell
```

```python
from django.contrib.auth import get_user_model

user = get_user_model().objects.get(username="your-username")
user.is_superuser = True
user.is_staff = True
user.save()  # the post_save signal sets profile.role to SYSTEM_OWNER
exit()
```

> [!NOTE]
> Need another privileged account later? Log in as a System Owner and use **Settings → User Management → Add User**. See the [permission matrix](./README.md#roles) for who can create which role.

### 4.7 Start the backend

```bash
python manage.py runserver
```

Leave this terminal open — it has to keep running. You should see:

```
Starting development server at http://127.0.0.1:8000/
```

Confirm it's responding by opening this in a browser:

```
http://127.0.0.1:8000/api/health/
```

You should see a small JSON response containing `"status": "success"`.

`runserver` also starts PWMS's background schedulers (price, NAV, news and other refreshes); see [section 8](#8--background-jobs).

> Want to run it more like a real deployment (no autoreloader)? See [section 11](#11--production-style-deployment) for the `waitress` / `uvicorn` equivalents. Avoid `runserver --noreload` for normal use: without the autoreloader most schedulers do not start.

---

## 5 · Frontend setup

Open a **second, separate terminal** and leave the backend running in the first one. From the repository root:

```bash
cd frontend
npm ci          # exact versions from package-lock.json (npm install also works)
npm start
```

The Angular development server uses `frontend/proxy.conf.json` to forward requests whose paths start with `/api/` to Django at `http://localhost:8000`. The development environment intentionally sets `apiUrl: ''`, so API services build same-origin paths such as `/api/auth/me/`.

Angular compiles and prints something like:

```
Local:   http://localhost:4200/
```

Open **http://localhost:4200** in your browser. In DevTools → Network, API requests should use URLs such as `http://localhost:4200/api/...`; the browser should not need to call `http://localhost:8000/api/...` directly.

> [!NOTE]
> **Development only:** the Angular proxy is used by `ng serve`. It is not a production reverse proxy, does not hide or secure a publicly exposed backend, and is not a replacement for the production web-server configuration. For deployment, see [section 11](#11--production-style-deployment).

> [!TIP]
> Open the app at **`http://localhost:4200`** consistently. `localhost` and `127.0.0.1` count as different origins for cookies and CSRF handling; avoid mixing them during local login testing.

---

## 6 · First login, users and families

### Log in

1. Go to **http://localhost:4200/login**.
2. Sign in with the account from step 4.6.
3. You land on the **Dashboard** — it's empty until you add data ([section 7](#7--getting-your-data-in)).
4. Open **Settings → Account** and confirm your role.

### Take the tour

| Menu                    | What you'll do there                                                                 |
| ----------------------- | ------------------------------------------------------------------------------------ |
| **Dashboard**           | Net worth, allocation, Investment Summary, Standard Allocation, Portfolio Review PDF |
| **Portfolio**           | Holdings tree, **Import**, underlying-holding upload, manual price override          |
| **MIS Report**          | IPS, Data Sheet, Tax Report, Fund Type Summary and Notes; Excel download             |
| **Transaction Reports** | List, edit and delete transactions; Excel exports                                    |
| **Corporate Actions**   | Review bonus, split and dividend events found for your holdings                     |
| **Portfolio News**      | News and exchange-filing alerts that match your holdings (no Gemini key needed)      |
| **Downloads**           | Ten Excel reports (capital gains, holdings, XIRR summaries, market cap, …)          |
| **Liquid Position**     | Liquid and arbitrage fund values plus bank balances and commitments                  |
| **Watch List**          | Mutual fund and PMS research universe with benchmark comparison                      |
| **MF Intelligence**     | Category analytics for every mutual fund category (after the first sync, §8.3)       |
| **Analytics**           | Allocation by class / sector / market cap / AMC, XIRR, historical wealth             |
| **Settings**            | Account · Security · Tax Settings · Logs · User Management · Family Management       |
| AI chat (header panel)  | Ask Gemini about your portfolio _(needs a Gemini key)_                               |

### Create more users

From **Settings → User Management**:

1. Click **+ Add User**.
2. Enter name, username, email and password, then choose a **role**. You can only assign roles at or below what your own role allows (a System Owner can assign any; a Super User can assign Admin or Viewer; an Admin can assign Viewer).
3. Click **Create User**.

### Share data with a family

Every financial record (transactions, assets, holdings, MIS notes, Liquid Position) belongs to a **family**. Imports and data screens need an active family:

1. As a **System Owner**, open **Settings → Family Management** and create a family.
2. Add the members. (A user can belong to zero, one or many families.)
3. Each member picks their **active family** from the selector in the header. Every data screen is scoped to that one family at a time; there is no combined multi-family view.

> [!IMPORTANT]
> **Role and family are independent.** Family membership decides _whose_ data a user can see. The role decides _what_ they may do with it: Viewers are read-only, and Admin or above can change the active family's financial data. A user with no family cannot read or import family-owned data (HTTP 403).

---

## 7 · Getting your data in

### Import transactions from Excel

1. Download the standard template from **Settings → Logs → Transaction Uploads** (or `GET /api/investments/transaction-template/`).
2. Log in as Admin or above, make sure the right family is active in the header, and go to **Portfolio**.
3. Choose **Import** and select your `.xlsx` or `.csv` file. Every worksheet is scanned. A sheet is used when one of its rows has all of these headers: `Family Name` (or `Family Member`), `Asset Class`, `Sub Class`, `Asset Name`, `Underlying`, `Advisors`, `ISIN`, `Date`, `Trans. Type`, `Quantity`, `Price`, `Amount`. A summary sheet with `Family Name`, `Portfolio Name`, `Asset Class`, `Advisors`, `Asset Name`, `ISIN` is optional.
4. If the preview finds duplicates, tick the ones you really want to import; the others are skipped.
5. Every asset the import touches gets an **immediate background price refresh**, imported mutual-fund schemes get a NAV refresh, and an NSE corporate-action scan starts. There's no need to wait for the scheduled run.

Rows are always imported into your **active family**. The same importer is available from the command line: `python manage.py import_transactions --username <user> --file <path>` (see [commands.md](./commands.md#import_transactions)).

### Optional but recommended: enrich and verify

Run these from `backend/` with the virtual environment active. The order below is a sensible first-time sequence:

```bash
# 1. Pull the latest mutual-fund NAVs from AMFI
python manage.py fetch_amfi_nav

# 2. Load sector / cap-type / P-E / P-B / ROE reference data (report only, then save)
python manage.py load_security_master_data
python manage.py load_security_master_data --apply

# 3. Link assets to their Security Master row by ISIN (report only, then save)
python manage.py link_security_master
python manage.py link_security_master --apply

# 4. Classify stocks Large / Mid / Small Cap by AMFI rank.
#    Download AMFI's average-market-cap workbook first; --file is required.
python manage.py import_amfi_cap_classification --file <AMFI-workbook.xlsx>
python manage.py import_amfi_cap_classification --file <AMFI-workbook.xlsx> --apply

# 5. Fetch fresh stock, ETF, bond and SGB prices right now
python manage.py update_market_prices
```

If holdings look off after an import, rebuild them from the transaction history:

```bash
python manage.py rebuild_holdings --user-id <id>
```

This rebuilds every asset in that user's active family. You'll find the user ID in **Settings → User Management**.

### Fix a missing price by hand

If Yahoo Finance or AMFI has no quote for an asset, use **Settings → Logs → Manual Prices** or the inline override in **Portfolio** (Admin or above). Manual prices are visible to the whole family and every override is audit-logged.

### Sanity-check checklist

| Check                                  | Expected                                                       |
| -------------------------------------- | -------------------------------------------------------------- |
| `http://127.0.0.1:8000/api/health/`    | JSON with `"status": "success"`                                |
| Login at `http://localhost:4200/login` | Lands on the Dashboard                                         |
| **Settings → Account**                 | Role shows **System Owner**                                    |
| After import: **Portfolio** tree       | Your holdings, with quantity, invested value and current value |
| `backend/logs/price_updates.log`       | Scheduler start-up lines and price refreshes                   |

---

## 8 · Background jobs

**Nothing to configure.** These jobs start automatically inside the Django process when you run `runserver`. They also start under the WSGI / ASGI commands in [section 11](#11--production-style-deployment), except where noted. None of them needs Task Scheduler, cron or a `.bat` file, and they stop the moment the server stops. None needs a Gemini key.

| Job                                                                  | Cadence                                                        |
| -------------------------------------------------------------------- | -------------------------------------------------------------- |
| Market prices (stocks, ETFs, bonds, mutual-fund assets)              | 10 s after start, then every 15 minutes                        |
| Daily refresh (`run_scheduled_refresh`: prices, SIPs, Watch List, Security Master, news, corporate actions) | once per calendar day of uptime |
| Investment AMFI NAVs and missing MIS history                         | every 30 minutes                                               |
| MIS reference prices                                                 | 20 s after start, then every 30 minutes                        |
| Security metrics and Security Master workbook                        | at start, then every 24 hours                                  |
| Mutual-fund underlying disclosures                                   | at start, then daily at 06:00 IST                              |
| Portfolio News monitor, then exchange filings                        | 10 s after start, then every 180 s (`NEWS_MONITOR_INTERVAL`)   |
| Post-import refresh                                                  | right after an import from the UI commits                      |
| Watch List universe and benchmarks                                   | at start, then daily from 06:00 IST (`runserver` only)         |
| Corporate-action scan (NSE)                                          | daily at 06:00 (`runserver` only)                              |
| MF Intelligence sync                                                 | daily at 05:30, **only if** enabled in `pwms_config.json` (§8.3) |

The full list, with the matching manual commands, is in [commands.md](./commands.md#background-schedulers-read-this-first).

**Watch them work.** The `backend/logs/` folder is created automatically, with one rotating log per area: `application.log`, `errors.log`, `price_updates.log`, `news.log`, `filings.log`, `mutual_funds.log`, `watchlist.log`, `portfolio.log`, `transactions.log`, `imports.log` and `authentication.log`.

```powershell
# Windows PowerShell (from backend/)
Get-Content logs\price_updates.log -Wait -Tail 50
```

```bash
# macOS / Linux (from backend/)
tail -f logs/price_updates.log
```

**Run a job once, right now:**

```bash
python manage.py update_market_prices        # stock, ETF, bond and SGB prices
python manage.py refresh_investment_amfi     # mutual-fund NAVs for held ISINs
python manage.py monitor_portfolio_news      # one full news pass
```

Read the printed statistics (`Holdings processed`, `Articles retrieved`, `Alerts created`, …). `Alerts created: 0` is often perfectly normal on a fresh portfolio with no recent matching news.

---

### 8.1 · MIS historical market-data preparation

The MIS report reconstructs historical valuations from **persisted market/NAV history**. The interactive MIS API does not download AMFI or Yahoo Finance data while the user is waiting for the report.

For mutual funds:

- Historical NAVs are stored in the shared **AMFI master NAV history**.
- PWMS automatically prefetches missing history for held schemes **after transaction imports from the UI** and **every 30 minutes** through the investment AMFI scheduler (the same work as `python manage.py refresh_investment_amfi`).
- The prefetcher keeps approximately **five years** of coverage and imports only missing ranges, so repeated refreshes are incremental.
- The normal MIS report reads the stored history directly. This is the path used by the IPS, Data Sheet and Tax Report.
- The explicit MIS Excel download may perform a targeted history backfill if required before generating the workbook.

For a first-time or manual historical backfill, run from `backend/`:

```powershell
python manage.py fetch_amfi_nav --from-date 2025-10-01 --to-date 2026-10-05
```

Both dates are required and must use `YYYY-MM-DD` format. The command imports the historical AMFI master dataset in batches.

You can verify that the report is using stored history by checking `backend/logs/price_updates.log` and `backend/logs/application.log`. A normal interactive MIS request should not show a live AMFI historical download.

### 8.2 · Background Web Push notifications

PWMS can deliver newly created **Critical** and **High** Portfolio News alerts through the browser's Web Push API. This uses a service worker and VAPID credentials, so the Angular page does not need to remain open for the notification to be displayed.

#### Generate VAPID keys

From `backend/` with the virtual environment active:

```powershell
python manage.py generate_web_push_keys
```

The command prints the public key, private key and VAPID subject. Add them to **`backend/.env`**:

```ini
WEB_PUSH_VAPID_PUBLIC_KEY=<generated-public-key>
WEB_PUSH_VAPID_PRIVATE_KEY=<generated-private-key>
WEB_PUSH_VAPID_SUBJECT=mailto:your-email@example.com
```

Restart Django after changing `.env`.

> **Never commit the private VAPID key.** The public key is intentionally sent to browsers. The private key stays on the Django server.

#### Subscribe a browser

1. Start Django with migrations applied.
2. Start Angular with `npm start`.
3. Open **http://localhost:4200** and sign in.
4. Open the notification center / Portfolio News area.
5. Grant browser notification permission.
6. PWMS registers **`/push-sw.js`**, creates a browser Push API subscription and sends it to Django.
7. Django stores the subscription in `portfolio_news.PushSubscription`.

Verify it from the Django shell:

```python
from portfolio_news.models import PushSubscription
PushSubscription.objects.all().values("user_id", "endpoint", "enabled")
```

You should see an enabled subscription for your user.

#### Test background delivery

Once subscribed:

1. Close the PWMS tab while leaving the browser running.
2. Create or ingest a new qualifying **Critical / High** Portfolio News alert.
3. Confirm the browser/OS displays the notification while the PWMS tab is closed.
4. Re-open PWMS and confirm the alert is present in the in-app notification feed.
5. If needed, inspect `PortfolioNewsAlert.notification_sent` to confirm successful push delivery.

The backend automatically disables stale subscriptions when the push provider returns HTTP **404** or **410**.

#### Browser/service-worker checks

In Chrome or Edge:

1. Press **F12**.
2. Open **Application → Service Workers**.
3. Confirm **`/push-sw.js`** is registered.
4. Check the site's notification permission.
5. If the subscription is missing, confirm the VAPID variables are present in `backend/.env` and restart Django.

#### Production requirements

- **HTTPS is required in production.** Service workers and Push API require a secure context; `localhost` is allowed for local development.
- Do not expose Django's development `runserver` directly to the internet.
- Keep `WEB_PUSH_VAPID_PRIVATE_KEY` in server-side environment configuration only.
- If push is not configured, Portfolio News continues to work through the in-app notification feed; no push delivery is attempted.

#### Web Push API endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/ai/notifications/push/config/` | Return Web Push configuration and the public VAPID key |
| `POST` | `/api/ai/notifications/push/subscribe/` | Save/update the authenticated user's browser subscription |
| `POST` | `/api/ai/notifications/push/unsubscribe/` | Disable the authenticated user's browser subscription |

### 8.3 · MF Intelligence data

The **MF Intelligence** page is empty until its first sync. The data is market-wide (the same for every user) and comes from the public CharlieAlpha mutual fund API plus AMFI's market-cap list, so no API key is needed.

From `backend/` with the virtual environment active:

```bash
python manage.py sync_mf_intelligence --category multi-cap   # one category, quick first test
python manage.py sync_mf_intelligence                        # every category, Regular plans (long-running)
python manage.py sync_mf_intelligence --plan Both            # Regular and Direct
```

- Admins and above can also start a sync from the page; Viewers can only read. Only one sync runs per process at a time.
- Re-running is cheap: NAV and benchmarks are refetched once per day, holdings after 7 days and AUM after 30 days, unless you pass `--force`.
- If AMFI's market-cap workbook cannot be downloaded, the page uses an index-membership proxy and says so. Load a manually downloaded copy with `python manage.py import_mf_cap_classification --file AverageMarketCapitalization<DD><Mon><YYYY>.xlsx`.
- Log lines go to `backend/logs/application.log`.

A daily automatic sync is **off** by default. To turn it on, change the `mf_intelligence` section of `backend/config/pwms_config.json`:

```json
"mf_intelligence": { "auto_sync_enabled": true, "auto_sync_time": "05:30", "auto_sync_plans": ["Regular"] }
```

Or, without editing the file, add an override to `backend/.env` (it is deep-merged into the JSON; invalid JSON stops Django from starting):

```ini
PWMS_CONFIG_OVERRIDES={"mf_intelligence":{"auto_sync_enabled":true}}
```

Restart Django afterwards. The sync then runs every day at `auto_sync_time` in each server process.

Details: [docs/MF_INTELLIGENCE.md](./docs/MF_INTELLIGENCE.md) and [commands.md](./commands.md#28-mutual-fund-intelligence).

---

## 9 · Everyday startup

After the first-time setup, starting PWMS again takes two terminals.

**Terminal 1 — backend**

```powershell
cd Personal_Wealth_Monitoring_System\backend
.\venv\Scripts\Activate.ps1
python manage.py runserver
```

```bash
# macOS / Linux
cd Personal_Wealth_Monitoring_System/backend
source venv/bin/activate
python manage.py runserver
```

**Terminal 2 — frontend**

```bash
cd Personal_Wealth_Monitoring_System/frontend
npm start
```

Then open **http://localhost:4200**.

### Optional: one-command launcher

<details>
<summary><b>Windows — <code>start-pwms.ps1</code></b> (save in the repo root)</summary>

```powershell
# start-pwms.ps1 - opens the backend and frontend in two PowerShell windows
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

Start-Process powershell -ArgumentList "-NoExit", "-Command",
  "cd '$root\backend'; .\venv\Scripts\Activate.ps1; python manage.py runserver"

Start-Process powershell -ArgumentList "-NoExit", "-Command",
  "cd '$root\frontend'; npm start"
```

Run it with `.\start-pwms.ps1`.

</details>

<details>
<summary><b>macOS / Linux — <code>start-pwms.sh</code></b> (save in the repo root)</summary>

```bash
#!/usr/bin/env bash
# start-pwms.sh - runs the backend and frontend together; Ctrl+C stops both
set -e
root="$(cd "$(dirname "$0")" && pwd)"
trap 'kill 0' SIGINT SIGTERM EXIT

( cd "$root/backend"  && source venv/bin/activate && python manage.py runserver ) &
( cd "$root/frontend" && npm start ) &
wait
```

Make it executable once with `chmod +x start-pwms.sh`, then run `./start-pwms.sh`.

</details>

---

## 10 · Optional: PostgreSQL

SQLite is perfect for a household. If you expect many concurrent writers, or simply prefer a server database, PWMS can use **PostgreSQL** by switching one setting.

### 10.1 Create the database and user

In `psql` (or any SQL client) as a PostgreSQL admin:

```sql
CREATE USER pwms_user WITH PASSWORD 'choose-a-strong-password';
CREATE DATABASE pwms OWNER pwms_user;
```

### 10.2 Point PWMS at it

Add to `backend/.env`:

```ini
DATABASE_ENGINE=postgresql
POSTGRES_DB=pwms
POSTGRES_USER=pwms_user
POSTGRES_PASSWORD=choose-a-strong-password
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
```

### 10.3 Build the schema

```bash
python manage.py migrate
python manage.py createsuperuser
```

> If Django reports that a PostgreSQL driver is missing, install one into the virtual environment:
>
> ```bash
> python -m pip install "psycopg[binary]"
> ```

### 10.4 Moving existing SQLite data (optional)

> [!WARNING]
> Rehearse this on a **copy** first, and keep your original `db.sqlite3` until you've verified the result.

1. **Stop the server** (so the background jobs aren't writing) and keep `DATABASE_ENGINE=sqlite` for the export (bash shown — on PowerShell, put the command on one line):

   ```bash
   python manage.py dumpdata --natural-foreign --natural-primary \
       --exclude contenttypes --exclude auth.permission --indent 2 -o pwms_dump.json
   ```

2. Switch `.env` to `DATABASE_ENGINE=postgresql`, then create the empty schema and load:

   ```bash
   python manage.py migrate
   python manage.py loaddata pwms_dump.json
   ```

3. **Verify** — compare row counts for key tables, log in, and check that every user still has the right role. PWMS creates a `UserProfile` through a `post_save` signal, so pay special attention to `UserProfile` rows after loading.

To go back to SQLite, set `DATABASE_ENGINE=sqlite` again.

---

## 11 · Production-style deployment

`runserver` and `npm start` are for development. To run PWMS on a server, follow this checklist.

```mermaid
flowchart LR
    U["Browser"] -->|"HTTPS"| N["Reverse proxy<br/>nginx or Caddy"]
    N -->|"static files"| S["Angular build<br/>frontend/dist"]
    N -->|"/api/ proxied"| W["waitress or uvicorn<br/>127.0.0.1:8000"]
    W --> DB[("SQLite or PostgreSQL")]
```

### 11.1 Production `.env`

Start from the template — this is what it is _for_:

```bash
cp .env.example .env        # Windows: copy .env.example .env
```

Generate a real secret key:

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Then fill in `backend/.env`:

```ini
SECRET_KEY=paste-the-generated-key
DEBUG=False

# Optional: override selected non-secret settings from backend/config/pwms_config.json
# PWMS_CONFIG_OVERRIDES={"benchmarks":{"minimum_daily_coverage_ratio":0.6}}
ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com,localhost,127.0.0.1
CORS_ALLOWED_ORIGINS=https://yourdomain.com
CSRF_TRUSTED_ORIGINS=https://yourdomain.com

# With DEBUG=False these already default to True. They need working HTTPS;
# set them to False only while HTTPS is not set up yet.
SESSION_COOKIE_SECURE=True
CSRF_COOKIE_SECURE=True
SECURE_SSL_REDIRECT=True

DATABASE_ENGINE=sqlite
GEMINI_API_KEY=your-key
```

`CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS` must be the **exact** scheme + host + port your browser loads the frontend from.

### 11.2 Run the backend with a real server

Both options are already in `requirements.txt` and serve the same app on the same port as `runserver`. Both start the in-process schedulers once per process; check `logs/price_updates.log` and `logs/news.log` for the start-up lines. Two jobs start **only** under `runserver`: the Watch List refresh and the daily corporate-action scan. Run `python manage.py refresh_watchlist` and `python manage.py monitor_corporate_actions` from Task Scheduler, cron or a systemd timer instead.

**WSGI — waitress**

```bash
python -m waitress --host=127.0.0.1 --port=8000 config.wsgi:application
```

**ASGI — uvicorn**

```bash
python -m uvicorn config.asgi:application --host 127.0.0.1 --port 8000
```

> [!CAUTION]
> **Run exactly one server process.** The background schedulers assume a single process. Multiple worker _processes_ (for example `uvicorn --workers 4` or a multi-worker gunicorn) would each start their own copy of every scheduler. Threads inside one process are fine.

### 11.3 Build the frontend

1. `frontend/src/environments/environment.prod.ts` is already configured with an empty `apiUrl`, which is correct when the frontend and `/api/` are served through the same reverse-proxy origin, as in the nginx example below. If your frontend and backend use different origins, set `apiUrl` to the deployed backend origin before building.
2. Build:

   ```bash
   cd frontend
   npm ci
   npm run build              # or: npx ng build --configuration production
   ```

   This automatically swaps in `environment.prod.ts` for `environment.ts` (configured in `angular.json`) — you never edit `environment.ts` for this.

3. The build output lands under `frontend/dist/frontend/browser/`. Serve that folder as static files.

### 11.4 Put a reverse proxy in front

Serving the frontend and API from **one origin** is the simplest and most robust setup (no CORS surprises, cookies just work). An nginx example:

```nginx
server {
    listen 80;
    server_name yourdomain.com;

    # Contents of frontend/dist/frontend/browser
    root  /var/www/pwms;
    index index.html;

    # API -> Django
    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    # Angular routes -> index.html
    location / {
        try_files $uri $uri/ /index.html;
    }
}
```

Add HTTPS (for example `sudo certbot --nginx -d yourdomain.com`), **then** make sure the three `*_SECURE` / SSL settings are `True` (the default with `DEBUG=False`) and restart the backend.

> [!WARNING]
> If TLS ends at the proxy and Django sees plain HTTP, `SECURE_SSL_REDIRECT=True` causes an endless redirect loop. `config/settings.py` already sets `SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')`, so the proxy must send `X-Forwarded-Proto` (the nginx example does) and must overwrite any value a client sends. Never expose the app server directly while this header is trusted.

### 11.5 Keep it running (Linux example)

A minimal `systemd` unit, `/etc/systemd/system/pwms.service`:

```ini
[Unit]
Description=PWMS backend (waitress)
After=network.target

[Service]
User=pwms
WorkingDirectory=/opt/pwms/backend
ExecStart=/opt/pwms/backend/venv/bin/python -m waitress --host=127.0.0.1 --port=8000 config.wsgi:application
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now pwms
sudo systemctl status pwms
```

On Windows, run the same `waitress` command under a service wrapper such as NSSM, or a startup task.

### 11.6 Go-live checklist

- [ ] `DEBUG=False` and a **freshly generated** `SECRET_KEY`
- [ ] `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` match your real domain
- [ ] HTTPS working **before** the secure-cookie and SSL-redirect flags are on
- [ ] `environment.prod.ts` `apiUrl` correct, frontend rebuilt
- [ ] Exactly one backend process
- [ ] Under waitress/uvicorn: `refresh_watchlist` and `monitor_corporate_actions` scheduled externally (they only start automatically under `runserver`)
- [ ] Backups scheduled and a restore rehearsed ([section 13](#13--backups-and-restore))
- [ ] `backend/.env` and the database are not world-readable and not in git
- [ ] `runserver` is **not** exposed to the internet

---

## 12 · Updating PWMS

```bash
git pull

cd backend
# activate the virtual environment first
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py check

cd ../frontend
npm ci
```

Restart the backend (and rebuild the frontend if you serve a production build). Then skim `backend/logs/application.log` and `backend/logs/errors.log` to confirm the schedulers started cleanly.

> **Back up first** ([section 13](#13--backups-and-restore)) if the update includes new migrations and you have real data.

---

## 13 · Backups and restore

Your data lives in the database. PWMS can keep a standby copy and switch to it automatically, but a standby repeats mistakes (a wrong delete reaches it too), so **keep taking dated backups** with the commands below.

### Automatic standby and failover

While the web server runs, it checks the primary every `DB_CHECK_SECONDS` (5). If the primary stays unusable for `DB_FAILOVER_AFTER_SECONDS` (30), PWMS switches to the standby without a restart and logs `PRIMARY DATABASE DOWN` to `logs/errors.log`. It stays on the standby, even after restarts, until you reset it.

```bash
python manage.py db_failover           # which database is active, is the standby healthy
python manage.py db_failover --reset   # stop the server first; return to the primary
```

**SQLite** works with no setup: `db.backup.sqlite3` is refreshed within seconds of every change. Set `SQLITE_BACKUP_PATH` to a different disk to survive a disk failure. `--reset` copies the standby's data back over the primary and keeps the broken file as `db.failed-<time>.sqlite3`.

> To start over with an empty database, delete `db.backup.sqlite3` and `data/.db_failover` along with `db.sqlite3`. Otherwise PWMS treats the missing database as a failure.

**PostgreSQL** (version 12 or newer) needs a separately configured streaming replica. PostgreSQL keeps it current; PWMS promotes it after the primary remains unavailable for the configured grace period.

After creating the replication role, granting promotion permission in the application database, configuring the primary's replication authentication, and creating a base backup, point PWMS at the existing standby:

```env
POSTGRES_BACKUP_HOST=127.0.0.1
POSTGRES_BACKUP_PORT=5433
```

### Start the PostgreSQL standby from the PWMS backend (optional)

PWMS can start an **existing** PostgreSQL standby when the Django serving process starts, and retry startup if that standby process stops while the backend remains running. This avoids a separate Windows service or Task Scheduler task. It does not create a replica: the data directory must already have been populated with `pg_basebackup -R`, and it must contain `standby.signal`.

Set these values in `backend/.env` after creating and validating the standby:

```env
DB_BACKUP_ENABLED=True
POSTGRES_BACKUP_HOST=127.0.0.1
POSTGRES_BACKUP_PORT=5433

DB_BACKUP_AUTOSTART_STANDBY=True
POSTGRES_BIN_DIR=C:\\Program Files\\PostgreSQL\\18\\bin
POSTGRES_STANDBY_DATA_DIR=C:\\Users\\<your-user>\\PWMS_Postgres_Standby
POSTGRES_STANDBY_LISTEN_ADDRESSES=127.0.0.1
DB_STANDBY_START_TIMEOUT_SECONDS=30
DB_STANDBY_RESTART_INTERVAL_SECONDS=30
```

On Linux, set `POSTGRES_BIN_DIR` to the PostgreSQL `bin` directory and `POSTGRES_STANDBY_DATA_DIR` to the existing standby cluster directory. If `POSTGRES_BIN_DIR` is omitted, PWMS looks for `pg_ctl` on `PATH`. Leave `POSTGRES_STANDBY_LISTEN_ADDRESSES` blank to retain the cluster's configured `listen_addresses`.

The backend starts the standby only when there is no persistent failover marker and the standby endpoint is not already a PostgreSQL standby. It checks `pg_ctl status`, uses a startup lock to avoid duplicate starts across backend workers, writes the `pg_ctl` startup log under `backend/logs` by default, and verifies `pg_is_in_recovery()` through the configured standby connection. It never deletes a PID file, recreates a data directory, or starts an endpoint that is reachable but is not in recovery. Startup failures are logged and retried at `DB_STANDBY_RESTART_INTERVAL_SECONDS` while the backend remains running. Stopping Django does not stop PostgreSQL.

Keep `DB_BACKUP_AUTOSTART_STANDBY=False` when a service manager already owns the standby lifecycle. The opt-in backend manager is intended for a single PWMS serving deployment; it is not a distributed PostgreSQL cluster manager. On Windows, a login-only task also cannot guarantee startup before user sign-in or after a user session ends.

Check the configuration with:

```powershell
python manage.py db_failover
```

A healthy standby should report `Is a replica: True`, `Streaming now: True`, and `May be promoted: True`. Test standby startup and failover in an isolated environment before relying on it for production data.

After a PostgreSQL failover the standby **is** the primary and there is no spare. Do not restart the old server for PWMS. To recover, stop the backend, verify which server contains the newest committed data, and rebuild streaming replication from the promoted primary before resetting PWMS to the intended primary endpoint. Never point PWMS back at a stale former primary.

Limits: run one PWMS serving deployment. If PWMS runs on a different machine from the primary, a network cut between them can also trigger promotion. Two PostgreSQL instances on one machine do not protect against machine, power, or shared-disk failure.

### SQLite

The safest method — works even while the server is running (it respects WAL mode). From `backend/`:

```bash
python -c "import sqlite3,datetime; s=sqlite3.connect('db.sqlite3'); d=sqlite3.connect(f'backup-{datetime.date.today()}.sqlite3'); s.backup(d); d.close(); s.close()"
```

**Restore:** stop the server, replace `db.sqlite3` with the backup file (rename it), start the server.

### PostgreSQL

```bash
pg_dump -U pwms_user -h localhost -Fc pwms > pwms-backup.dump
pg_restore -U pwms_user -h localhost -d pwms --clean pwms-backup.dump
```

### Also keep a copy of

- `backend/.env` — stored somewhere private (it contains secrets)
- Your original Excel import workbooks

---

## 14 · Running the tests

Recommended before you modify any code.

**Backend** — from `backend/`, virtual environment active:

```bash
python manage.py test                        # everything
python manage.py test users portfolio -v 2   # RBAC + portfolio, verbose
python manage.py test mf_intelligence        # one app
```

The suite uses Django's test runner and a throw-away test database. `pytest` is not installed by `requirements.txt` and the repository has no pytest configuration. CI runs the same suite on SQLite and PostgreSQL 16.

**Frontend** — from `frontend/`:

```bash
npm test -- --watch=false    # Vitest, single run (as in CI)
npm run build
```

---

## 15 · Troubleshooting

Click a symptom to expand the fix.

### 🧰 Install and environment

<details>
<summary><b><code>python</code> or <code>pip</code> is not recognized</b></summary>

Python isn't on your PATH (reinstall and tick **Add python.exe to PATH**) or the terminal was opened before installing. Reopen the terminal, then:

```bash
python --version
python -m pip --version
```

If the wrong interpreter runs, make sure the virtual environment is active (`(venv)` in the prompt). Prefer `python -m pip` over bare `pip` when diagnosing interpreter mismatches.

</details>

<details>
<summary><b>PowerShell refuses to activate the virtual environment</b></summary>

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.\venv\Scripts\Activate.ps1
```

</details>

<details>
<summary><b><code>pip install</code> fails while building a package</b></summary>

Upgrade pip (`python -m pip install --upgrade pip`), make sure you're on a supported 64-bit Python (3.11 or 3.12), and on Linux install build tools (`sudo apt install build-essential python3-dev`). Re-run the install; read the _first_ error in the output, not the last.

</details>

<details>
<summary><b><code>npm install</code> or <code>npm start</code> fails / Node version errors</b></summary>

Check `node --version`. Use **Node 22 LTS**; Angular CLI 21 accepts `^20.19`, `^22.12` or `>=24`. The Angular CLI prints a clear message if Node is too old. If `ng` is "not recognized", you don't need it globally — use `npm start`, `npm run build`, or `npx ng ...`.

</details>

### ⚙️ Backend

<details>
<summary><b>Django says a module or app is missing</b></summary>

The virtual environment probably isn't active.

```bash
cd backend
# activate the venv, then:
python -m pip install -r requirements.txt
python manage.py check
```

</details>

<details>
<summary><b>Django says migrations are pending</b></summary>

```bash
cd backend
python manage.py migrate
```

</details>

<details>
<summary><b>Port 8000 (or 4200) is already in use</b></summary>

Stop the other process, or use another port. If you move the backend to 8001, update the target in `frontend/proxy.conf.json`. If you move the frontend (`npm start -- --port 4300`), ensure Django's CSRF/CORS settings match the browser origin and restart the backend as needed. With the same-origin Angular proxy, ordinary API calls go through the frontend origin.

</details>

<details>
<summary><b><code>database is locked</code> (SQLite)</b></summary>

SQLite allows one writer at a time. PWMS uses WAL mode and a busy-timeout, which help but can't eliminate contention. Common culprits: a database browser app holding the file open, or **two server processes** running at once. Close other tools, make sure only one backend is running, and consider [PostgreSQL](#10--optional-postgresql) for heavier use.

</details>

<details>
<summary><b>Log lines appear twice, or jobs seem to run twice</b></summary>

More than one backend process is running. Stop them all and start exactly one. The schedulers assume a single process.

</details>

<details>
<summary><b><code>Bad Request (400)</code> / <code>DisallowedHost</code> after setting <code>DEBUG=False</code></b></summary>

Add your host name or IP to `ALLOWED_HOSTS` in `backend/.env` and restart.

</details>

### 🌐 Frontend and connectivity

<details>
<summary><b>The browser can't connect / the frontend can't reach the backend</b></summary>

1. Confirm the backend is running by opening `http://127.0.0.1:8000/api/health/` directly.
2. Confirm `frontend/proxy.conf.json` exists and targets `http://localhost:8000`; confirm `frontend/angular.json` enables that proxy in the development serve configuration.
3. Keep `apiUrl: ''` in `frontend/src/environments/environment.ts` for this local proxy setup. In DevTools → Network, requests should go to `http://localhost:4200/api/...` and return the expected API response.
4. If you are opening the frontend from **another device**, this localhost-only proxy target will point to that device, not the backend machine. Configure a reachable backend/reverse-proxy address and the appropriate `CORS_ALLOWED_ORIGINS` / `CSRF_TRUSTED_ORIGINS` for that setup.
</details>

<details>
<summary><b>CORS error in the browser console</b></summary>

`CORS_ALLOWED_ORIGINS` must match the origin the browser uses **exactly** — scheme, host and port (`http://localhost:4200`, not `http://127.0.0.1:4200`). Fix `backend/.env` and **restart the backend**.

</details>

<details>
<summary><b>Login does nothing / "CSRF verification failed" / cookie not saved</b></summary>

- Use `http://localhost:4200` consistently — don't mix `localhost` and `127.0.0.1`.
- Make sure `CSRF_TRUSTED_ORIGINS` includes your frontend origin.
- For **local** development, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` and `SECURE_SSL_REDIRECT` must be `False` (or unset). If you copied `.env.example` unchanged, that's the cause — see [step 4.3](#43-create-your-env-file).
</details>

<details>
<summary><b>Endless redirects or a blank page behind a reverse proxy</b></summary>

Two usual suspects: the SPA fallback is missing (`try_files $uri $uri/ /index.html;` in nginx), or `SECURE_SSL_REDIRECT=True` while Django can't tell the request was HTTPS — see the warning in [section 11.4](#114-put-a-reverse-proxy-in-front).

</details>

### 🔑 Login, roles and visibility

<details>
<summary><b>I can't log in / there's no user yet</b></summary>

```bash
python manage.py createsuperuser
```

Forgot a password? An existing privileged user can reset it from **Settings → User Management → Reset Password**, or reset it directly:

```bash
python manage.py changepassword <username>
```

</details>

<details>
<summary><b>My first account isn't a System Owner</b></summary>

Promote it from the shell — see [step 4.6](#46-create-your-first-user).

</details>

<details>
<summary><b>A Viewer or Admin can't see or do something I expect</b></summary>

Check three things, in order:

1. **Role** — a Viewer is read-only (no imports, transaction edits, manual prices, tax settings or MF Intelligence sync) and can't manage users, by design.
2. **Family membership** — a user sees only the data of families they belong to. A brand-new account belongs to no family until a System Owner adds it in **Settings → Family Management**.
3. **Active family** — data screens show one family at a time. Check the header selector; it must show the family whose data you expect.
</details>

<details>
<summary><b>An Admin can't do something involving a Super User (or above)</b></summary>

By design. An Admin can only manage **Viewers**; a Super User can manage **Admins and Viewers**; only a System Owner can manage Super Users and System Owners. See the [permission matrix](./README.md#roles).

</details>

<details>
<summary><b>I can't create or edit families</b></summary>

Family Management is **System Owner only**.

</details>

<details>
<summary><b>The system won't let me change or demote a System Owner / my own role</b></summary>

Two intentional guards: nobody can change **their own** role, and the **last active System Owner** can never be demoted. Create or promote a second System Owner first if you need to change the first.

</details>

<details>
<summary><b>Dashboard numbers look wrong after sharing a family</b></summary>

Every figure is calculated for the **active family** only. Check the header selector first. Then look at **Settings → Logs** (Transaction Edit History, Transaction Uploads, Manual Prices) to see which change affected the numbers.

</details>

### 📈 Data and prices

<details>
<summary><b>Holdings look wrong after an import</b></summary>

Rebuild them from the transaction history. This recalculates every asset in that user's active family:

```bash
python manage.py rebuild_holdings --user-id <id>
```

</details>

<details>
<summary><b>A price is missing or stale</b></summary>

1. Watch `backend/logs/price_updates.log` for provider errors.
2. Force a refresh: `python manage.py update_market_prices` (stocks, ETFs, bonds, SGBs) or `python manage.py refresh_investment_amfi` (mutual-fund NAVs).
3. Yahoo Finance is an unofficial, rate-limited source and may temporarily fail or not recognise a symbol — set a **manual price** in **Settings → Logs → Manual Prices** or inline on **Portfolio** as a stop-gap.
</details>

<details>
<summary><b>Nifty 50 indexed-performance chart is sparse</b></summary>

PWMS does not intentionally draw a five-point/annual-point Nifty line. The benchmark service validates both **date coverage** and **historical row density**. If NSE returns a sparse response, it falls back to smaller historical windows. The thresholds are controlled by `benchmarks.minimum_history_rows` and `benchmarks.minimum_daily_coverage_ratio` in `backend/config/pwms_config.json`.

For a Mutual Fund comparison, the Watch List benchmark endpoint also checks the fund's AMFI master history. If an older Watch List entry only has `1M/3M/6M/1Y/3Y/5Y` anchor snapshots, the endpoint automatically prepares the selected period's actual AMFI NAV history before calculating the indexed chart.

If the chart remains sparse after a backend restart, run `python manage.py prepare_watchlist_benchmark_chart`, inspect `backend/logs/watchlist.log` and `backend/logs/application.log` for AMFI/NSE request errors, and confirm the machine can reach `www.amfiindia.com` and `www.niftyindices.com`.

</details>
<details>
<summary><b>Mutual-fund NAVs are missing</b></summary>

```bash
python manage.py fetch_amfi_nav
```

Confirm the machine can reach the AMFI website, then check `backend/logs/mutual_funds.log` and `backend/logs/price_updates.log` for errors. The investment AMFI scheduler refreshes NAVs for held ISINs every 30 minutes and prefetches missing historical coverage required by MIS (`python manage.py refresh_investment_amfi` does the same once). For a one-off historical backfill, use the dated command shown in [section 8.1](#81--mis-historical-market-data-preparation).

</details>

<details>
<summary><b>The Excel import fails or imports nothing</b></summary>

Make sure one worksheet has a header row with every required column (`Family Name` or `Family Member`, `Asset Class`, `Sub Class`, `Asset Name`, `Underlying`, `Advisors`, `ISIN`, `Date`, `Trans. Type`, `Quantity`, `Price`, `Amount`). Sheet names and header positions do not matter, and a summary sheet is optional. Start from the template in **Settings → Logs → Transaction Uploads**. The importer must run as Admin or above with an active family. The error message, and the failed rows listed under **Settings → Logs → Transaction Uploads**, show which row or column was rejected.

</details>

### 📰 News and AI

<details>
<summary><b>The Portfolio News page is empty</b></summary>

```bash
cd backend
python manage.py check
python manage.py migrate
python manage.py monitor_portfolio_news
```

Read the printed counts. Common reasons for zero alerts: the user has no active (non-zero-quantity) holdings in an active family, no recent matching news exists (the default look-back is 3 days), the article never names the holding (sector/macro stories are hidden unless `news.allow_sector_context` is `true`), or every candidate article was already processed in an earlier run. Portfolio News uses a local rule-based analyzer and needs no Gemini key. Logs are in `backend/logs/news.log`.

</details>

<details>
<summary><b>AI Chat doesn't answer / "GEMINI_API_KEY is not configured on the backend."</b></summary>

Make sure `backend/.env` has `GEMINI_API_KEY=...` (or `GOOGLE_API_KEY=...`), then **restart the backend**. `GEMINI_MODEL` selects the model (default `gemini-3.6-flash`). Messages are limited to 4,000 characters. Only AI Chat calls Gemini; Portfolio News does not.

Check your token usage any time with `python manage.py gemini_usage` (add `--days 7` to change the window).

</details>

<details>
<summary><b>The MF Intelligence page is empty or a sync ends as "partial"</b></summary>

Run a first sync from `backend/`:

```bash
python manage.py sync_mf_intelligence --category multi-cap
```

Then check the printed `Sync success|partial|failed` line and the listed errors, and `backend/logs/application.log`. A `partial` run stored whatever succeeded; run it again to fill the gaps. Only Admin or above can start a sync from the page. See [section 8.3](#83--mf-intelligence-data).

</details>

<details>
<summary><b>No browser push notification, even though an alert shows on the Portfolio News page</b></summary>

Check these in order:

1. `WEB_PUSH_VAPID_PUBLIC_KEY` and `WEB_PUSH_VAPID_PRIVATE_KEY` are present in `backend/.env`.
2. Django was restarted after changing `.env`.
3. Browser notification permission is **Allowed** for the PWMS origin.
4. DevTools → **Application → Service Workers** shows `/push-sw.js` registered.
5. The Django shell shows an enabled `PushSubscription` for your user.
6. The alert is **newly created** and has **Critical** or **High** notification tier. Lower tiers are intentionally not pushed.
7. For production, the frontend is served over **HTTPS**.

If these are correct, inspect `backend/logs/news.log` for Web Push delivery errors. A 404/410 from the push provider causes the stale subscription to be disabled automatically.</details>

### 🗄️ Database

<details>
<summary><b>I accidentally deleted <code>db.sqlite3</code></b></summary>

If it held real data, restore from a backup ([section 13](#13--backups-and-restore)). For a fresh empty database:

```bash
cd backend
python manage.py migrate
python manage.py createsuperuser
```

Then re-import your data.

</details>

---

## 16 · Cheat sheet

### Where things live

| What                                | Where                                             |
| ----------------------------------- | ------------------------------------------------- |
| Backend settings                    | `backend/.env` (template: `backend/.env.example`) |
| SQLite database                     | `backend/db.sqlite3`                              |
| Logs                                | `backend/logs/` (`application.log`, `errors.log`, `price_updates.log`, `news.log`, …) |
| MF Intelligence / scheduler settings | `backend/config/pwms_config.json`               |
| Every command, explained            | [`commands.md`](./commands.md)                    |
| Frontend API URL (dev)              | `frontend/src/environments/environment.ts`        |
| Frontend API URL (production build) | `frontend/src/environments/environment.prod.ts`   |
| Authorization rules                 | `backend/users/permissions.py`                    |

### First-time setup, start to finish

```powershell
# Windows PowerShell
git clone https://github.com/avviiiral/Personal_Wealth_Monitoring_System.git
cd Personal_Wealth_Monitoring_System

cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

@"
DEBUG=True
GEMINI_API_KEY=paste-your-key-here
"@ | Set-Content .env

python manage.py migrate
python manage.py check
python manage.py createsuperuser
python manage.py runserver
```

```bash
# macOS / Linux
git clone https://github.com/avviiiral/Personal_Wealth_Monitoring_System.git
cd Personal_Wealth_Monitoring_System

cd backend
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

printf 'DEBUG=True\nGEMINI_API_KEY=paste-your-key-here\n' > .env

python manage.py migrate
python manage.py check
python manage.py createsuperuser
python manage.py runserver
```

In a **second terminal**:

```bash
cd Personal_Wealth_Monitoring_System/frontend
npm ci
npm start
```

Open **http://localhost:4200/login** and sign in with the account you just created.

### Commands you'll reuse

| Goal                   | Command (from `backend/`)                          |
| ---------------------- | -------------------------------------------------- |
| Start the backend      | `python manage.py runserver`                       |
| Apply database changes | `python manage.py migrate`                         |
| Health check           | `python manage.py check`                           |
| Create a user          | `python manage.py createsuperuser`                 |
| Reset a password       | `python manage.py changepassword <username>`       |
| Refresh prices now     | `python manage.py update_market_prices`            |
| Refresh MF NAVs now    | `python manage.py refresh_investment_amfi`         |
| Refresh AMFI master    | `python manage.py fetch_amfi_nav`                  |
| Run a news pass now    | `python manage.py monitor_portfolio_news`          |
| Rebuild holdings       | `python manage.py rebuild_holdings --user-id <id>` |
| Execute due SIPs       | `python manage.py execute_sips --user-id <id>`     |
| Run the daily refresh  | `python manage.py run_scheduled_refresh`           |
| Sync MF Intelligence   | `python manage.py sync_mf_intelligence`            |
| Gemini usage summary   | `python manage.py gemini_usage`                    |
| Run backend tests      | `python manage.py test`                            |

---

## 17 · Reset or uninstall

**Fresh start, keep the code** — delete the database and rebuild it (this **erases all data**):

```bash
cd backend
# delete db.sqlite3, then:
python manage.py migrate
python manage.py createsuperuser
```

**On PostgreSQL**, stop the backend, take a `pg_dump` backup ([section 13](#13--backups-and-restore)), and use the reset command instead. It empties every table except `django_migrations`, including **all user accounts**, and keeps the schema, so no `migrate` is needed:

```bash
cd backend
python manage.py pwms_reset_database --dry-run      # see which tables would be emptied
python manage.py pwms_reset_database --check-only   # run it and roll back, to prove it works
python manage.py pwms_reset_database                # real reset: type RESET PWMS DATA when asked
python manage.py createsuperuser
```

The command refuses to run on SQLite. Files under `backend/data/` and `backend/logs/` are not removed. Details: [commands.md](./commands.md#pwms_reset_database-destructive-postgresql-only).

**Remove local installs** (safe; they are recreated by the setup steps):

| Delete                   | Recreated by                                                      |
| ------------------------ | ----------------------------------------------------------------- |
| `backend/venv/`          | [Step 4.1](#41-create-and-activate-a-virtual-environment) and 4.2 |
| `frontend/node_modules/` | `npm ci`                                                          |

**Remove everything** — deactivate the virtual environment (`deactivate`) and delete the project folder.

---

<div align="center">

**Stuck?** Check the [Troubleshooting](#15--troubleshooting) section, then read `backend/logs/errors.log` and `backend/logs/application.log` — they usually name the problem.

[← Back to the README](./README.md) &nbsp;·&nbsp; [⬆ Back to top](#-pwms-setup-guide)

</div>

## News Agent regression checks

Run these commands from the `backend/` directory after changing News Agent behavior:

```bash
python manage.py test portfolio_news filing_intelligence
python manage.py test
```

The focused command checks the News Agent and exchange-filing packages; the full suite checks for backend regressions. The repository has no pytest configuration, so use Django's test runner. Passing tests do not establish that live RSS feeds, external providers, credentials, or deployment-specific schedules are currently healthy.

For design notes and known heuristic limitations, see [News Agent intelligence audit](docs/NEWS_AGENT_INTELLIGENCE_AUDIT.md) and [portfolio news calculation notes](docs/PORTFOLIO_NEWS_CALCULATION.md).
