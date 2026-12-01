"""Read-only: do NSE corporate actions match your holdings, and why not?

Fetches NSE corporate actions for every held stock (exactly as the nightly
scan does), then classifies each event against the matching rules without
writing anything:

* exact provider-ISIN matches against currently held assets;
* symbol/name candidates that require identity review, and ISIN conflicts;
* how many would match with corporate_actions.nse_identity_matching=true.

Also writes data/reports/corporate_action_matching.csv. Needs access to
www.nseindia.com, like the scan itself.
"""
import csv
import io
from collections import Counter
from datetime import timedelta

import requests
from django.core.management.base import BaseCommand
from django.utils import timezone

from config.pwms_config import section
from config.scheduling.files import atomic_write_text, reports_dir
from corporate_actions.identity import nse_identity_matching_enabled, resolve_nse_symbol_isin
from corporate_actions.management.commands.monitor_corporate_actions import classify_exchange_action
from corporate_actions.providers.nse import NseCorporateActionsProvider, normalize_nse_symbol
from investments.models import Asset, AssetCategory


class Command(BaseCommand):
    help = "Read-only report of how NSE corporate actions match holdings. Changes nothing."

    def handle(self, *args, **options):
        cfg = section("corporate_actions")
        held = list(
            Asset.objects.filter(
                is_active=True, category=AssetCategory.STOCK,
                holding__quantity__gt=0,
            )
        )
        symbols = sorted({normalize_nse_symbol(asset.symbol) for asset in held if asset.symbol})
        held_with_symbol = sum(bool(asset.symbol) for asset in held)
        since = timezone.localdate() - timedelta(days=int(cfg.get("nse_history_days", 365)))
        until = timezone.localdate()
        provider = NseCorporateActionsProvider(
            timeout_seconds=cfg.get("nse_timeout_seconds", 20),
            max_response_bytes=cfg.get("nse_max_response_bytes", 5000000),
            request_delay_seconds=cfg.get("nse_request_delay_seconds", 0.25),
        )
        events, fetch_errors = [], 0
        for symbol in symbols:
            try:
                events.extend(provider.fetch_symbol(symbol, since, until))
            except (requests.RequestException, ValueError) as exc:
                fetch_errors += 1
                self.stderr.write(f"NSE fetch failed for {symbol}: {exc}")

        reasons = Counter()
        new_rules = Counter()
        matched_now = 0
        identity_conflicts = 0
        identity_review = 0
        no_held_candidate = 0
        rows = []
        for event in events:
            symbol = normalize_nse_symbol(event.get("symbol"))
            company = str(event.get("company_name") or "").strip()
            provider_isin = (event.get("provider_isin") or event.get("isin") or "").strip().upper()

            # Candidate discovery is deliberately limited to assets that have
            # a positive current holding. Inactive and unheld Assets cannot
            # inflate this audit.
            symbol_candidates = [
                asset for asset in held
                if normalize_nse_symbol(asset.symbol) == symbol and symbol
            ]
            name_candidates = [
                asset for asset in held
                if company and (asset.name or "").strip().casefold() == company.casefold()
            ]
            candidates_by_id = {asset.pk: asset for asset in (*symbol_candidates, *name_candidates)}
            candidates = list(candidates_by_id.values())
            candidate_isins = {
                (asset.isin or "").strip().upper()
                for asset in candidates if (asset.isin or "").strip()
            }
            bare_match = any((asset.symbol or "").strip().upper() == symbol for asset in symbol_candidates)
            suffix_only = bool(symbol_candidates) and not bare_match
            name_match = bool(name_candidates)

            if provider_isin and candidate_isins == {provider_isin}:
                identity_status = "EXACT_ISIN_MATCH"
                current = True
                matched_now += 1
            elif provider_isin and len(candidate_isins) > 1 and provider_isin in candidate_isins:
                identity_status = "AMBIGUOUS_HELD_IDENTITIES"
                current = False
                identity_review += 1
            elif provider_isin and candidate_isins:
                identity_status = "ISIN_CONFLICT"
                current = False
                identity_conflicts += 1
            elif candidates:
                identity_status = "IDENTITY_REVIEW_REQUIRED"
                current = False
                identity_review += 1
            else:
                identity_status = "NO_HELD_CANDIDATE"
                current = False
                no_held_candidate += 1

            event_reasons = []
            if provider_isin and len(candidate_isins) > 1 and provider_isin in candidate_isins:
                event_reasons.append(
                    "multiple ISINs are present across held symbol/name candidates; identity is ambiguous"
                )
            elif provider_isin and candidates and candidate_isins and provider_isin not in candidate_isins:
                event_reasons.append(
                    "provider ISIN conflicts with held candidate ISIN(s): "
                    + ", ".join(sorted(candidate_isins))
                )
            elif not provider_isin and candidates:
                event_reasons.append("provider ISIN unavailable; candidate requires identity review")
            elif candidates and not candidate_isins:
                event_reasons.append("held candidate has no ISIN; identity requires manual review")
            elif not candidates:
                event_reasons.append("no currently held asset matches the NSE symbol or exact company name")
            if provider_isin and not nse_identity_matching_enabled():
                event_reasons.append("provider ISIN matching is disabled by configuration")
            if suffix_only:
                event_reasons.append("symbol stored with .NS suffix")
            if company and not name_match and not symbol_candidates:
                event_reasons.append("company name differs from asset name")
            if not classify_exchange_action(event.get("purpose")):
                event_reasons.append("purpose not classified")
            reasons.update(event_reasons)

            if provider_isin:
                new_isin, method = provider_isin, "SOURCE_ISIN"
            else:
                new_isin, method = resolve_nse_symbol_isin(symbol)
            # A resolved ISIN only counts when it uniquely identifies this
            # event's currently-held candidates, never an unrelated holding.
            would_match = bool(new_isin and candidate_isins == {new_isin})
            new_rules[method] += 1
            if would_match:
                new_rules["would_match"] += 1
            elif new_isin and candidates:
                new_rules["isin_differs"] += 1
            rows.append({
                "symbol": symbol, "company": company, "ex_date": event.get("ex_date"),
                "purpose": event.get("purpose"), "provider_isin": provider_isin,
                "identity_status": identity_status,
                "candidate_asset_ids": ",".join(str(asset.pk) for asset in sorted(candidates, key=lambda item: item.pk)),
                "candidate_isins": ",".join(sorted(candidate_isins)),
                "matched_now": current, "why_not": "; ".join(event_reasons),
                "new_rule_isin": new_isin or "", "new_rule_method": method, "would_match": would_match,
            })

        out = self.stdout
        out.write(f"Held stocks with a symbol: {held_with_symbol} ({len(symbols)} NSE symbols, fetch errors: {fetch_errors})")
        out.write(f"NSE events: {len(events)}")
        out.write(f"verified held matches (exact provider ISIN): {matched_now}")
        out.write(f"identity conflicts: {identity_conflicts}")
        out.write(f"identity review required: {identity_review}")
        out.write(f"no held candidate: {no_held_candidate}")
        for reason, count in reasons.most_common():
            out.write(f"  {reason}: {count}")
        out.write(
            f"would match with nse_identity_matching=true: {new_rules['would_match']} "
            f"(provider ISIN: {new_rules['SOURCE_ISIN']}, Security Master symbol: {new_rules['SYMBOL_SECURITY_MASTER']}, "
            f"EQUITY_L symbol: {new_rules['SYMBOL_EQUITY_L']}, ambiguous: {new_rules['AMBIGUOUS']}, "
            f"not found: {new_rules['NOT_FOUND']})"
        )
        if new_rules["isin_differs"]:
            out.write(
                f"  held under a different ISIN (ISIN changed after a split?): {new_rules['isin_differs']} "
                "- these stay in manual identity review; update the asset's ISIN if NSE's is current"
            )

        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=list(rows[0]) if rows else ["symbol"])
        writer.writeheader()
        writer.writerows(rows)
        path = reports_dir() / "corporate_action_matching.csv"
        try:
            atomic_write_text(path, buffer.getvalue())
            out.write(f"Details: {path}")
        except OSError as exc:
            self.stderr.write(f"Could not write {path}: {exc}")
