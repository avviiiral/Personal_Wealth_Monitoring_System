from datetime import date
from decimal import Decimal
from unittest.mock import Mock

import pandas as pd
from django.test import SimpleTestCase

from corporate_actions.models import CorporateActionType
from corporate_actions.audit import extract_dividend_amount, extract_entitlement_ratio
from corporate_actions.reconciliation import match_yahoo_event_to_nse

from corporate_actions.providers.yahoo_finance import (
    YahooFinanceCorporateActionsProvider,
    normalize_yahoo_symbol,
)


class YahooFinanceCorporateActionsProviderTests(SimpleTestCase):
    def test_normalizes_symbols_without_overwriting_exchange_suffix(self):
        self.assertEqual(normalize_yahoo_symbol("reliance"), "RELIANCE.NS")
        self.assertEqual(normalize_yahoo_symbol("reliance.ns"), "RELIANCE.NS")
        self.assertEqual(normalize_yahoo_symbol("500325.BO"), "500325.BO")
        self.assertEqual(normalize_yahoo_symbol(""), "")

    def test_fetches_historical_dividend_and_split_actions(self):
        ticker = Mock()
        ticker.get_dividends.return_value = pd.Series(
            [2.5], index=pd.to_datetime(["2026-06-01"])
        )
        ticker.get_splits.return_value = pd.Series(
            [2.0], index=pd.to_datetime(["2026-07-01"])
        )
        ticker.get_corporate_actions.return_value = pd.DataFrame()
        provider = YahooFinanceCorporateActionsProvider(ticker_factory=Mock(return_value=ticker))

        events = provider.fetch_symbol("RELIANCE.NS", date(2026, 1, 1), date(2026, 12, 31))

        self.assertEqual(len(events), 2)
        dividend = next(row for row in events if row["action_type"] == CorporateActionType.CASH_DIVIDEND)
        split = next(row for row in events if row["action_type"] == CorporateActionType.STOCK_SPLIT)
        self.assertEqual(dividend["dividend_per_share"], Decimal("2.5"))
        self.assertEqual(dividend["ex_date"], date(2026, 6, 1))
        self.assertEqual(split["old_units"], Decimal("1"))
        self.assertEqual(split["new_units"], Decimal("2"))
        self.assertEqual(split["isin"], "")
        self.assertTrue(split["source_isin_required"])
        ticker.get_dividends.assert_called_once_with(period="max")
        ticker.get_splits.assert_called_once_with(period="max")
        ticker.get_corporate_actions.assert_called_once_with()

    def test_missing_announced_actions_method_uses_historical_endpoints(self):
        class LegacyTicker:
            def get_dividends(self, period="max"):
                return pd.Series([1.25], index=pd.to_datetime(["2026-05-10"]))

            def get_splits(self, period="max"):
                return pd.Series(dtype=float)

        provider = YahooFinanceCorporateActionsProvider(ticker_factory=lambda symbol: LegacyTicker())

        events = provider.fetch_symbol("RELIANCE.NS", date(2026, 1, 1), date(2026, 12, 31))

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["action_type"], CorporateActionType.CASH_DIVIDEND)
        self.assertEqual(events[0]["dividend_per_share"], Decimal("1.25"))
        self.assertEqual(events[0]["provider_origin"], "historical_dividends")

    def test_announced_actions_are_included_and_preferred_for_duplicate_date(self):
        ticker = Mock()
        ticker.get_dividends.return_value = pd.Series(
            [1.0], index=pd.to_datetime(["2026-08-01"])
        )
        ticker.get_splits.return_value = pd.Series(dtype=float)
        ticker.get_corporate_actions.return_value = pd.DataFrame(
            {
                "Type": ["Dividend", "Bonus"],
                "Amount": [1.5, None],
                "Ratio": [None, "1:2"],
                "Description": ["Interim dividend", "Bonus issue"],
            },
            index=pd.to_datetime(["2026-08-01", "2026-09-01"]),
        )
        provider = YahooFinanceCorporateActionsProvider(ticker_factory=Mock(return_value=ticker))

        events = provider.fetch_symbol("TCS", date(2026, 1, 1), date(2027, 1, 1))

        dividend = next(row for row in events if row["action_type"] == CorporateActionType.CASH_DIVIDEND)
        bonus = next(row for row in events if row["action_type"] == CorporateActionType.BONUS)
        self.assertEqual(dividend["dividend_per_share"], Decimal("1.5"))
        self.assertEqual(bonus["old_units"], Decimal("2"))
        self.assertEqual(bonus["new_units"], Decimal("1"))
        self.assertEqual(bonus["ex_date"], date(2026, 9, 1))

    def test_non_integer_historical_split_factor_is_not_assumed_to_be_a_split(self):
        ticker = Mock()
        ticker.get_dividends.return_value = pd.Series(dtype=float)
        ticker.get_splits.return_value = pd.Series(
            [1.5], index=pd.to_datetime(["2026-06-04"])
        )
        ticker.get_corporate_actions.return_value = pd.DataFrame()
        provider = YahooFinanceCorporateActionsProvider(ticker_factory=Mock(return_value=ticker))

        events = provider.fetch_symbol("TRENT", date(2026, 1, 1), date(2026, 12, 31))

        self.assertEqual(len(events), 1)
        self.assertIsNone(events[0]["action_type"])
        self.assertEqual(events[0]["unclassified_ratio"], Decimal("1.5"))
        self.assertIn("Unclassified historical ratio action", events[0]["purpose"])

    def test_reverse_split_is_classified_from_ratio_below_one(self):
        ticker = Mock()
        ticker.get_dividends.return_value = pd.Series(dtype=float)
        ticker.get_splits.return_value = pd.Series(
            [0.1], index=pd.to_datetime(["2026-10-01"])
        )
        ticker.get_corporate_actions.return_value = pd.DataFrame()
        provider = YahooFinanceCorporateActionsProvider(ticker_factory=Mock(return_value=ticker))

        events = provider.fetch_symbol("ABC", date(2026, 1, 1), date(2026, 12, 31))

        self.assertEqual(events[0]["action_type"], CorporateActionType.REVERSE_SPLIT)
        self.assertEqual(events[0]["old_units"], Decimal("10"))
        self.assertEqual(events[0]["new_units"], Decimal("1"))

    def test_filters_out_of_range_events(self):
        ticker = Mock()
        ticker.get_dividends.return_value = pd.Series(
            [1.0], index=pd.to_datetime(["2025-12-31"])
        )
        ticker.get_splits.return_value = pd.Series(dtype=float)
        ticker.get_corporate_actions.return_value = pd.DataFrame()
        provider = YahooFinanceCorporateActionsProvider(ticker_factory=Mock(return_value=ticker))

        self.assertEqual(
            provider.fetch_symbol("ABC", date(2026, 1, 1), date(2026, 12, 31)),
            [],
        )

    def test_provider_failure_is_reported_when_both_sources_fail(self):
        ticker = Mock()
        ticker.get_dividends.side_effect = RuntimeError("dividend history unavailable")
        ticker.get_splits.side_effect = RuntimeError("split history unavailable")
        ticker.get_corporate_actions.side_effect = RuntimeError("announced feed unavailable")
        provider = YahooFinanceCorporateActionsProvider(ticker_factory=Mock(return_value=ticker))

        with self.assertRaisesRegex(RuntimeError, "returned no corporate actions"):
            provider.fetch_symbol("ABC", date(2026, 1, 1), date(2026, 12, 31))

    def test_unclassified_yahoo_ratio_is_corroborated_as_nse_bonus(self):
        nse_record = {
            "symbol": "TRENT",
            "ex_date": date(2026, 6, 4),
            "purpose": "Bonus issue in the ratio of 1:2",
            "company_name": "Trent Limited",
        }
        yahoo_event = {
            "symbol": "TRENT",
            "ex_date": date(2026, 6, 4),
            "action_type": None,
            "unclassified_ratio": Decimal("1.5"),
        }
        result = match_yahoo_event_to_nse(
            yahoo_event, [nse_record],
            classify_action=lambda purpose: CorporateActionType.BONUS if "bonus" in purpose.lower() else None,
            extract_ratio=extract_entitlement_ratio,
            extract_dividend=extract_dividend_amount,
        )
        self.assertEqual(result["status"], "CORROBORATED")
        self.assertIs(result["matched_record"], nse_record)

    def test_yahoo_event_with_different_nse_ratio_is_not_corroborated(self):
        nse_record = {
            "symbol": "ABC",
            "ex_date": date(2026, 6, 4),
            "purpose": "Stock split from Rs. 10 to Rs. 5",
        }
        yahoo_event = {
            "symbol": "ABC",
            "ex_date": date(2026, 6, 4),
            "action_type": CorporateActionType.STOCK_SPLIT,
            "old_units": Decimal("1"),
            "new_units": Decimal("3"),
        }
        result = match_yahoo_event_to_nse(
            yahoo_event, [nse_record],
            classify_action=lambda purpose: CorporateActionType.STOCK_SPLIT if "split" in purpose.lower() else None,
            extract_ratio=extract_entitlement_ratio,
            extract_dividend=extract_dividend_amount,
        )
        self.assertEqual(result["status"], "NSE_CONFLICT")
        self.assertIsNone(result["matched_record"])

    def test_same_date_without_matching_nse_action_type_is_conflict(self):
        nse_record = {
            "symbol": "ABC",
            "ex_date": date(2026, 6, 4),
            "purpose": "Interim dividend of Rs. 2 per share",
        }
        yahoo_event = {
            "symbol": "ABC",
            "ex_date": date(2026, 6, 4),
            "action_type": CorporateActionType.STOCK_SPLIT,
            "old_units": Decimal("1"),
            "new_units": Decimal("2"),
        }
        result = match_yahoo_event_to_nse(
            yahoo_event, [nse_record],
            classify_action=lambda purpose: CorporateActionType.CASH_DIVIDEND if "dividend" in purpose.lower() else None,
            extract_ratio=extract_entitlement_ratio,
            extract_dividend=extract_dividend_amount,
        )
        self.assertEqual(result["status"], "NSE_CONFLICT")

    def test_yahoo_event_without_same_nse_symbol_and_ex_date_is_not_checked(self):
        result = match_yahoo_event_to_nse(
            {"symbol": "ABC", "ex_date": date(2026, 6, 4), "action_type": CorporateActionType.CASH_DIVIDEND},
            [],
            classify_action=lambda purpose: None,
            extract_ratio=extract_entitlement_ratio,
            extract_dividend=extract_dividend_amount,
        )
        self.assertEqual(result["status"], "NO_NSE_MATCH")
