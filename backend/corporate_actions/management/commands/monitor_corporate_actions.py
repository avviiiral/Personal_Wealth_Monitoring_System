import json
import logging
import re

import requests
from datetime import date, datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from config.pwms_config import section
from corporate_actions.models import CorporateAction, CorporateActionStatus, CorporateActionType
from corporate_actions.services import reconcile_action_for_all_users
from corporate_actions.audit import build_event_audit, mark_duplicate_events
from corporate_actions.audit import extract_dividend_amount, extract_entitlement_ratio
from corporate_actions.reconciliation import match_yahoo_event_to_nse
from corporate_actions.providers.exchange import ConfiguredCorporateActionsProvider
from corporate_actions.providers.nse import NseCorporateActionsProvider, normalize_nse_symbol
from corporate_actions.providers.yahoo_finance import YahooFinanceCorporateActionsProvider, normalize_yahoo_symbol
from filing_intelligence.models import Filing
from investments.models import Asset, AssetCategory, AssetUnderlyingHolding, Holding
from investments.services.historical_identity_discovery import HistoricalIdentityDiscoveryService
from mutual_funds.models import MutualFundTransaction
from mutual_funds.underlying_models import MutualFundUnderlying
from users.models import FamilyMembership

logger = logging.getLogger(__name__)
DATE_VALUE = (
    r"(\d{1,2}[./-]\d{1,2}[./-]\d{4}|\d{4}-\d{2}-\d{2}|"
    r"\d{1,2}[-./\s]+[A-Za-z]{3,9}[-./\s]+\d{4})"
)
DATE_PATTERNS = (
    ("ex_date", re.compile(r"(?i)\b(ex\s*[- ]?date|ex\s*[- ]?bonus\s*(?:basis\s*)?(?:from\s*)?date)\s*[:-]?\s*" + DATE_VALUE)),
    ("ex_date", re.compile(r"(?i)\bex\s*[- ]?bonus\s+basis\s+from\s+" + DATE_VALUE)),
    ("record_date", re.compile(r"(?i)\b(record\s*[- ]?date)(?:\s+for\s+the\s+purpose\s+of\s+[^:=;,.]+)?\s*(?:is|:|-)?\s*" + DATE_VALUE)),
    ("payment_date", re.compile(r"(?i)\b(payment\s*[- ]?date)\s*[:-]?\s*" + DATE_VALUE)),
)

def _parse_date(raw):
    value = raw.strip()
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    normalized = re.sub(r"[-./\s]+", " ", value)
    for fmt in ("%d %m %Y", "%Y %m %d", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(normalized, fmt).date()
        except ValueError:
            pass
    return None

def classify_exchange_action(purpose):
    text = (purpose or "").lower()
    rules = (
        (CorporateActionType.STOCK_SPLIT, ("stock split", "sub-division", "subdivision", "face value split")),
        (CorporateActionType.BONUS, ("bonus",)),
        (CorporateActionType.CASH_DIVIDEND, ("dividend", "idcw")),
        (CorporateActionType.RIGHTS_ISSUE, ("rights",)),
        (CorporateActionType.MERGER, ("merger", "amalgamation")),
        (CorporateActionType.DEMERGER, ("demerger", "spin-off", "spin off")),
        (CorporateActionType.BUYBACK, ("buyback", "buy-back", "buy back")),
        (CorporateActionType.REVERSE_SPLIT, ("consolidation of shares", "reverse split")),
    )
    matches = [kind for kind, terms in rules if any(term in text for term in terms)]
    return matches[0] if len(matches) == 1 else None

def build_symbol_isin_map(assets):
    """Map an NSE symbol only when held assets resolve it to one unambiguous ISIN."""
    symbol_isins = {}
    for asset in assets:
        symbol = normalize_nse_symbol(asset.symbol)
        isin = (asset.isin or "").strip().upper()
        if symbol and isin:
            symbol_isins.setdefault(symbol, set()).add(isin)
    return {
        symbol: next(iter(isins))
        for symbol, isins in symbol_isins.items()
        if len(isins) == 1
    }


def candidate_assets_for_event(event, security_name):
    """Find held-stock identity candidates using the provider's exchange symbol format."""
    event_symbol = str(event.get("symbol") or "").strip().upper()
    exchange = str(event.get("exchange") or "").strip().upper()
    exchange_suffix = ".NS" if exchange == "NSE" else ".BO" if exchange == "BSE" else ""
    symbol_candidates = {event_symbol} if event_symbol else set()
    if event_symbol and exchange_suffix:
        symbol_candidates.add(event_symbol + exchange_suffix)
    candidate_filter = Q(name__iexact=security_name)
    if symbol_candidates:
        candidate_filter |= Q(symbol__in=symbol_candidates)
    return Asset.objects.filter(
        is_active=True, category=AssetCategory.STOCK
    ).filter(candidate_filter)


def classify_filing(filing):
    subject = (filing.subject or "").strip().lower()
    details = (filing.details or "").strip().lower()
    filing_type = (filing.filing_type or "").strip().lower()
    text = " ".join([filing_type, subject, details])
    lifecycle = (
        "monitoring agency report", "allotment of securities", "allotment of shares",
        "extinguishment of shares", "copy of newspaper publication", "newspaper publication",
        "communication sent to shareholders", "email communication sent to shareholders",
        "post buy-back", "post buyback", "completion of buy-back", "completion of buyback",
    )
    if any(marker in subject or marker in filing_type for marker in lifecycle):
        return None
    # A standalone record-date notice supplements an existing action; it is not a new action.
    if re.search(r"^record\s*date$", subject):
        return None
    rules = (
        (CorporateActionType.STOCK_SPLIT, ("stock split", "sub-division of equity shares", "subdivision of equity shares", "split of equity shares"), ("approved", "proposed", "recommend", "subject to", "ratio", "record date", "ex-date", "ex date")),
        (CorporateActionType.BONUS, ("bonus issue", "issue of bonus shares", "issuance of bonus shares", "issuance of bonus share", "bonus equity shares", "bonus shares"), ("approved", "proposed", "recommend", "subject to", "ratio", "proportion", "record date", "ex-date", "ex date")),
        (CorporateActionType.CASH_DIVIDEND, ("dividend", "idcw"), ("declared", "declaration", "recommended", "recommendation", "interim dividend", "final dividend", "dividend per share", "payment date")),
        (CorporateActionType.RIGHTS_ISSUE, ("rights issue", "rights entitlement", "issue of shares on rights basis"), ("approve", "approved", "proposed", "offer", "issue price", "record date", "rights entitlement", "rights issue committee")),
        (CorporateActionType.MERGER, ("amalgamation", "merger"), ("scheme", "appointed date", "effective date", "approval", "approved", "order", "tribunal")),
        (CorporateActionType.DEMERGER, ("demerger", "spin-off", "spin off"), ("scheme", "appointed date", "effective date", "approval", "approved", "record date")),
        (CorporateActionType.BUYBACK, ("buyback", "buy-back", "buy back"), ("board approved", "approved", "proposed", "tender offer", "record date", "buyback price", "buy-back price", "buy back price")),
        (CorporateActionType.REVERSE_SPLIT, ("consolidation of shares", "reverse stock split", "reverse split"), ("approved", "proposed", "ratio", "record date", "ex-date", "ex date")),
    )
    matches = [kind for kind, keywords, evidence in rules if any(k in text for k in keywords) and any(e in text for e in evidence)]
    return matches[0] if len(matches) == 1 else None

def extract_event_dates(filing):
    text = " ".join([filing.subject or "", filing.details or ""])
    result = {}
    for field, pattern in DATE_PATTERNS:
        for match in pattern.finditer(text):
            parsed = _parse_date(match.group(match.lastindex))
            if parsed:
                if field in result and result[field] != parsed:
                    result.pop(field)
                    break
                result[field] = parsed
    return result

def _parse_cli_date(value, option_name):
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CommandError(f"{option_name} must use YYYY-MM-DD.") from exc

def merge_source_provenance(existing_action, source_name, source_reference, incoming_metadata):
    """Retain provider evidence while making the latest provider the primary source."""
    existing_metadata = dict(existing_action.metadata or {}) if existing_action else {}
    provenance = dict(existing_metadata.get("source_provenance") or {})

    if existing_action:
        previous_source = (existing_action.source or "").strip() or "UNKNOWN"
        if previous_source not in provenance:
            previous_metadata = {
                key: value
                for key, value in existing_metadata.items()
                if key not in {"source_provenance", "primary_source"}
            }
            provenance[previous_source] = {
                "source_reference": existing_action.source_reference or "",
                "metadata": previous_metadata,
            }

    previous_entry = dict(provenance.get(source_name) or {})
    previous_source_metadata = dict(previous_entry.get("metadata") or {})
    provenance[source_name] = {
        "source_reference": source_reference or previous_entry.get("source_reference", ""),
        "metadata": {**previous_source_metadata, **(incoming_metadata or {})},
    }

    merged_metadata = {
        key: value
        for key, value in existing_metadata.items()
        if key not in {"source_provenance", "primary_source"}
    }
    merged_metadata.update(incoming_metadata or {})
    merged_metadata["source_provenance"] = provenance
    merged_metadata["primary_source"] = source_name
    return merged_metadata


class Command(BaseCommand):
    help = "Ingest structured exchange corporate actions and match them to portfolio exposures."

    def add_arguments(self, parser):
        parser.add_argument("--hours", type=int, default=None)
        parser.add_argument("--since", type=str, default=None)
        parser.add_argument("--until", type=str, default=None)
        parser.add_argument("--source", choices=("nse", "feed", "filings", "both", "yahoo", "all"), default="nse", help="Provider selection; 'all' includes NSE, configured feed, filings and Yahoo Finance.")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--report-json", type=str, default=None, help="Write the reconciliation audit as machine-readable JSON.")

    def handle(self, *args, **options):
        cfg = section("corporate_actions")
        if not cfg.get("enabled", True):
            self.stdout.write("Corporate action monitoring is disabled.")
            return
        since = _parse_cli_date(options.get("since"), "--since")
        until = _parse_cli_date(options.get("until"), "--until")
        if since and until and since > until:
            raise CommandError("--since cannot be later than --until.")
        if options.get("report_json") and not options.get("dry_run"):
            raise CommandError("--report-json is available only with --dry-run to guarantee read-only audit generation.")
        if (since or until) and options.get("hours"):
            raise CommandError("Use either --hours or --since/--until, not both.")
        if options["source"] in {"feed", "both"} and not cfg.get("feed_url") and options["source"] == "feed":
            raise CommandError("No authorised corporate-actions feed configured. Set corporate_actions.feed_url.")

        hours = max(1, options["hours"] or int(cfg.get("lookback_hours", 168)))
        range_start = since or (timezone.localdate() - timedelta(days=max(1, (hours + 23) // 24)))
        range_end = until or timezone.localdate()
        source_records = []
        yahoo_records = []
        yahoo_symbols = set()
        yahoo_fetch_errors = 0
        nse_fetch_errors = 0
        nse_records = []
        nse_symbols = set()
        if options["source"] in {"nse", "both", "all"}:
            nse_range_start = since or (timezone.localdate() - timedelta(days=int(cfg.get("nse_history_days", 365))))
            held_assets = list(Asset.objects.filter(
                is_active=True,
                category=AssetCategory.STOCK,
                symbol__isnull=False,
                symbol__gt="",
                holding__quantity__gt=0,
            ).select_related("holding"))
            nse_symbols = {
                normalize_nse_symbol(asset.symbol)
                for asset in held_assets
                if asset.symbol and asset.symbol.strip()
            }
            symbol_isin_map = build_symbol_isin_map(held_assets)
            if nse_symbols:
                nse_provider = NseCorporateActionsProvider(
                    timeout_seconds=cfg.get("nse_timeout_seconds", 20),
                    max_response_bytes=cfg.get("nse_max_response_bytes", 5000000),
                    request_delay_seconds=cfg.get("nse_request_delay_seconds", 0.25),
                )
                for symbol in sorted(nse_symbols):
                    try:
                        nse_records.extend(nse_provider.fetch_symbol(symbol, nse_range_start, range_end))
                    except (requests.RequestException, ValueError) as exc:
                        logger.warning("NSE corporate-actions fetch failed for %s: %s", symbol, exc)
                        nse_fetch_errors += 1

        if options["source"] in {"feed", "both", "all"} and cfg.get("feed_url"):
            provider = ConfiguredCorporateActionsProvider(
                cfg["feed_url"], timeout_seconds=cfg.get("feed_timeout_seconds", 30),
                max_response_bytes=cfg.get("feed_max_response_bytes", 10000000),
            )
            source_records = provider.fetch(range_start, range_end)

        filing_qs = Filing.objects.all()
        if since:
            filing_qs = filing_qs.filter(published_at__gte=timezone.make_aware(datetime.combine(since, time.min)))
        if until:
            filing_qs = filing_qs.filter(published_at__lt=timezone.make_aware(datetime.combine(until + timedelta(days=1), time.min)))
        if not since and not until:
            filing_qs = filing_qs.filter(published_at__gte=timezone.now() - timedelta(hours=hours))
        filings = list(filing_qs.order_by("-published_at")[:int(cfg.get("max_events_per_run", 500))]) if options["source"] in {"filings", "both", "all"} else []

        if options["source"] == "yahoo" and not cfg.get("yahoo_enabled", True):
            raise CommandError("Yahoo corporate-action ingestion is disabled. Set corporate_actions.yahoo_enabled=true.")

        if options["source"] in {"yahoo", "all"} and cfg.get("yahoo_enabled", True):
            # Limit Yahoo requests to currently held listed equities. Yahoo is
            # supplementary and has no dependable source ISIN for every event.
            yahoo_assets = list(Asset.objects.filter(
                is_active=True,
                category=AssetCategory.STOCK,
                symbol__isnull=False,
                symbol__gt="",
                holding__quantity__gt=0,
            ).distinct().order_by("symbol", "id"))
            yahoo_symbols = {
                normalize_yahoo_symbol(asset.symbol)
                for asset in yahoo_assets
                if asset.symbol and asset.symbol.strip()
            }
            max_symbols = max(1, int(cfg.get("yahoo_max_symbols_per_run", 250)))
            selected_symbols = sorted(yahoo_symbols)[:max_symbols]
            if len(yahoo_symbols) > max_symbols:
                logger.warning(
                    "Yahoo corporate-actions scan limited to %s of %s held symbols; "
                    "increase corporate_actions.yahoo_max_symbols_per_run to scan more.",
                    max_symbols, len(yahoo_symbols),
                )
            yahoo_provider = YahooFinanceCorporateActionsProvider()
            yahoo_since = since or range_start
            yahoo_until = until or (
                timezone.localdate() + timedelta(days=max(0, int(cfg.get("yahoo_announcement_days_ahead", 365))))
            )
            for yahoo_symbol in selected_symbols:
                try:
                    yahoo_records.extend(
                        yahoo_provider.fetch_symbol(yahoo_symbol, yahoo_since, yahoo_until)
                    )
                except Exception as exc:
                    logger.warning("Yahoo corporate-actions fetch failed for %s: %s", yahoo_symbol, exc)
                    yahoo_fetch_errors += 1
                delay = max(0.0, float(cfg.get("yahoo_request_delay_seconds", 0.5)))
                if delay:
                    import time as time_module
                    time_module.sleep(delay)

        User = get_user_model()
        created = updated = matched = skipped = identity_candidate_matches = 0
        audit_events = []

        def persist_event(event, source_name, source_reference, metadata):
            nonlocal created, updated, matched, skipped
            # Resolve only an exchange event's exact symbol against a dated,
            # verified temporal mapping. The mapping must point to an Asset with
            # an ISIN, and that ISIN must independently have a verified interval
            # covering the same event date. Never use Asset.isin alone as proof.
            if event.get("source_isin_required") and not event.get("source_isin") and not event.get("isin"):
                symbol_identity = HistoricalIdentityDiscoveryService.resolve_identifier(
                    identifier_type="NSE_SYMBOL",
                    value=event.get("symbol"),
                    exchange=event.get("exchange") or "NSE",
                    event_date=event.get("ex_date"),
                )
                identity_status = symbol_identity.get("status", "UNRESOLVED")
                if identity_status == "MATCHED":
                    symbol_asset = symbol_identity["asset"]
                    isin_value = str(symbol_asset.isin or "").strip().upper()
                    isin_identity = HistoricalIdentityDiscoveryService.resolve_identifier(
                        identifier_type="ISIN", value=isin_value,
                        exchange=event.get("exchange") or "NSE",
                        event_date=event.get("ex_date"),
                    ) if isin_value else {"status": "UNRESOLVED"}
                    if isin_identity.get("status") == "MATCHED" and isin_identity["asset"].pk == symbol_asset.pk:
                        event["historical_isin"] = isin_identity["mapping"].identifier_value
                        identity_status = "MATCHED"
                    else:
                        identity_status = isin_identity.get("status", "UNRESOLVED")
                event["historical_identity_status"] = identity_status
            audit = build_event_audit(event, source_name, source_reference, metadata)
            audit_events.append(audit)
            if (metadata or {}).get("skip_persist"):
                skipped += 1
                return
            source_isin = str(event.get("source_isin") or event.get("isin") or "").strip().upper()
            ex_date = event.get("ex_date")
            identity_review_prefixes = (
                "No verified historical ISIN mapping covers this event date;",
                "Source ISIN unavailable;",
                "Source ISIN and symbol are unavailable;",
            )
            non_identity_review_reasons = [
                reason for reason in audit.get("review_reasons", [])
                if not reason.startswith(identity_review_prefixes)
            ]
            missing_isin_candidate = bool(
                not source_isin and (event.get("symbol") or event.get("company_name")) and event.get("action_type")
                and ex_date and not audit.get("isin_mismatch") and not non_identity_review_reasons
                and event.get("status") not in {"CANCELLED", "CANCELED", "DELETED"}
            )
            if (not event.get("action_type") or not ex_date or audit.get("isin_mismatch")
                    or (audit.get("validation_status") != "VALID" and not missing_isin_candidate)
                    or event.get("status") in {"CANCELLED", "CANCELED", "DELETED"}):
                skipped += 1
                return

            # For missing source ISIN, persist only the provider identity (empty ISIN)
            # and let each owner's exact symbol/name candidate require explicit approval.
            # A symbol-derived portfolio ISIN is never copied into CorporateAction.isin.
            isin = source_isin
            identity = isin or (event.get("symbol") or "").strip().upper()
            if not identity:
                skipped += 1
                return
            defaults = {
                "security_name": event.get("company_name") or event.get("symbol") or identity,
                "isin": isin, "symbol": (event.get("symbol") or "").upper(),
                "exchange": event.get("exchange") or "", "ex_date": ex_date,
                "record_date": event.get("record_date"), "payment_date": event.get("payment_date"),
                "old_units": audit.get("old_units"), "new_units": audit.get("new_units"),
                "cash_per_unit": audit.get("dividend_per_share"),
                "source": source_name, "source_reference": source_reference or "",
                "status": CorporateActionStatus.PENDING,
                "notes": (
                    "Source ISIN unavailable. Exact symbol/name identity candidates require explicit user approval. "
                    "No transaction or portfolio position is changed before approval."
                    if not isin else
                    "Imported from exchange corporate-actions data. Review purpose and entitlement details before confirmation."
                ),
                "metadata": {
                    **(metadata or {}),
                    "source_isin": isin or None,
                    "resolved_isin": str(event.get("resolved_isin") or "").strip().upper() or None,
                    "identity_match_required": not bool(isin),
                },
            }
            if options["dry_run"]:
                if isin:
                    matched += sum(len(audit["exposures"][key]) for key in ("direct_equity", "mutual_fund", "pms"))
                created += 1
                return

            if isin:
                direct_assets = Asset.objects.filter(is_active=True, isin__iexact=isin)
                family_ids = set(direct_assets.exclude(family_id__isnull=True).values_list("family_id", flat=True))
                pms_family_ids = set(AssetUnderlyingHolding.objects.filter(isin__iexact=isin).values_list("family_id", flat=True))
                mf_scheme_ids = MutualFundUnderlying.objects.filter(isin__iexact=isin).values_list("scheme_id", flat=True)
                mf_owner_ids = MutualFundTransaction.objects.filter(scheme_id__in=mf_scheme_ids).exclude(owner__isnull=True).values_list("owner_id", flat=True)
                direct_owner_ids = direct_assets.exclude(owner__isnull=True).values_list("owner_id", flat=True)
                member_ids = FamilyMembership.objects.filter(family_group_id__in=family_ids | pms_family_ids).values_list("profile__user_id", flat=True)
                owners = set(direct_owner_ids) | set(mf_owner_ids) | set(member_ids)
            else:
                # Derive only owners with exact symbol or exact name stock candidates.
                candidate_assets = candidate_assets_for_event(event, defaults["security_name"])
                owners = set(candidate_assets.exclude(owner__isnull=True).values_list("owner_id", flat=True))
                family_ids = set(candidate_assets.exclude(family_id__isnull=True).values_list("family_id", flat=True))
                member_ids = FamilyMembership.objects.filter(
                    family_group_id__in=family_ids
                ).values_list("profile__user_id", flat=True)
                owners.update(member_ids)

            for owner in User.objects.filter(id__in=owners, is_active=True):
                with transaction.atomic():
                    lookup = {
                        "owner": owner, "isin": isin, "action_type": event["action_type"],
                        "ex_date": ex_date,
                    } if isin else {
                        "owner": owner, "isin": "", "symbol": identity,
                        "action_type": event["action_type"], "ex_date": ex_date,
                    }
                    existing_action = CorporateAction.objects.select_for_update().filter(
                        **lookup
                    ).first()
                    defaults["metadata"] = merge_source_provenance(
                        existing_action,
                        source_name,
                        source_reference,
                        metadata,
                    )
                    if existing_action:
                        # Provider refreshes must not reset a reviewed action or
                        # erase user notes / previously known event terms.
                        defaults["status"] = existing_action.status
                        defaults["notes"] = existing_action.notes or defaults["notes"]
                        if not event.get("company_name") and existing_action.security_name:
                            defaults["security_name"] = existing_action.security_name
                        for field in (
                            "record_date", "payment_date", "old_units",
                            "new_units", "cash_per_unit",
                        ):
                            if defaults[field] is None:
                                defaults[field] = getattr(existing_action, field)
                    action, was_created = CorporateAction.objects.update_or_create(
                        **lookup, defaults=defaults
                    )
                    if was_created:
                        created += 1
                    else:
                        updated += 1
                    stats = reconcile_action_for_all_users(action)
                    matched += sum(stats.get(key, 0) for key in ("direct", "mutual_fund", "pms"))

        for record in nse_records:
            action_type = classify_exchange_action(record.get("purpose"))
            source_isin = str(record.get("isin") or "").strip().upper()
            resolved_isin = str(symbol_isin_map.get(record.get("symbol", "").upper()) or "").strip().upper()
            if not source_isin:
                logger.warning(
                    "NSE corporate action for %s has no source ISIN; symbol-derived portfolio ISIN will not be used for reconciliation or import.",
                    record.get("symbol"),
                )
            event = {
                **record, "isin": source_isin, "source_isin": source_isin,
                "resolved_isin": resolved_isin, "source_isin_required": True,
                "action_type": action_type,
            }
            persist_event(
                event, "NSE_CORPORATE_ACTIONS", record.get("source_url", ""),
                {"provider": "nse_corporate_actions_api", "purpose": record.get("purpose"),
                 "series": record.get("series"), "face_value": str(record.get("face_value")) if record.get("face_value") not in (None, "") else None,
                 "book_closure_start": record.get("book_closure_start").isoformat() if record.get("book_closure_start") else None,
                 "book_closure_end": record.get("book_closure_end").isoformat() if record.get("book_closure_end") else None,
                 "raw": record.get("raw", {}), "event_dates_verified": bool(record.get("ex_date"))},
            )

        for record in source_records:
            action_type = classify_exchange_action(record.get("purpose") or record.get("action_type"))
            event = {**record, "action_type": action_type}
            persist_event(
                event, f"{record['exchange']}_CORPORATE_ACTIONS_FEED", record.get("source_url", ""),
                {"provider": "configured_exchange_feed", "event_id": record.get("event_id"),
                 "purpose": record.get("purpose"), "ratio": record.get("ratio"),
                 "face_value": str(record.get("face_value")) if record.get("face_value") is not None else None,
                 "dividend_per_share": str(record.get("dividend_per_share")) if record.get("dividend_per_share") is not None else None,
                 "book_closure_start": record.get("book_closure_start").isoformat() if record.get("book_closure_start") else None,
                 "book_closure_end": record.get("book_closure_end").isoformat() if record.get("book_closure_end") else None,
                 "event_status": record.get("status"), "event_dates_verified": True},
            )
        for record in yahoo_records:
            cross_check = match_yahoo_event_to_nse(
                record,
                nse_records,
                classify_action=classify_exchange_action,
                extract_ratio=extract_entitlement_ratio,
                extract_dividend=extract_dividend_amount,
            )
            matching_nse = cross_check.get("matched_record")
            event = {
                **record,
                "company_name": (
                    record.get("company_name")
                    or (matching_nse or {}).get("company_name")
                    or ""
                ),
                "source_isin": "",
                "isin": "",
                "source_isin_required": True,
                "resolved_isin": "",
            }
            cross_check_metadata = {
                key: value for key, value in cross_check.items()
                if key != "matched_record"
            }
            if matching_nse:
                cross_check_metadata["nse_source_url"] = matching_nse.get("source_url", "")
                cross_check_metadata["nse_purpose"] = matching_nse.get("purpose", "")
            persist_event(
                event,
                "YAHOO_FINANCE",
                record.get("source_url", ""),
                {
                    "provider": "yfinance",
                    "provider_origin": record.get("provider_origin"),
                    "purpose": record.get("purpose"),
                    "event_dates_verified": False,
                    "source_isin_available": False,
                    "identity_match_required": True,
                    "data_quality": "SUPPLEMENTARY_UNVERIFIED_EXCHANGE_SOURCE",
                    "nse_cross_check": cross_check_metadata,
                    # A corroborated NSE event is already processed above. Keep
                    # the Yahoo audit row, but do not create/update a duplicate
                    # CorporateAction from the supplementary source.
                    "skip_persist": bool(cross_check.get("nse_candidate_found")),
                },
            )

        for filing in filings:
            action_type, dates = classify_filing(filing), extract_event_dates(filing)
            if not action_type or not filing.isin or "ex_date" not in dates:
                skipped += 1
                continue
            event = {"action_type": action_type, "isin": filing.isin.upper(), "symbol": (filing.symbol or "").upper(),
                     "company_name": filing.company_name, "exchange": filing.exchange, "ex_date": dates["ex_date"],
                     "record_date": dates.get("record_date"), "payment_date": dates.get("payment_date"),
                     "dividend_per_share": None, "status": ""}
            persist_event(event, f"{filing.exchange}_FILING", filing.filing_url,
                          {"filing_id": filing.id, "announcement_date": filing.published_at.isoformat(),
                           "filing_subject": filing.subject, "filing_type": filing.filing_type,
                           "event_dates_verified": True})

        identity_candidate_matches = sum(item.get("identity_candidate_count", 0) for item in audit_events)
        scanned = len(nse_records) + len(source_records) + len(yahoo_records) + len(filings)
        mark_duplicate_events(audit_events)
        if options.get("report_json"):
            report = {
                "schema_version": 1,
                "generated_at": timezone.now().isoformat(),
                "source": options["source"],
                "dry_run": bool(options["dry_run"]),
                "date_range": {"since": since.isoformat() if since else None, "until": until.isoformat() if until else None},
                "summary": {
                    "scanned": scanned, "nse_symbols": len(nse_symbols), "nse_records": len(nse_records),
                    "nse_fetch_errors": nse_fetch_errors, "feed_records": len(source_records), "yahoo_symbols": len(yahoo_symbols),
                    "yahoo_records": len(yahoo_records), "yahoo_fetch_errors": yahoo_fetch_errors,
                    "filings": len(filings), "audit_records": len(audit_events),
                    "matched_exposures": sum(1 for item in audit_events if item.get("reconciliation_status") == "MATCHED_EXPOSURE"),
                    "exposure_rows": matched,
                    "identity_candidate_rows": sum(item.get("identity_candidate_count", 0) for item in audit_events),
                    "identity_events_with_candidates": sum(1 for item in audit_events if item.get("identity_candidate_count", 0)),
                    "skipped": skipped,
                    "duplicate_events": sum(1 for item in audit_events if item.get("duplicate_of")),
                },
                "events": audit_events,
            }
            try:
                with open(options["report_json"], "w", encoding="utf-8") as report_file:
                    json.dump(report, report_file, ensure_ascii=False, indent=2, default=str)
            except OSError as exc:
                raise CommandError(f"Could not write audit report {options['report_json']!r}: {exc}") from exc

        self.stdout.write(self.style.SUCCESS(
            f"Corporate action scan: scanned={scanned}, nse_symbols={len(nse_symbols)}, nse_scanned={len(nse_records)}, nse_fetch_errors={nse_fetch_errors}, "
            f"feed_scanned={len(source_records)}, yahoo_symbols={len(yahoo_symbols)}, "
            f"yahoo_scanned={len(yahoo_records)}, yahoo_fetch_errors={yahoo_fetch_errors}, "
            f"filings_scanned={len(filings)}, created={created}, updated={updated}, "
            f"exposures={matched}, identity_candidates={identity_candidate_matches}, skipped={skipped}, dry_run={options['dry_run']}"
        ))
