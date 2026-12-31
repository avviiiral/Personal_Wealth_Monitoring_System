# BSE 500 benchmark data

This directory holds the optional local BSE 500 Total Return Index file used by the Watch List.

- **Default path:** `backend/watchlist/data/bse500_tri.csv`. Change it with `WATCHLIST_BENCHMARK_BSE500_FILE` in `backend/.env`.
- **Optional.** When the file is missing, PWMS falls back to the BSE historical endpoint (`BSE500T`), then to the ICICI Prudential BSE 500 ETF's AMFI NAV history, then to listed BSE 500 ETF prices. A local file is useful when you have a licensed BSE 500 TRI export. See [../BENCHMARKS.md](../BENCHMARKS.md).
- **Not committed.** The repository's `.gitignore` excludes `*.csv`, so a file you place here stays local.

Put only the BSE 500 **TRI** series in this file, never the BSE 500 price index.

Expected CSV shape:

    Date,Close
    2021-01-01,12345.67
    2021-01-04,12380.12

Accepted header names: `Date`, `Index Date`, `Trade Date` or `Trading Date` for the date, and `Close`, `Close Value`, `Index Value`, `Index Level` or `Value` for the level. The loader rejects missing values, invalid dates, non-positive values, duplicate dates and dates that are not strictly increasing. Weekends and holidays should simply be absent, matching the source export.

The file is used only if it covers the whole requested period at daily density (`benchmarks.minimum_history_rows` and `benchmarks.minimum_daily_coverage_ratio` in `pwms_config.json`). Otherwise the next source is tried.
