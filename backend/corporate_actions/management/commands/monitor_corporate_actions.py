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
from corporate_actions.models import CorporateActionStatus, CorporateActionType
from corporate_actions.services import reconcile_action_for_all_users, upsert_corporate_action
from corporate_actions.audit import build_event_audit, mark_duplicate_events
from corporate_actions.identity import (
    SOURCE_ISIN,
    nse_identity_matching_enabled,
    resolve_nse_symbol_isin,
    symbol_q,
)
from corporate_actions.providers.exchange import ConfiguredCorporateActionsProvider
from corporate_actions.providers.nse import NseCorporateActionsProvider, normalize_nse_symbol
from filing_intelligence.models import Filing
from investments.models import Asset, AssetCategory, AssetUnderlyingHolding, Holding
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

def resolve_nse_symbol_for_asset(asset):
    """
    Resolve a held asset to an NSE symbol using its stored symbol or exact ISIN.
    Company-name/fuzzy matching is deliberately not used here.
    """
    symbol = normalize_nse_symbol(asset.symbol)
    if symbol:
        # A BSE-qualified or otherwise exchange-qualified symbol is not an NSE symbol.
        return None if "." in symbol else symbol

    isin = (asset.isin or "").strip().upper()
    if not isin:
        return None

    from market_data.services.security_resolver import SecurityResolver

    resolved = str(SecurityResolver.resolve_from_isin(isin) or "").strip().upper()
    if not resolved.endswith(".NS"):
        return None
    return normalize_nse_symbol(resolved)


def build_symbol_isin_map(assets, symbol_by_asset=None):
    """Map NSE symbols only when held assets resolve to one unambiguous ISIN."""
    symbol_isins = {}
    for asset in assets:
        symbol = (
            (symbol_by_asset or {}).get(getattr(asset, "pk", None))
            or resolve_nse_symbol_for_asset(asset)
        )
        isin = (asset.isin or "").strip().upper()
        if symbol and isin:
            symbol_isins.setdefault(symbol, set()).add(isin)
    return {
        symbol: next(iter(isins))
        for symbol, isins in symbol_isins.items()
        if len(isins) == 1
    }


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

class Command(BaseCommand):
    help = "Ingest structured exchange corporate actions and match them to portfolio exposures."

    def add_arguments(self, parser):
        parser.add_argument("--hours", type=int, default=None)
        parser.add_argument("--since", type=str, default=None)
        parser.add_argument("--until", type=str, default=None)
        parser.add_argument("--source", choices=("nse", "feed", "filings", "both"), default="nse")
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
        nse_fetch_errors = 0
        nse_records = []
        nse_symbols = set()
        if options["source"] in {"nse", "both"}:
            nse_range_start = since or (timezone.localdate() - timedelta(days=int(cfg.get("nse_history_days", 365))))
            held_assets = list(
                Asset.objects.filter(
                    is_active=True,
                    category=AssetCategory.STOCK,
                    holding__quantity__gt=0,
                )
                .filter(
                    Q(symbol__isnull=False, symbol__gt="")
                    | Q(isin__isnull=False, isin__gt="")
                )
                .select_related("holding")
                .distinct()
            )
            symbol_by_asset = {}
            for asset in held_assets:
                symbol = resolve_nse_symbol_for_asset(asset)
                if symbol:
                    symbol_by_asset[asset.pk] = symbol

            nse_symbols = set(symbol_by_asset.values())
            symbol_isin_map = build_symbol_isin_map(
                held_assets,
                symbol_by_asset=symbol_by_asset,
            )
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

        if options["source"] in {"feed", "both"} and cfg.get("feed_url"):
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
        filings = list(filing_qs.order_by("-published_at")[:int(cfg.get("max_events_per_run", 500))]) if options["source"] in {"filings", "both"} else []

        User = get_user_model()
        created = updated = matched = skipped = 0
        audit_events = []

        def persist_event(event, source_name, source_reference, metadata):
            nonlocal created, updated, matched, skipped
            # Never fall back to event["isin"]: it may be a symbol-derived
            # resolved ISIN rather than the exchange's original identifier.
            provider_isin = str(
                event.get("provider_isin") or event.get("source_isin")
                or (event.get("raw") or {}).get("isin") or ""
            ).strip().upper()
            event = {**event, "source_isin": provider_isin}
            audit = build_event_audit(event, source_name, source_reference, metadata)
            audit_events.append(audit)
            source_isin = provider_isin
            ex_date = event.get("ex_date")
            # A provider ISIN that conflicts with the held-symbol ISIN is
            # always provenance only, even if a separate symbol lookup succeeds.
            # Never allow a derived identifier to suppress this manual review.
            identity_conflict_review = bool(
                source_isin
                and audit.get("isin_mismatch")
                and event.get("identity_conflict_review")
                and event.get("symbol")
                and ex_date
            )
            # The audit correctly marks an ISIN conflict as MANUAL_REVIEW.
            # That one reason is the reason for this approval workflow, not a
            # blocker to persisting the event. Keep every other validation
            # reason (ambiguous ratio, missing ex-date, NCRPS, etc.) blocking.
            non_identity_review_reasons = [
                reason for reason in audit.get("review_reasons", [])
                if not reason.startswith("Source ISIN unavailable;")
                and not (
                    identity_conflict_review
                    and reason.startswith("Source ISIN ")
                    and "differs from portfolio ISIN" in reason
                    and "manual identity review is required" in reason
                )
            ]
            resolved_isin = str(event.get("resolved_isin") or "").strip().upper()
            symbol_derived_match = bool(
                not source_isin and resolved_isin
                and event.get("identity_match_method") not in (None, "", SOURCE_ISIN)
                and nse_identity_matching_enabled()
            )
            missing_isin_candidate = bool(
                (not source_isin or identity_conflict_review)
                and (event.get("symbol") or event.get("company_name")) and event.get("action_type")
                and ex_date and not non_identity_review_reasons
                and event.get("status") not in {"CANCELLED", "CANCELED", "DELETED"}
            )
            if (not event.get("action_type") or not ex_date or (audit.get("isin_mismatch") and not identity_conflict_review)
                    or (audit.get("validation_status") != "VALID" and not missing_isin_candidate)
                    or event.get("status") in {"CANCELLED", "CANCELED", "DELETED"}):
                skipped += 1
                return

            # A unique symbol-derived ISIN is trusted only when the provider
            # supplied no ISIN and opt-in identity matching is enabled. A provider
            # conflict always takes the explicit-approval path.
            isin = "" if identity_conflict_review else (
                resolved_isin if symbol_derived_match else source_isin
            )
            identity = isin or (event.get("symbol") or "").strip().upper()
            if not identity:
                skipped += 1
                return
            defaults = {
                "security_name": event.get("company_name") or event.get("symbol") or identity,
                "resulting_security_name": event.get("resulting_security_name") or "",
                "isin": isin, "symbol": (event.get("symbol") or "").upper(),
                "exchange": event.get("exchange") or "", "ex_date": ex_date,
                "record_date": event.get("record_date"), "payment_date": event.get("payment_date"),
                "old_units": audit.get("old_units"), "new_units": audit.get("new_units"),
                "cash_per_unit": audit.get("dividend_per_share"),
                "resulting_security_name": str(event.get("resulting_security_name") or "").strip(),
                "source": source_name, "source_reference": source_reference or "",
                "status": CorporateActionStatus.PENDING,
                "notes": (
                    "Source ISIN unavailable or conflicts with the held security. Exact symbol/name candidates require explicit user approval. "
                    "The provider ISIN is retained for audit only; no transaction or portfolio position is changed before approval."
                    if not isin else
                    "Imported from exchange corporate-actions data. Review purpose and entitlement details before confirmation."
                    + (
                        f" ISIN {isin} was derived from the NSE symbol ({event.get('identity_match_method')}, exact and unambiguous)."
                        if event.get("identity_match_method") not in (None, "", SOURCE_ISIN) else ""
                    )
                ),
                "metadata": {
                    **(metadata or {}),
                    "source_isin": (
                        (str(event.get("source_isin") or "").strip().upper() or None)
                        if "source_isin" in event else (isin or None)
                    ),
                    "resolved_isin": str(event.get("resolved_isin") or "").strip().upper() or None,
                    "identity_match_required": not bool(isin),
                    "provider_isin_conflict_review": identity_conflict_review,
                    **({"identity_match_method": event["identity_match_method"]} if event.get("identity_match_method") else {}),
                },
            }
            if options["dry_run"]:
                if isin:
                    matched += sum(len(audit["exposures"][key]) for key in ("direct_equity", "mutual_fund", "pms"))
                else:
                    # Read-only candidate inspection. Never invoke write reconciliation in dry-run.
                    candidates = Asset.objects.filter(
                        is_active=True, category=AssetCategory.STOCK
                    ).filter(
                        symbol_q(event.get("symbol") or "")
                        | Q(name__iexact=defaults["security_name"])
                    ).distinct()
                    matched += candidates.count()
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
                candidate_assets = Asset.objects.filter(
                    is_active=True, category=AssetCategory.STOCK
                ).filter(
                    symbol_q(event.get("symbol") or "") |
                    Q(name__iexact=defaults["security_name"])
                )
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
                    # Never reset the user's verification status or overwrite
                    # stored terms on a rescan (see upsert_corporate_action).
                    action, was_created = upsert_corporate_action(
                        owner=owner, lookup=lookup, defaults=defaults,
                    )
                    if was_created:
                        created += 1
                    else:
                        updated += 1
                    stats = reconcile_action_for_all_users(action)
                    matched += sum(stats.get(key, 0) for key in ("direct", "mutual_fund", "pms"))

        identity_matching = nse_identity_matching_enabled()
        missing_isin_symbols = []
        for record in nse_records:
            action_type = classify_exchange_action(record.get("purpose"))
            # normalize_nse_action fills "isin" only with nse_identity_matching
            # on, so with the flag off behaviour is unchanged.
            # Keep the exchange's raw ISIN as provenance even when the opt-in
            # identity feature is disabled. It is never trusted for portfolio
            # matching unless the held-ISIN check below succeeds.
            source_isin = str(
                record.get("provider_isin") or record.get("isin")
                or (record.get("raw") or {}).get("isin") or ""
            ).strip().upper()
            resolved_isin = str(symbol_isin_map.get(record.get("symbol", "").upper()) or "").strip().upper()
            match_method = SOURCE_ISIN if source_isin and source_isin == resolved_isin else ""
            derived_isin = ""
            if identity_matching and not source_isin:
                derived_isin, outcome = resolve_nse_symbol_isin(record.get("symbol"))
                derived_isin = derived_isin or ""
                if derived_isin:
                    match_method = outcome
            # A provider-supplied identifier that disagrees with held-asset
            # identity always requires review; symbol lookup cannot override it.
            identity_conflict_review = bool(
                source_isin and resolved_isin and source_isin != resolved_isin
            )
            if (not source_isin and not derived_isin) or identity_conflict_review:
                missing_isin_symbols.append(record.get("symbol") or "?")
            event = {
                **record, "isin": source_isin or derived_isin, "source_isin": source_isin,
                "resolved_isin": derived_isin or resolved_isin,
                "source_isin_required": not bool(derived_isin) and not bool(source_isin),
                "identity_conflict_review": identity_conflict_review,
                "action_type": action_type, "identity_match_method": match_method,
            }
            persist_event(
                event, "NSE_CORPORATE_ACTIONS", record.get("source_url", ""),
                {"provider": "nse_corporate_actions_api", "purpose": record.get("purpose"),
                 "series": record.get("series"), "face_value": str(record.get("face_value")) if record.get("face_value") not in (None, "") else None,
                 "book_closure_start": record.get("book_closure_start").isoformat() if record.get("book_closure_start") else None,
                 "book_closure_end": record.get("book_closure_end").isoformat() if record.get("book_closure_end") else None,
                 "provider_isin": source_isin or None,
                 "resolved_isin": derived_isin or resolved_isin or None,
                 "identity_conflict_review": identity_conflict_review,
                 "raw": record.get("raw", {}), "event_dates_verified": bool(record.get("ex_date"))},
            )

        if missing_isin_symbols:
            unique_symbols = sorted(set(missing_isin_symbols))
            logger.warning(
                "%s NSE corporate action(s) for %s symbol(s) have no usable ISIN%s; they reconcile only through "
                "explicit symbol/name approval (first symbols: %s).",
                len(missing_isin_symbols), len(unique_symbols),
                "" if identity_matching else " (corporate_actions.nse_identity_matching is off)",
                ", ".join(unique_symbols[:10]),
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

        scanned = len(nse_records) + len(source_records) + len(filings)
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
                    "nse_fetch_errors": nse_fetch_errors, "feed_records": len(source_records),
                    "filings": len(filings), "audit_records": len(audit_events),
                    "matched_exposures": sum(1 for item in audit_events if item.get("reconciliation_status") == "MATCHED_EXPOSURE"),
                    "exposure_rows": matched, "skipped": skipped,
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
            f"feed_scanned={len(source_records)}, filings_scanned={len(filings)}, created={created}, updated={updated}, "
            f"exposures={matched}, skipped={skipped}, dry_run={options['dry_run']}"
        ))
