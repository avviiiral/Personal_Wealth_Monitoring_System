import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from decimal import Decimal, DecimalException, InvalidOperation

import requests
from django.db.models import OuterRef, Subquery
from django.utils import timezone

from config.pwms_config import get as get_pwms_config

from watchlist.models import InvestmentProduct, PerformanceSnapshot, ProductType


logger = logging.getLogger(__name__)


class AMFIPerformanceService:
    """Backfill Watch List MF performance from AMFI historical NAV data.

    AMFI's history endpoint supports date ranges of up to 90 days. The service
    therefore requests only small windows around the required return dates,
    stores the actual NAV observations, and calculates metrics from those
    observations. Missing history is left as null rather than estimated.
    """

    AMFI_CONFIG = get_pwms_config("providers", "amfi_performance", {})
    HISTORY_URL = AMFI_CONFIG.get("history_url", "")
    SOURCE = "AMFI"
    WINDOW_DAYS = AMFI_CONFIG.get("window_days", 15)
    PERIODS = tuple(tuple(item) for item in AMFI_CONFIG.get("periods", []))
    ANNUAL_DAYS = Decimal(str(AMFI_CONFIG.get("annual_days", 365.2425)))

    @staticmethod
    def _is_idcw_option(option):
        normalized = str(option or "").strip().upper()
        return "IDCW" in normalized

    @staticmethod
    def _decimal(value):
        if value in (None, "", "-"):
            return None
        try:
            return Decimal(str(value).replace(",", "").strip())
        except (InvalidOperation, ValueError, TypeError):
            return None

    @staticmethod
    def _subtract_months(value, months):
        year = value.year
        month = value.month - months
        while month <= 0:
            year -= 1
            month += 12
        if month in {4, 6, 9, 11}:
            day = min(value.day, 30)
        elif month == 2:
            leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
            day = min(value.day, 29 if leap else 28)
        else:
            day = min(value.day, 31)
        return date(year, month, day)

    @classmethod
    def parse_history(cls, text):
        """Parse AMFI historical NAV text across supported column layouts.

        AMFI has changed the historical report layout. The current report is:
        Scheme Code;NAV Name;Plan;Option;ISIN Div Payout/ISIN Growth;
        ISIN Div Reinvestment;Net Asset Value;Date

        Older reports used the ISIN fields immediately after the scheme name
        and placed NAV at column 5. Detect the column positions from the
        header so either layout remains parseable.
        """
        records = []
        positions = {
            "name": 1,
            "plan": None,
            "option": None,
            "isin": 2,
            "isin2": 3,
            "nav": 4,
            "date": 7,
        }

        for raw_line in text.splitlines():
            parts = [str(part).strip().replace("\ufeff", "") for part in raw_line.split(";")]
            normalized = [part.lower() for part in parts]

            if normalized and normalized[0] == "scheme code":
                try:
                    positions["name"] = normalized.index("nav name")
                except ValueError:
                    try:
                        positions["name"] = normalized.index("scheme name")
                    except ValueError:
                        pass
                try:
                    positions["plan"] = normalized.index("plan")
                except ValueError:
                    positions["plan"] = None
                try:
                    positions["option"] = normalized.index("option")
                except ValueError:
                    positions["option"] = None
                try:
                    positions["isin"] = normalized.index("isin div payout/isin growth")
                except ValueError:
                    pass
                try:
                    positions["isin2"] = normalized.index("isin div reinvestment")
                except ValueError:
                    pass
                try:
                    positions["nav"] = normalized.index("net asset value")
                except ValueError:
                    pass
                try:
                    positions["date"] = normalized.index("date")
                except ValueError:
                    pass
                continue

            if len(parts) <= positions["date"] or not parts[0].isdigit():
                continue
            nav = cls._decimal(parts[positions["nav"]])
            if nav is None:
                continue
            try:
                nav_date = datetime.strptime(parts[positions["date"]], "%d-%b-%Y").date()
            except (ValueError, TypeError):
                continue
            records.append(
                {
                    "scheme_code": parts[0],
                    "name": parts[positions["name"]],
                    "plan": parts[positions["plan"]] if positions["plan"] is not None else None,
                    "option": parts[positions["option"]] if positions["option"] is not None else None,
                    "isin": parts[positions["isin"]] if parts[positions["isin"]] not in {"", "-"} else None,
                    "isin2": parts[positions["isin2"]] if parts[positions["isin2"]] not in {"", "-"} else None,
                    "nav": nav,
                    "date": nav_date,
                }
            )
        return records

    @classmethod
    def download_history(cls, start_date, end_date):
        if (end_date - start_date).days > 90:
            raise ValueError("AMFI historical NAV requests cannot exceed 90 days")
        response = requests.get(
            cls.HISTORY_URL,
            params={
                # tp=1 selects AMFI's downloadable text report. Without it,
                # the endpoint can return the WebForms page with HTTP 200,
                # which previously looked like a successful request but
                # contained no parseable NAV rows.
                "tp": "1",
                "frmdt": start_date.strftime("%d-%b-%Y"),
                "todt": end_date.strftime("%d-%b-%Y"),
            },
            headers={"User-Agent": "PWMS-WatchList/1.0"},
            timeout=120,
        )
        response.raise_for_status()
        return response.text

    @staticmethod
    def _nearest_on_or_before(records, target_date):
        eligible = [record for record in records if record["date"] <= target_date]
        if eligible:
            return max(eligible, key=lambda record: record["date"])
        after = [record for record in records if record["date"] > target_date]
        return min(after, key=lambda record: record["date"]) if after else None

    @staticmethod
    def _scheme_code(product):
        mutual_fund = getattr(product, "mutual_fund", None)
        value = (
            getattr(product, "external_identifier", None)
            or getattr(mutual_fund, "scheme_code", None)
        )
        return str(value).strip() if value not in (None, "") else ""

    @classmethod
    def _load_required_history(
        cls,
        products,
        reference_dates,
        required_fields_by_product=None,
    ):
        """Load history relative to each product's own latest NAV date.

        Product NAV series can end on different dates (for example, segregated
        portfolios may have stopped publishing years ago). Merge nearby
        per-product windows into AMFI requests no longer than 90 days, then
        select observations inside each product's own target window.
        """
        selected = {product.id: {} for product in products}
        all_fields = {field for field, _months in cls.PERIODS}
        required_fields_by_product = required_fields_by_product or {}

        # Keep compatibility with callers that supply one common date, while
        # production refresh paths pass a reference date per product.
        if isinstance(reference_dates, dict):
            dates_by_product = reference_dates
        else:
            dates_by_product = {
                product.id: reference_dates for product in products
            }

        windows_by_field = {}
        for product in products:
            code = cls._scheme_code(product)
            if not code:
                continue
            reference_date = dates_by_product.get(product.id) or timezone.localdate()
            requested_fields = required_fields_by_product.get(
                product.id, all_fields
            )
            for field, months in cls.PERIODS:
                if field not in requested_fields:
                    continue
                target = cls._subtract_months(reference_date, months)
                windows_by_field.setdefault(field, []).append({
                    "start": target - timedelta(days=cls.WINDOW_DAYS),
                    "end": target + timedelta(days=cls.WINDOW_DAYS),
                    "product_id": product.id,
                    "scheme_code": code,
                    "target": target,
                })

        requests_to_make = []
        for field, windows in windows_by_field.items():
            windows.sort(key=lambda item: (item["start"], item["end"]))
            merged = []
            for window in windows:
                if (
                    not merged
                    or (
                        max(merged[-1]["end"], window["end"])
                        - merged[-1]["start"]
                    ).days > 90
                ):
                    merged.append({
                        "start": window["start"],
                        "end": window["end"],
                        "targets": [window],
                    })
                else:
                    merged[-1]["end"] = max(merged[-1]["end"], window["end"])
                    merged[-1]["targets"].append(window)

            for window in merged:
                requests_to_make.append((
                    field,
                    window["start"],
                    window["end"],
                    window["targets"],
                ))

        if not requests_to_make:
            return selected, 0, 0

        def fetch_period(request_spec):
            field, start, end, targets = request_spec
            records = cls.parse_history(cls.download_history(start, end))
            return field, start, end, targets, records

        failed = 0
        # Keep concurrency bounded even when the universe contains several
        # distinct historical NAV date clusters.
        with ThreadPoolExecutor(
            max_workers=min(3, len(requests_to_make))
        ) as executor:
            futures = {
                executor.submit(fetch_period, request_spec): request_spec
                for request_spec in requests_to_make
            }
            for future in as_completed(futures):
                field, start, end, targets = futures[future]
                try:
                    _field, _start, _end, targets, records = future.result()
                except Exception as exc:
                    failed += 1
                    logger.warning(
                        "AMFI historical NAV request failed for %s (%s to %s): %s",
                        field,
                        start,
                        end,
                        exc,
                    )
                    continue

                grouped = {}
                for record in records:
                    grouped.setdefault(record["scheme_code"], []).append(record)

                for target_spec in targets:
                    target = target_spec["target"]
                    lower = target - timedelta(days=cls.WINDOW_DAYS)
                    upper = target + timedelta(days=cls.WINDOW_DAYS)
                    candidates = [
                        record
                        for record in grouped.get(target_spec["scheme_code"], [])
                        if lower <= record["date"] <= upper
                    ]
                    chosen = cls._nearest_on_or_before(candidates, target)
                    if chosen:
                        selected[target_spec["product_id"]][field] = chosen

        return selected, failed, len(requests_to_make)

    @classmethod
    def _validated_metric(cls, value):
        """Return only finite values representable by Decimal(12, 6)."""
        if value is None or not value.is_finite():
            return None
        if abs(value) > Decimal("999999.999999"):
            logger.warning(
                "Skipping AMFI performance metric outside Decimal(12, 6) range: %s",
                value,
            )
            return None
        return value

    @classmethod
    def _return_percent(cls, latest_nav, historical_nav, elapsed_days=None):
        if (
            latest_nav is None
            or historical_nav is None
            or latest_nav <= 0
            or historical_nav <= 0
        ):
            return None

        try:
            ratio = latest_nav / historical_nav
            if elapsed_days is not None and elapsed_days > 365:
                value = (
                    ratio ** (cls.ANNUAL_DAYS / Decimal(str(elapsed_days)))
                    - Decimal("1")
                ) * Decimal("100")
            else:
                value = (ratio - Decimal("1")) * Decimal("100")
        except DecimalException:
            return None

        return cls._validated_metric(value)

    @classmethod
    def _calculate_cagr(cls, latest_nav, latest_date, periods):
        """Calculate CAGR only from a genuine annual-or-longer NAV interval."""
        if latest_nav is None or latest_nav <= 0:
            return None

        annual_fields = {"return_1y", "return_3y", "return_5y"}
        for field, _months in reversed(cls.PERIODS):
            if field not in annual_fields:
                continue
            record = periods.get(field)
            if (
                not record
                or record["nav"] is None
                or record["nav"] <= 0
            ):
                continue

            elapsed_days = (latest_date - record["date"]).days
            if elapsed_days < 365:
                continue

            years = Decimal(str(elapsed_days)) / cls.ANNUAL_DAYS
            try:
                value = (
                    (latest_nav / record["nav"])
                    ** (Decimal("1") / years)
                    - Decimal("1")
                ) * Decimal("100")
            except DecimalException:
                continue

            value = cls._validated_metric(value)
            if value is not None:
                return value

        return None

    @classmethod
    def refresh(cls):
        latest_snapshot_query = PerformanceSnapshot.objects.filter(
            product_id=OuterRef("pk"),
            source=cls.SOURCE,
        ).order_by("-date", "-id")
        products = list(
            InvestmentProduct.objects.filter(
                product_type=ProductType.MUTUAL_FUND,
                is_active=True,
            ).annotate(
                latest_amfi_snapshot_id=Subquery(
                    latest_snapshot_query.values("id")[:1]
                )
            ).select_related("mutual_fund")
        )
        latest_snapshot_ids = [
            product.latest_amfi_snapshot_id
            for product in products
            if product.latest_amfi_snapshot_id is not None
        ]
        latest_snapshots = {
            snapshot.product_id: snapshot
            for snapshot in PerformanceSnapshot.objects.filter(
                id__in=latest_snapshot_ids
            )
        }

        # IDCW NAV history cannot provide total returns without distributions.
        # Clear any legacy NAV-derived metrics in one bulk update and skip
        # historical downloads for IDCW schemes entirely.
        idcw_product_ids = [
            product.id
            for product in products
            if cls._is_idcw_option(
                getattr(getattr(product, "mutual_fund", None), "option", None)
            )
        ]
        if idcw_product_ids:
            PerformanceSnapshot.objects.filter(
                product_id__in=idcw_product_ids,
                source=cls.SOURCE,
            ).update(
                return_1m=None,
                return_3m=None,
                return_6m=None,
                return_1y=None,
                return_3y=None,
                return_5y=None,
                cagr=None,
            )

        idcw_product_id_set = set(idcw_product_ids)
        products_needing_history = [
            product
            for product in products
            if product.id not in idcw_product_id_set
            and (
                latest_snapshots.get(product.id) is None
                or latest_snapshots[product.id].cagr is None
                or any(
                    getattr(latest_snapshots[product.id], field) is None
                    for field, _ in cls.PERIODS
                )
            )
        ]
        if not products_needing_history:
            return {
                "products": len(products),
                "history_requests": 0,
                "snapshots": 0,
                "metrics_updated": 0,
                "failed": 0,
            }

        reference_dates = {}
        required_fields_by_product = {}
        all_period_fields = {field for field, _months in cls.PERIODS}
        fallback_date = timezone.localdate()
        for product in products_needing_history:
            latest = latest_snapshots.get(product.id)
            reference_dates[product.id] = latest.date if latest else fallback_date
            missing_fields = (
                {
                    field
                    for field, _months in cls.PERIODS
                    if getattr(latest, field) is None
                }
                if latest is not None
                else set(all_period_fields)
            )
            if latest is not None and latest.cagr is None:
                missing_fields.update(
                    field
                    for field in ("return_1y", "return_3y", "return_5y")
                    if field in all_period_fields
                )
            required_fields_by_product[product.id] = missing_fields

        history, failed, history_requests = cls._load_required_history(
            products_needing_history,
            reference_dates,
            required_fields_by_product=required_fields_by_product,
        )

        # Accumulate observations and metric changes in memory, then persist
        # them with two bounded bulk writes instead of up to six
        # update_or_create() calls and one save() per product.
        snapshots_to_upsert = {}
        latest_updates = []
        metrics_updated = 0

        for product in products_needing_history:
            latest = latest_snapshots.get(product.id)
            periods = history.get(product.id, {})

            if latest is None and periods:
                latest_record = max(
                    periods.values(),
                    key=lambda record: record["date"],
                )
                latest = PerformanceSnapshot(
                    product=product,
                    date=latest_record["date"],
                    nav_or_value=latest_record["nav"],
                    source=cls.SOURCE,
                    source_reference=cls.HISTORY_URL,
                )
                latest_snapshots[product.id] = latest
                snapshots_to_upsert[(product.id, latest.date)] = latest

            if latest is None:
                continue

            values = {}
            for field, _months in cls.PERIODS:
                record = periods.get(field)
                if not record:
                    continue

                snapshot = PerformanceSnapshot(
                    product=product,
                    date=record["date"],
                    nav_or_value=record["nav"],
                    source=cls.SOURCE,
                    source_reference=cls.HISTORY_URL,
                )
                snapshots_to_upsert.setdefault((product.id, record["date"]), snapshot)

                elapsed_days = (latest.date - record["date"]).days
                if elapsed_days <= 0:
                    continue
                value = cls._return_percent(
                    latest.nav_or_value,
                    record["nav"],
                    elapsed_days=elapsed_days,
                )
                if value is not None:
                    values[field] = value

            if not values:
                continue

            for field, value in values.items():
                setattr(latest, field, value)

            # Never annualize a one-month observation as CAGR. Use only
            # 1Y/3Y/5Y observations that span at least 365 days.
            calculated_cagr = cls._calculate_cagr(
                latest.nav_or_value,
                latest.date,
                periods,
            )
            if calculated_cagr is not None or latest.cagr is None:
                latest.cagr = calculated_cagr
            latest_updates.append(latest)
            metrics_updated += 1

        if snapshots_to_upsert:
            PerformanceSnapshot.objects.bulk_create(
                list(snapshots_to_upsert.values()),
                batch_size=1000,
                update_conflicts=True,
                update_fields=[
                    "nav_or_value",
                    "source_reference",
                    "fetched_at",
                ],
                unique_fields=["product", "date", "source"],
            )

        if latest_updates:
            PerformanceSnapshot.objects.bulk_update(
                latest_updates,
                [
                    "return_1m",
                    "return_3m",
                    "return_6m",
                    "return_1y",
                    "return_3y",
                    "return_5y",
                    "cagr",
                ],
                batch_size=500,
            )

        return {
            "products": len(products),
            "history_requests": history_requests,
            "snapshots": len(snapshots_to_upsert),
            "metrics_updated": metrics_updated,
            "failed": failed,
        }
