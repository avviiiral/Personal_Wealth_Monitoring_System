"""Yahoo Finance corporate-action ingestion.

Yahoo is a supplementary, best-effort source. Its public data is not an
authoritative exchange register and does not provide a dependable ISIN for
every event. Callers must preserve that limitation and require the existing
identity-review workflow when the source does not supply an ISIN.
"""
import logging
import re
from datetime import date
from decimal import Decimal, InvalidOperation

import pandas as pd
import yfinance as yf

from corporate_actions.models import CorporateActionType

logger = logging.getLogger(__name__)

YAHOO_QUOTE_URL = "https://finance.yahoo.com/quote/{symbol}/"


def normalize_yahoo_symbol(symbol):
    """Normalize held Indian equity symbols without guessing a BSE mapping."""
    value = str(symbol or "").strip().upper()
    if not value:
        return ""
    if value.endswith((".NS", ".BO")):
        return value
    return f"{value}.NS"


def _as_date(value):
    if value is None or value == "":
        return None
    try:
        stamp = pd.Timestamp(value)
        if pd.isna(stamp):
            return None
        # Yahoo event indexes are calendar dates in the listing's timezone.
        return stamp.date()
    except (TypeError, ValueError, OverflowError):
        return None


def _decimal(value):
    if value is None or value == "":
        return None
    try:
        result = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def _ratio(value):
    """Parse a Yahoo numeric ratio or an explicit N:M ratio."""
    number = _decimal(value)
    if number is not None and number > 0:
        return number
    match = re.search(r"(\d+(?:\.\d+)?)\s*[:/]\s*(\d+(?:\.\d+)?)", str(value or ""))
    if not match:
        return None
    left, right = _decimal(match.group(1)), _decimal(match.group(2))
    if left is None or right is None or left <= 0 or right <= 0:
        return None
    return left / right


def _action_type(type_value, description="", ratio=None):
    text = f"{type_value or ''} {description or ''}".strip().lower()
    if "bonus" in text:
        return CorporateActionType.BONUS
    if "dividend" in text or "distribution" in text:
        return CorporateActionType.CASH_DIVIDEND
    if "split" in text or "subdivision" in text or "sub-division" in text:
        parsed_ratio = _ratio(ratio)
        if "reverse" in text or (parsed_ratio is not None and parsed_ratio < 1):
            return CorporateActionType.REVERSE_SPLIT
        return CorporateActionType.STOCK_SPLIT
    return None


class YahooFinanceCorporateActionsProvider:
    """Fetch Yahoo historical and announced actions for one held equity."""

    def __init__(self, ticker_factory=None):
        self.ticker_factory = ticker_factory or yf.Ticker

    @staticmethod
    def _in_range(event_date, since, until):
        return event_date is not None and (since is None or event_date >= since) and (
            until is None or event_date <= until
        )

    def fetch_symbol(self, symbol, since=None, until=None):
        yahoo_symbol = normalize_yahoo_symbol(symbol)
        if not yahoo_symbol:
            return []
        if since and until and since > until:
            raise ValueError("Yahoo Finance corporate-actions start date cannot be after end date.")

        ticker = self.ticker_factory(yahoo_symbol)
        events = {}
        errors = []

        # Fetch dividends and splits through their documented Series APIs.
        # This avoids depending on get_actions()'s aggregate return shape.
        try:
            dividends = ticker.get_dividends(period="max")
            if dividends is not None and not dividends.empty:
                for index, value in dividends.items():
                    event_date = _as_date(index)
                    amount = _decimal(value)
                    if not self._in_range(event_date, since, until) or amount is None or amount <= 0:
                        continue
                    event = self._event(
                        yahoo_symbol, event_date, CorporateActionType.CASH_DIVIDEND,
                        amount=amount, description="Historical cash dividend",
                        origin="historical_dividends",
                    )
                    events[(event_date, event["action_type"])] = event
        except Exception as exc:
            errors.append(f"historical dividends: {exc}")
            logger.warning("Yahoo historical dividends failed for %s: %s", yahoo_symbol, exc)

        try:
            splits = ticker.get_splits(period="max")
            if splits is not None and not splits.empty:
                for index, value in splits.items():
                    event_date = _as_date(index)
                    split = _ratio(value)
                    if not self._in_range(event_date, since, until) or split is None or split <= 0:
                        continue
                    # Yahoo's historical splits series can encode bonus issues
                    # as non-integral adjustment factors (for example 1.5 for a
                    # 1:2 bonus). The ratio alone cannot distinguish a bonus from
                    # a split, so only classify integral split factors here.
                    # Ambiguous factors remain visible for manual review and are
                    # never silently posted to the portfolio ledger.
                    if split < 1:
                        action_type = CorporateActionType.REVERSE_SPLIT
                    elif split == split.to_integral_value():
                        action_type = CorporateActionType.STOCK_SPLIT
                    else:
                        action_type = None
                    event = self._event(
                        yahoo_symbol, event_date, action_type, ratio=split,
                        description=(
                            "Historical stock split" if action_type
                            else f"Unclassified historical ratio action (factor {split})"
                        ),
                        origin="historical_splits",
                    )
                    if action_type is None:
                        event["unclassified_ratio"] = split
                    events[(event_date, action_type or "UNCLASSIFIED_RATIO")] = event
        except Exception as exc:
            errors.append(f"historical splits: {exc}")
            logger.warning("Yahoo historical splits failed for %s: %s", yahoo_symbol, exc)

        # Newer yfinance releases may expose an announced-actions endpoint.
        # The project's pinned 1.5.2 release does not; in that case retain the
        # historical dividend/split results without treating the missing optional
        # capability as a per-symbol provider failure.
        announced_actions = getattr(ticker, "get_corporate_actions", None)
        if callable(announced_actions):
            try:
                announced = announced_actions()
                if announced is not None and not announced.empty:
                    for index, row in announced.iterrows():
                        event_date = _as_date(index)
                        if not self._in_range(event_date, since, until):
                            continue
                        values = {str(key).strip().lower().replace(" ", "_"): value for key, value in row.items()}
                        type_value = values.get("type", "")
                        description = values.get("description", "")
                        ratio = _ratio(values.get("ratio"))
                        action_type = _action_type(type_value, description, ratio)
                        if action_type is None:
                            continue
                        amount = _decimal(values.get("amount"))
                        if action_type == CorporateActionType.CASH_DIVIDEND and (amount is None or amount <= 0):
                            continue
                        if action_type in {CorporateActionType.STOCK_SPLIT, CorporateActionType.REVERSE_SPLIT, CorporateActionType.BONUS} and (
                            ratio is None or ratio <= 0
                        ):
                            # Do not import an unquantified ratio event into a model
                            # that requires old_units/new_units for ratio actions.
                            continue
                        event = self._event(
                            yahoo_symbol, event_date, action_type, amount=amount,
                            ratio=ratio, description=str(description or type_value),
                            origin="announced_corporate_actions",
                        )
                        # Prefer announced data when it overlaps historical actions.
                        events[(event_date, action_type)] = event
            except Exception as exc:
                errors.append(f"announced actions: {exc}")
                logger.warning("Yahoo announced corporate actions failed for %s: %s", yahoo_symbol, exc)
        else:
            logger.debug(
                "Installed yfinance does not expose get_corporate_actions for %s; "
                "using historical dividend/split endpoints only.",
                yahoo_symbol,
            )

        if errors and not events:
            raise RuntimeError(
                f"Yahoo Finance returned no corporate actions for {yahoo_symbol}; "
                + " | ".join(errors)
            )
        return sorted(
            events.values(),
            key=lambda item: (
                item["ex_date"],
                str(item.get("action_type") or "UNCLASSIFIED"),
            ),
        )

    @staticmethod
    def _event(symbol, event_date, action_type, amount=None, ratio=None, description="", origin=""):
        ratio_actions = {
            CorporateActionType.STOCK_SPLIT,
            CorporateActionType.REVERSE_SPLIT,
            CorporateActionType.BONUS,
        }
        old_units = new_units = None
        if action_type in ratio_actions and ratio is not None and ratio > 0:
            # Yahoo expresses split factors as new/old. Store the same
            # entitlement convention as PWMS: old units, then new units.
            if ratio >= 1:
                old_units, new_units = Decimal("1"), ratio
            else:
                old_units, new_units = Decimal("1") / ratio, Decimal("1")
        return {
            "exchange": "NSE" if symbol.endswith(".NS") else "BSE",
            "symbol": symbol.rsplit(".", 1)[0],
            "company_name": "",
            # Yahoo does not provide a sufficiently reliable source ISIN here.
            # The existing PWMS workflow will require explicit identity approval.
            "isin": "",
            "source_isin": "",
            "source_isin_required": True,
            "action_type": action_type,
            "ex_date": event_date,
            "record_date": None,
            "payment_date": None,
            "dividend_per_share": amount if action_type == CorporateActionType.CASH_DIVIDEND else None,
            "old_units": old_units,
            "new_units": new_units,
            "status": "",
            "purpose": description,
            "source_url": YAHOO_QUOTE_URL.format(symbol=symbol),
            "provider_origin": origin,
        }
