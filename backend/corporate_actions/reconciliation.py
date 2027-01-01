"""Conservative cross-source matching for supplementary Yahoo corporate actions."""
from decimal import Decimal, InvalidOperation

from corporate_actions.providers.nse import normalize_nse_symbol


def _decimal(value):
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _yahoo_ratio_factor(event):
    # Yahoo's unclassified historical ratio is a total new/old factor.
    unclassified = _decimal(event.get("unclassified_ratio"))
    if unclassified is not None and unclassified > 0:
        return unclassified
    old_units = _decimal(event.get("old_units"))
    new_units = _decimal(event.get("new_units"))
    if old_units is None or new_units is None or old_units <= 0 or new_units <= 0:
        return None
    if event.get("action_type") == "BONUS":
        # Yahoo's announced bonus ratio represents bonus shares per existing
        # shares; total post-event factor includes the original shares.
        return Decimal("1") + (new_units / old_units)
    return new_units / old_units


def _nse_ratio_factor(record, action_type, extract_ratio):
    old_units, new_units = extract_ratio(record.get("purpose", ""), action_type)
    if old_units is None or new_units is None or old_units <= 0 or new_units <= 0:
        return None
    if action_type == "BONUS":
        return Decimal("1") + (new_units / old_units)
    return new_units / old_units


def match_yahoo_event_to_nse(
    yahoo_event,
    nse_records,
    *,
    classify_action,
    extract_ratio,
    extract_dividend,
):
    """Match by exact NSE symbol, ex-date and action type, then verify terms.

    Returns a serializable result plus the matched NSE record (for internal use).
    No ISIN is inferred from a held portfolio asset or from a current-only
    security master; historical identifier validity needs dated evidence.
    """
    symbol = normalize_nse_symbol(yahoo_event.get("symbol"))
    event_date = yahoo_event.get("ex_date")
    if not symbol or not event_date:
        return {"status": "NOT_CHECKED", "reason": "Yahoo symbol or ex-date unavailable.", "matched_record": None}

    candidates = [
        row for row in nse_records
        if normalize_nse_symbol(row.get("symbol")) == symbol
        and row.get("ex_date") == event_date
    ]
    if not candidates:
        return {"status": "NO_NSE_MATCH", "reason": "No NSE event with the same symbol and ex-date.", "matched_record": None}

    yahoo_type = yahoo_event.get("action_type")
    yahoo_factor = _yahoo_ratio_factor(yahoo_event)
    if yahoo_type is None and yahoo_event.get("unclassified_ratio") is not None:
        possible_types = {classify_action(row.get("purpose")) for row in candidates}
        possible_types.discard(None)
        if len(possible_types) == 1:
            yahoo_type = next(iter(possible_types))
    typed = [row for row in candidates if classify_action(row.get("purpose")) == yahoo_type]
    if not yahoo_type or not typed:
        return {"status": "NSE_CONFLICT", "reason": "Same symbol and ex-date exist, but action type does not agree.", "matched_record": candidates[0] if len(candidates) == 1 else None, "nse_candidate_found": True}

    verified = []
    partial = []
    for row in typed:
        if yahoo_type in {"BONUS", "STOCK_SPLIT", "REVERSE_SPLIT"}:
            nse_factor = _nse_ratio_factor(row, yahoo_type, extract_ratio)
            if yahoo_factor is not None and nse_factor is not None:
                if yahoo_factor == nse_factor:
                    verified.append(row)
            else:
                # The event identity agrees, but at least one source lacks a
                # parseable ratio. Preserve the NSE record and keep the Yahoo
                # row as audit-only rather than allowing it to overwrite NSE.
                partial.append(row)
        elif yahoo_type == "CASH_DIVIDEND":
            yahoo_amount = _decimal(yahoo_event.get("dividend_per_share"))
            nse_amount = extract_dividend(row.get("purpose", ""))
            if yahoo_amount is not None and nse_amount is not None:
                if yahoo_amount == nse_amount:
                    verified.append(row)
            elif yahoo_amount is not None or nse_amount is not None:
                partial.append(row)
            else:
                partial.append(row)
        else:
            partial.append(row)

    if len(verified) == 1:
        row = verified[0]
        return {
            "status": "CORROBORATED",
            "reason": "Exact symbol, ex-date, action type and event terms agree with one NSE record.",
            "matched_record": row,
            "nse_candidate_found": True,
        }
    if len(verified) > 1:
        return {"status": "AMBIGUOUS", "reason": "Multiple NSE records match the Yahoo event terms.", "matched_record": None, "nse_candidate_found": True}
    if len(partial) == 1:
        row = partial[0]
        return {
            "status": "PARTIAL_MATCH",
            "reason": "Symbol, ex-date and action type agree; NSE terms are insufficient for full verification.",
            "matched_record": row,
            "nse_candidate_found": True,
        }
    if len(partial) > 1:
        return {"status": "AMBIGUOUS", "reason": "Multiple NSE records match the available event fields.", "matched_record": None, "nse_candidate_found": True}
    return {"status": "NSE_CONFLICT", "reason": "NSE event terms do not agree with Yahoo.", "matched_record": typed[0] if len(typed) == 1 else None, "nse_candidate_found": True}
