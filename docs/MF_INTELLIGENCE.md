# Mutual Fund Intelligence

Category-level analytics for every SEBI mutual fund category, modelled on the
Nexedge "Multi Cap Intelligence" report but generated for every category in the
CharlieAlpha catalogue from data stored in the PWMS database.

Page: **Portfolio → MF Intelligence** (`/mf-intelligence`).
Backend app: `backend/mf_intelligence`. API prefix: `/api/mf-intelligence/`.
Frontend: `frontend/src/features/mf-intelligence/` and
`frontend/src/core/services/mf-intelligence-api.service.ts`.

## Data sources

| Data | Source | Refresh rule |
| --- | --- | --- |
| Category catalogue and scheme master | CharlieAlpha `GET /v1/mf/categories`, `GET /v1/mf/schemes` | every sync |
| Risk / return metrics for 1Y, 3Y, 5Y, 10Y (CAGR, rolling-return distribution, SIP XIRR, volatility, beta, alpha, Sharpe, Sortino, information ratio, capture ratios, drawdown), category medians, TER, quarterly average AUM | `GET /v1/mf/metrics-by-cat/{slug}` (one call per category) | every sync |
| NAV history → 1W…10Y, YTD, since-inception and calendar-year returns, month-end NAV | `GET /v1/mf/hnav/{code}` | once per day per scheme |
| Portfolio disclosure, asset allocation, changes vs previous disclosure | `GET /v1/mf/holdings/{code}?change=yes` | when older than 7 days |
| Quarterly average AUM history | `GET /v1/mf/aum/{code}` | when older than 30 days |
| Benchmarks (22 indices) | `GET /v1/benchmark/list`, `GET /v1/benchmark/hnav/{slug}` | once per day |
| Large / Mid / Small cap list | AMFI `AverageMarketCapitalization<DD><Mon><YYYY>.xlsx` | when a newer half-year is published |

CharlieAlpha is public, unauthenticated and limited to 50 requests per 10
seconds. The client stays at 40 per 10 seconds (configurable) and retries
429 / 5xx responses. Requests carry only category slugs, AMFI scheme codes and
benchmark slugs, never portfolio data.

If the AMFI workbook cannot be downloaded, stocks held by NIFTY 100 trackers are
treated as Large Cap and NIFTY Midcap 150 trackers as Mid Cap (other Indian
equities as Small Cap). The page says when this proxy is in use.

## What is stored

All tables are market-wide reference data (no owner or family columns):
`MFCategory`, `MFScheme` (scheme facts + computed returns), `MFSchemeMetric`
(30 metrics × 4 horizons), `MFCategoryMedian`, `MFNavMonthly`,
`MFHoldingSnapshot` + `MFHolding` (every disclosure kept, so trends build up),
`MFAumHistory`, `MFBenchmark` + `MFBenchmarkMonthly`, `MFStockClassification`
and `MFSyncRun` (audit of every sync). Daily NAV is fetched on each sync but only
month-end values are stored; computed values use four decimal places and the
page shows two.

## Running a sync

```bash
cd backend
python manage.py migrate
python manage.py sync_mf_intelligence --category multi-cap      # one category, about 1 minute
python manage.py sync_mf_intelligence                           # all categories, Regular plans, ~25-30 minutes
python manage.py sync_mf_intelligence --plan Both               # Regular and Direct NAV
python manage.py sync_mf_intelligence --force                   # ignore freshness rules
python manage.py import_mf_cap_classification                   # download the newest AMFI cap list
python manage.py import_mf_cap_classification --file AverageMarketCapitalization30Jun2026.xlsx
```

The durations are rough and depend on the API and your connection.

`sync_mf_intelligence` options:

| Option | Meaning |
| --- | --- |
| `--category SLUG` | Category to sync; repeatable. Default: every category. |
| `--plan Regular\|Direct\|Both` | Plans whose NAV, holdings and AUM are fetched (default `Regular`). ETF categories always use their single plan. |
| `--force` | Refetch even if data is still fresh. |
| `--limit N` | Fetch at most N funds (testing aid). |
| `--workers N` | Concurrent fetch threads (default `fetch_workers`, 4). |
| `--skip-nav`, `--skip-holdings`, `--skip-aum`, `--skip-benchmarks`, `--skip-cap-list` | Leave out a step. Category metrics are always refreshed. |

Every run, from the command, the page or the scheduler, is recorded in
`MFSyncRun` with its status (`running`, `success`, `partial` or `failed`),
stats and up to 200 errors. The command prints the first 20 errors. A run left
`running` for more than `stale_run_hours` (6) is marked failed when the next
sync starts. Only one sync runs per process at a time (an in-process lock, not
a database lock). Log lines go to `backend/logs/application.log`.

Admins (and above) can also start a sync from the page; Viewers can only read.
Holdings are fund-level disclosures shared by Regular and Direct plans. For a
selected plan, the dashboard compares its snapshot with the matching opposite-plan
scheme (same category, AMC and plan/option-free name) and uses the newest available
disclosure. The `holdings_from_code` field identifies a sibling source when used.
The default sync fetches Regular; use `--plan Both` to refresh both plan variants.

## API

All endpoints need a signed-in user.

| Method | Endpoint | Notes |
| --- | --- | --- |
| GET | `/api/mf-intelligence/categories/` | Category groups, per-category sync state, latest run |
| GET | `/api/mf-intelligence/categories/<slug>/dashboard/` | Query: `plan` (`Regular`/`Direct`), `horizon` (`1Y`, `3Y`, `5Y`, `10Y`; default `3Y`), `benchmark` (slug) |
| GET | `/api/mf-intelligence/schemes/<amfi_code>/` | Scheme detail; query `benchmark` |
| POST | `/api/mf-intelligence/sync/` | Admin or above. Body: `category` (optional slug), `plan` (`Regular`, `Direct` or `Both`), `force`. Starts a background thread and returns 202 (`started`, or `already_running`) |
| GET | `/api/mf-intelligence/sync/status/` | `running` flag and the latest run |

An optional daily sync is off by default. Enable it in
`backend/config/pwms_config.json` (or `PWMS_CONFIG_OVERRIDES`):

```json
"mf_intelligence": { "auto_sync_enabled": true, "auto_sync_time": "05:30", "auto_sync_plans": ["Regular"] }
```

`auto_sync_categories` (default `[]`, meaning all) limits the scheduled sync to
some category slugs. The scheduler starts with the other in-process
schedulers (under `runserver` or a WSGI/ASGI server), so each server process
runs its own daily sync. Restart Django after changing the setting.

Other `mf_intelligence` settings: `base_url`, `timeout_seconds` (45),
`max_retries` (3), `max_requests_per_window` (40), `rate_window_seconds` (10),
`fetch_workers` (4), `holdings_refresh_days` (7), `aum_refresh_days` (30),
`stale_run_hours` (6) and `amfi_cap_list_url_template`.

## Calculation notes

- Returns: up to 6M and YTD are absolute; 1Y and longer cover N × 365 days and are
  annualised (CAGR), matching CharlieAlpha's trailing CAGR for the same NAV date.
- Calendar years appear only when the fund has a value at both year ends.
- Category average = simple mean of the funds shown (one plan); the API's
  category median covers all plans and is shown alongside where useful.
- Quant Score (computed in PWMS, not an API field): each fund receives a weighted
  mean of its component percentile ranks within the selected plan's peer group for
  the selected horizon — returns 25%, Sortino 25%, rolling-return P25 20%, downside
  protection 20%, and TER 10%; at least three components are required. Higher
  returns, Sortino and rolling-return P25 score better; lower downside capture,
  max drawdown (less negative) and TER score better.
- Category reference Quant Score: first calculate the arithmetic mean of each raw
  component metric across the funds shown, then rank that synthetic category-average
  value against those same peers using the component's scoring direction. Downside
  protection is the mean of the category-average downside-capture rank (lower is
  better) and max-drawdown rank (less negative is better). The category total uses
  the same component weights and minimum-component rule. It is not the arithmetic
  mean of the funds' percentile component scores: averaging those peer ranks is
  structurally centred near 50 and hides skew in the underlying metrics. Individual
  fund scores and ranks are not changed by this category-reference calculation.
- Calmar = horizon CAGR ÷ |horizon max drawdown|.
- Sector style (Cyclical / Defensive / Sensitive) follows the AMFI industry map in
  `mf_intelligence/constants.py`. Fixed-income maturity is read from dates printed
  in disclosure names; issuer type from the ISIN.
- Manager activity compares each fund's last two disclosures; weight changes
  include price drift.

The reference report's EDGE score, P/E, P/B, turnover, exit load, fund manager
and price-return attribution have no source in the CharlieAlpha API, so they are
not shown rather than estimated.
