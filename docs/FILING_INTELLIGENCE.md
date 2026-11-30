# PWMS Exchange Filing Intelligence

Exchange filing intelligence is integrated into the existing Portfolio News alert and notification path. Filings are stored separately, then matched to existing investments.Asset records, portfolio holdings, and existing Watch List entries before an existing PortfolioNewsAlert is created.

## Official source verification

As of 3 October 2026, the exchanges expose corporate filing information through their official sites/data products:

- NSE: the official Corporate Filings / Announcements pages expose current announcements and a CSV download control. NSE also documents an End of Day Corporate Announcement data product delivered via SFTP.
- BSE: the official BSE market-data portal lists Corporate Data with API delivery covering corporate announcements, while BSE's information-products documentation describes corporate announcements as a subscribed data product.

Production source links: NSE Corporate Filings / Announcements: https://www.nseindia.com/companies-listing/corporate-filings-announcements ; NSE Corporate Data subscription: https://www.nseindia.com/static/market-data/corporate-data-subscription ; BSE Market Data / Self Data Feed: https://marketdata.bseindia.com/ ; BSE Information Products: https://www.bseindia.com/downloads1/Information_Products_Pricing_Sheet.pdf

The deployment consequence is that PWMS should not hard-code a reverse-engineered NSE/BSE website API and should not bypass CAPTCHA, anti-bot controls, authentication, or other exchange protections. The production feed must be one that the deployment is authorized to consume.

### NSE

NSE's current official Corporate Data page documents an End of Day Corporate Announcement product delivered through SFTP after 8:00 PM IST. The current PWMS provider is deliberately HTTP/CSV/JSON based, so use an authorized HTTP(S) mirror/gateway that receives the NSE licensed feed, or add a dedicated SFTP adapter once the exact NSE feed specification and credentials are available.

Do not substitute an unofficial nseindia.com API endpoint for the licensed feed in production. The public Corporate Filings page is useful for manual verification, but that is different from a supported production data contract.

### BSE

BSE's official data-feed materials identify Corporate Data as an API product containing corporate announcements. The BSE portal directs customers through registration/KYC and data-plan selection. Production PWMS configuration should therefore use the API/feed endpoint and credentials supplied under the BSE data agreement.

The repository's provider already accepts JSON or CSV records, so no alternate alert/matching architecture is required.

## Provider boundary

NSE and BSE expose corporate filing/data products through official exchange channels. PWMS does not bypass CAPTCHA, anti-bot controls or authentication. What the code does today (`filing_intelligence/providers/official.py`):

- **NSE.** By default, `NSEFilingProvider` opens the public Corporate Filings page (`https://www.nseindia.com/companies-listing/corporate-filings-announcements`) to get the normal website session, then reads `https://www.nseindia.com/api/corporate-announcements?index=equities` for the requested date range. If `EXCHANGE_FILING_FEED_URL_NSE` is set, that configured feed is used instead. The public endpoint is not a licensed data contract; use an authorised feed in production.
- **BSE.** `BSEFilingProvider` reads only `EXCHANGE_FILING_FEED_URL_BSE`. Without it, a BSE run fails with "BSE filing feed is not configured", which is counted as a provider failure.

A configured feed is requested with `?from=<ISO timestamp>` and may return JSON or CSV records with common field names. Rows without a publication timestamp are skipped. If one exchange fails, it is logged as a provider failure and the other exchange continues.

## Production configuration

Add the approved feed URLs to backend/.env:

    EXCHANGE_FILING_FEED_URL_NSE=<approved-NSE-HTTP-feed-or-authorized-mirror>
    EXCHANGE_FILING_FEED_URL_BSE=<approved-BSE-API-or-feed-endpoint>
    NEWS_CORPORATE_FILINGS_ENABLED=True
    NEWS_NSE_FILINGS_ENABLED=True
    NEWS_BSE_FILINGS_ENABLED=True
    FILING_INTELLIGENCE_ENABLED=True

All four switches default to true in the code when unset (`backend/.env.example` sets `FILING_INTELLIGENCE_ENABLED=False`). They control only the scheduled ingestion, not the `ingest_exchange_filings` command.

The placeholders are intentional. There is no single universally valid public production URL that PWMS can safely claim for both exchanges without the corresponding exchange data entitlement/feed contract.

After configuring the feeds:

    cd <path-to-repository>\backend
    python manage.py check
    python manage.py ingest_exchange_filings --exchange=nse --hours=24 --dry-run
    python manage.py ingest_exchange_filings --exchange=bse --hours=24 --dry-run
    python manage.py ingest_exchange_filings --hours=24

Expected dry-run behavior: filings_fetched > 0 when the feed contains filings in the requested window; duplicates counts filings already stored; filings_stored = 0, matched = 0 and alerts_created = 0 because a dry run only fetches, de-duplicates and classifies (each classification is written to the log). Security and portfolio matching run only in a real run.

For the real run, filings_stored and alerts_created may be greater than zero when filings match securities in the user's portfolio/watchlist.

## Processing flow

Provider -> normalization -> exchange/external-id or content-hash deduplication -> security matching -> portfolio/watchlist matching -> deterministic rule engine -> severity -> existing PortfolioNewsAlert -> existing notification bell and Portfolio News UI.

Unmatched filings are retained with UNMATCHED processing status.

## Rule engine

The rule engine is deterministic and contextual. It distinguishes confirmed events from phrases such as risk of fraud and alleged fraud. Severity values are INFO, LOW, MEDIUM, HIGH and CRITICAL. The classification reason is stored with the filing so the result is auditable.

Filing alerts are factual. The UI explicitly identifies them as EXCHANGE FILING and does not generate buy/sell or price-prediction claims.

## Commands

    python manage.py ingest_exchange_filings --hours=24
    python manage.py ingest_exchange_filings --exchange=nse --hours=24 --dry-run
    python manage.py diagnose_corporate_filings --hours=24 --limit=10

- `--exchange` takes `nse` or `bse` and can be repeated; without it both exchanges run. `--hours` defaults to 24.
- Dry-run performs provider fetch, de-duplication and classification without creating Filing or PortfolioNewsAlert rows.
- The command prints `filings_fetched`, `filings_stored`, `duplicates`, `matched`, `alerts_created`, `provider_failures` and `unmatched`.
- `diagnose_corporate_filings` is read-only. It compares stored filings with active STOCK/ETF assets, holdings, watch lists and existing alerts, and prints unmatched examples.
- Logs go to `backend/logs/filings.log`.

See [commands.md](../commands.md#29-portfolio-news-filings-and-web-push) for every option.

## Background processing

The existing PortfolioNewsScheduler remains the scheduler. After each Portfolio News run (every `NEWS_MONITOR_INTERVAL` seconds, 180 by default), it ingests filings for the last 24 hours when `NEWS_CORPORATE_FILINGS_ENABLED` and `FILING_INTELLIGENCE_ENABLED` are true. NSE is included when `NEWS_NSE_FILINGS_ENABLED` is true. BSE is included only when `NEWS_BSE_FILINGS_ENABLED` is true **and** `EXCHANGE_FILING_FEED_URL_BSE` is set; otherwise the scheduler logs that BSE is skipped. No second scheduler is introduced.

Stored filings are also an input to corporate-action monitoring: `python manage.py monitor_corporate_actions --source filings` (or `--source both`) derives bonus, split, dividend and similar actions from them.

## AI

No Gemini/OpenAI key is required. The deterministic rule engine is the production default. A future FilingAnalysisProvider can be inserted for ambiguous/material cases only, without changing ingestion, matching, storage, or notification contracts.

## Channels

In-app/browser notification behavior is inherited from PortfolioNewsAlert. Email/WhatsApp are not fabricated or required by this implementation.
