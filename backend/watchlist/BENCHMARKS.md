# Watch List benchmarks

Watch List comparison charts use the benchmarks in `BenchmarkPerformanceService` (`watchlist/services/benchmark.py`), configured under `benchmarks` in `backend/config/pwms_config.json`:

| Benchmark | Series | Source |
| --- | --- | --- |
| Nifty 50, Nifty 100, Nifty Mid Cap 150, Nifty Small Cap 250 | Total Return Index (TRI) | NSE Indices (`niftyindices.com`), `benchmarks.nifty_tri_urls` and `benchmarks.nifty_tri_indices` |
| BSE 500 | BSE 500 TRI (`BSE500T`) | See [BSE 500 source order](#bse-500-source-order) below |

All series are stored once, for every user, in `BenchmarkMasterPoint`. Chart requests only read stored history and never download from a provider while the user waits.

## How the history is kept current

- **At start-up** (under `manage.py runserver` only), the Watch List worker calls `BenchmarkPerformanceService.ensure_benchmark_master_history()`. It covers the 5-year period plus 31 days. A benchmark is downloaded only when stored coverage is short: fewer than `max(minimum_history_rows, days × minimum_daily_coverage_ratio)` rows, or first/last dates more than 10 days from the requested range.
- **Daily**, at the next 06:00 IST and then 24 hours after each run, the same worker repeats that check and then refreshes the Watch List universe.
- **On demand**: `python manage.py prepare_watchlist_benchmark_chart` prepares the same benchmark history and the AMFI NAV history of watch-listed funds. Run it, or your own scheduler, when the backend runs under Waitress or Uvicorn, because the Watch List worker starts only under `runserver`.
- `run_scheduled_refresh` refreshes the Watch List universe and performance snapshots, but not benchmark history. There is no `BenchmarkDataRefreshService` and no `load_bse500` command.

## BSE 500 source order

`BenchmarkPerformanceService._bse_series()` tries these in order and uses the first one that covers the whole requested period at daily density:

1. **Local file** at `WATCHLIST_BENCHMARK_BSE500_FILE` (default `backend/watchlist/data/bse500_tri.csv`). It is used only if the path is a regular file. Stored with source `BSE500T_FILE`.
2. **BSE historical endpoint.** If `WATCHLIST_BENCHMARK_BSE500_URL` is set, that URL is read as a CSV export. Otherwise `benchmarks.bse_api` (`ProduceCSVForDate/w`) is queried with `strIndex=BSE500T` in annual windows. If that response names its index, it must be the BSE500T (TRI) series. Stored with source `BSE500T_OFFICIAL`.
3. **AMFI NAV proxy**: the NAV history of the ICICI Prudential BSE 500 ETF (AMFI scheme `benchmarks.bse_tri_amfi_scheme_code`, `143247`), which tracks BSE 500 TRI. Stored with source `BSE500_TRI_PROXY_AMFI_NAV`.
4. **Listed ETF proxies**: adjusted closes of `benchmarks.bse_tri_proxy_tickers` (`BSE500IETF.NS`, `HDFCBSE500.NS`) from Yahoo Finance. Stored with source `BSE500_TRI_PROXY`.

If none of them has complete coverage, the benchmark is reported as unavailable with the reason from each source. No values are interpolated or invented.

Sources 3 and 4 are fund proxies, not the official index level: an ETF's NAV or price includes expenses and tracking difference.

## Validation

- Provider responses are checked for sufficient history before they are stored. They need at least `max(benchmarks.minimum_history_rows, days × benchmarks.minimum_daily_coverage_ratio)` distinct dates (defaults 20 and 0.5), and the first and last dates must be within 10 days of the requested range. A sparse response, such as a handful of annual points, is rejected rather than charted.
- The CSV loader needs a date column (`Date`, `Index Date`, `Trade Date` or `Trading Date`) and a value column (`Close`, `Close Value`, `Index Value`, `Index Level` or `Value`). It rejects missing values, invalid dates, non-positive values, duplicate dates and dates that are not strictly increasing.

## Configuration

| Setting | Where | Default |
| --- | --- | --- |
| `WATCHLIST_BENCHMARK_BSE500_FILE` | `backend/.env` | `backend/watchlist/data/bse500_tri.csv` |
| `WATCHLIST_BENCHMARK_BSE500_URL` | `backend/.env` | empty (use `benchmarks.bse_api`) |
| `benchmarks.*` (URLs, timeouts, proxies, coverage thresholds, period days) | `backend/config/pwms_config.json` or `PWMS_CONFIG_OVERRIDES` | see the file |

Comparison periods are 1M, 3M, 6M, 1Y, 3Y and 5Y (`benchmarks.period_days`: 31, 92, 184, 365, 1095 and 1825 days).
