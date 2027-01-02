import json
import os
import tempfile
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.core.management import call_command
from django.db import connection
from django.test import TestCase

from corporate_actions.audit import (
    extract_dividend_amount,
    extract_entitlement_ratio,
    inspect_isin_exposures,
    inspect_symbol_identity_candidates,
    build_event_audit,
    mark_duplicate_events,
)
from corporate_actions.models import (
    CorporateAction,
    CorporateActionExposure,
    CorporateActionNotification,
    CorporateActionReconciliation,
)
from investments.models import Asset, AssetCategory, AssetUnderlyingHolding, Holding
from mutual_funds.models import MutualFundHolding, MutualFundScheme
from mutual_funds.underlying_models import MutualFundUnderlying
from users.models import FamilyGroup
from django.contrib.auth.models import User



class CorporateActionLegacySchemaCompatibilityTests(TestCase):
    def test_legacy_corporate_action_columns_exist_in_database(self):
        with connection.cursor() as cursor:
            columns = {
                column.name
                for column in connection.introspection.get_table_description(
                    cursor, CorporateAction._meta.db_table
                )
            }

        expected_columns = {
            "cash_in_lieu_price",
            "cost_allocation_ratio",
            "resulting_security_name",
        }
        self.assertTrue(
            expected_columns.issubset(columns),
            f"Missing corporate-action columns: {sorted(expected_columns - columns)}",
        )


class CorporateActionAuditParsingTests(TestCase):
    def test_extracts_explicit_dividend_per_share(self):
        self.assertEqual(extract_dividend_amount("Dividend - Rs 4 Per Share"), Decimal("4"))
        self.assertEqual(extract_dividend_amount("Interim dividend of ₹ 2.50 each share"), Decimal("2.50"))
        self.assertEqual(extract_dividend_amount("Dividend - Re 1 Per Share"), Decimal("1"))
        self.assertEqual(extract_dividend_amount("Dividend - Re 0.125 Per Share"), Decimal("0.125"))
        self.assertEqual(extract_dividend_amount("Interim Dividend - Re 0.60 Per Sh"), Decimal("0.60"))
        self.assertIsNone(extract_dividend_amount("Dividend recommended"))

    def test_extracts_bonus_ratio_as_old_units_then_new_units(self):
        self.assertEqual(extract_entitlement_ratio("Bonus 1:2", "BONUS"), (2, 1))
        self.assertEqual(extract_entitlement_ratio("Bonus issue", "BONUS"), (None, None))

    def test_ncrps_bonus_ratio_is_not_treated_as_ordinary_equity_entitlement(self):
        self.assertEqual(
            extract_entitlement_ratio("Scheme Of Arrangement - Bonus Ncrps 3:1", "BONUS"),
            (None, None),
        )

    def test_extracts_split_ratio_from_explicit_face_values(self):
        self.assertEqual(
            extract_entitlement_ratio("Face value split from Rs. 10/- to Rs. 1/-", "STOCK_SPLIT"),
            (Decimal("1"), Decimal("10")),
        )
        self.assertEqual(extract_entitlement_ratio("Stock split approved", "STOCK_SPLIT"), (None, None))

    def test_source_isin_mismatch_blocks_exact_exposure_match(self):
        from corporate_actions.audit import build_event_audit
        event = {
            "isin": "INE238A01034", "source_isin": "INE238A01026",
            "resolved_isin": "INE238A01034", "source_isin_required": True,
            "action_type": "CASH_DIVIDEND", "purpose": "Dividend - Rs 1 Per Share",
            "ex_date": date(2026, 7, 10),
        }
        with patch("corporate_actions.audit.inspect_isin_exposures", return_value=(
            {"direct_equity": [{"investment_id": 1}], "mutual_fund": [], "pms": []}, []
        )):
            audit = build_event_audit(event, "NSE", "", {"purpose": event["purpose"]})
        self.assertEqual(audit["reconciliation_status"], "ISIN_MISMATCH")
        self.assertEqual(audit["validation_status"], "MANUAL_REVIEW")
        self.assertEqual(audit["isin"], "INE238A01026")

    @patch("corporate_actions.audit.inspect_isin_exposures", return_value=(
        {"direct_equity": [], "mutual_fund": [], "pms": []}, []
    ))
    def test_audit_uses_explicit_provider_ratio_for_reverse_split(self, inspect_exposures):
        from corporate_actions.audit import build_event_audit
        event = {
            "action_type": "REVERSE_SPLIT", "source_isin": "", "isin": "",
            "source_isin_required": True, "symbol": "EXAMPLE",
            "ex_date": date(2026, 10, 1),
            "old_units": Decimal("10"), "new_units": Decimal("1"),
            "purpose": "Historical reverse stock split",
        }
        audit = build_event_audit(event, "YAHOO_FINANCE", "", {})
        self.assertEqual(audit["old_units"], "10")
        self.assertEqual(audit["new_units"], "1")
        self.assertTrue(audit["identity_match_required"])
        inspect_exposures.assert_called_once_with("")

    def test_duplicate_detection_uses_isin_type_and_ex_date(self):
        rows = [
            {"isin": "INE000A01000", "action_type": "CASH_DIVIDEND", "ex_date": "2026-06-01",
             "validation_status": "VALID", "review_reasons": []},
            {"isin": "INE000A01000", "action_type": "CASH_DIVIDEND", "ex_date": "2026-06-01",
             "validation_status": "VALID", "review_reasons": []},
            {"isin": "INE000A01000", "action_type": "BONUS", "ex_date": "2026-06-01",
             "validation_status": "VALID", "review_reasons": []},
        ]
        mark_duplicate_events(rows)
        self.assertEqual(rows[1]["duplicate_of"], 0)
        self.assertIsNone(rows[2]["duplicate_of"])


    def test_required_source_identity_never_falls_back_to_current_asset_isin(self):
        from corporate_actions.audit import build_event_audit
        event = {
            "action_type": "CASH_DIVIDEND", "isin": "", "source_isin": "",
            "source_isin_required": True, "resolved_isin": "INE000A01011",
            "symbol": "EXAMPLE", "ex_date": date(2026, 6, 1),
            "dividend_per_share": "1.50",
            "historical_identity_status": "UNRESOLVED",
        }
        with patch("corporate_actions.audit.inspect_isin_exposures", return_value=(
            {"direct_equity": [], "mutual_fund": [], "pms": []}, []
        )) as inspect:
            audit = build_event_audit(event, "NSE_CORPORATE_ACTIONS", "", {})
        inspect.assert_called_once_with("")
        self.assertIsNone(audit["isin"])
        self.assertTrue(audit["identity_match_required"])
        self.assertEqual(audit["historical_identity_status"], "UNRESOLVED")
        self.assertEqual(audit["reconciliation_status"], "IDENTITY_REVIEW_REQUIRED")
        self.assertTrue(any("verified historical ISIN mapping" in reason for reason in audit["review_reasons"]))

    def test_verified_historical_isin_is_used_for_event_date_audit(self):
        from corporate_actions.audit import build_event_audit
        event = {
            "action_type": "CASH_DIVIDEND", "isin": "", "source_isin": "",
            "source_isin_required": True, "resolved_isin": "INE999Z99999",
            "historical_isin": "INE000A01011",
            "historical_identity_status": "MATCHED",
            "symbol": "EXAMPLE", "ex_date": date(2026, 6, 1),
            "dividend_per_share": "1.50",
        }
        expected = {"direct_equity": [], "mutual_fund": [], "pms": []}
        with patch("corporate_actions.audit.inspect_isin_exposures", return_value=(expected, [])) as inspect:
            audit = build_event_audit(event, "NSE_CORPORATE_ACTIONS", "", {})
        inspect.assert_called_once_with("INE000A01011")
        self.assertEqual(audit["isin"], "INE000A01011")
        self.assertEqual(audit["historical_identity_status"], "MATCHED")
        self.assertFalse(audit["identity_match_required"])



class CorporateActionExposureAuditTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="audit-test", password="test-password")
        self.family = FamilyGroup.objects.create(name="Audit family")
        self.isin = "INE000A01000"

    def test_symbol_candidates_are_informational_and_never_become_verified_isin(self):
        asset = Asset.objects.create(
            owner=self.user, family=self.family, name="Current Held Equity",
            category=AssetCategory.STOCK, symbol="TESTCO.NS", isin=self.isin,
        )
        Holding.objects.create(owner=self.user, family=self.family, asset=asset, quantity=Decimal("25"))
        zero = Asset.objects.create(
            owner=self.user, family=self.family, name="Zero Holding",
            category=AssetCategory.STOCK, symbol="TESTCO", isin="INE000A01001",
        )
        Holding.objects.create(owner=self.user, family=self.family, asset=zero, quantity=Decimal("0"))
        inactive = Asset.objects.create(
            owner=self.user, family=self.family, name="Inactive Holding",
            category=AssetCategory.STOCK, symbol="TESTCO", isin="INE000A01002", is_active=False,
        )
        Holding.objects.create(owner=self.user, family=self.family, asset=inactive, quantity=Decimal("9"))

        candidates = inspect_symbol_identity_candidates("testco")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["asset_id"], asset.id)
        self.assertEqual(candidates[0]["current_isin"], self.isin)
        self.assertEqual(Decimal(candidates[0]["quantity"]), Decimal("25"))

        event = {
            "action_type": "CASH_DIVIDEND", "source_isin": "",
            "source_isin_required": True, "resolved_isin": self.isin,
            "symbol": "TESTCO", "ex_date": date(2026, 6, 1),
            "dividend_per_share": "1.25", "historical_identity_status": "UNRESOLVED",
        }
        empty_exposures = {"direct_equity": [], "mutual_fund": [], "pms": []}
        with patch("corporate_actions.audit.inspect_isin_exposures", return_value=(empty_exposures, [])) as inspect:
            audit = build_event_audit(event, "YAHOO_FINANCE", "", {})
        inspect.assert_called_once_with("")
        self.assertIsNone(audit["isin"])
        self.assertIsNone(audit["historical_isin"])
        self.assertEqual(audit["historical_identity_status"], "UNRESOLVED")
        self.assertEqual(audit["reconciliation_status"], "IDENTITY_REVIEW_REQUIRED")
        self.assertEqual(audit["exposure_counts"]["direct_equity"], 0)
        self.assertEqual(audit["identity_candidate_count"], 1)
        self.assertEqual(audit["identity_candidates"][0]["current_isin"], self.isin)

    def test_symbol_candidate_audit_retains_all_duplicate_symbol_assets(self):
        first = Asset.objects.create(
            owner=self.user, family=self.family, name="First Candidate",
            category=AssetCategory.STOCK, symbol="DUPCO", isin="INE000A01003",
        )
        second = Asset.objects.create(
            owner=self.user, family=self.family, name="Second Candidate",
            category=AssetCategory.STOCK, symbol="DUPCO.NS", isin="INE000A01004",
        )
        Holding.objects.create(owner=self.user, family=self.family, asset=first, quantity=Decimal("1"))
        Holding.objects.create(owner=self.user, family=self.family, asset=second, quantity=Decimal("2"))
        candidates = inspect_symbol_identity_candidates("DUPCO.NS")
        self.assertEqual({item["asset_id"] for item in candidates}, {first.id, second.id})


    def test_exact_isin_finds_direct_equity_mutual_fund_and_pms(self):
        direct = Asset.objects.create(
            owner=self.user, family=self.family, name="Direct Equity",
            category=AssetCategory.STOCK, isin=self.isin, symbol="AUDIT",
        )
        Holding.objects.create(owner=self.user, family=self.family, asset=direct, quantity=Decimal("12"))
        scheme = MutualFundScheme.objects.create(
            owner=self.user, family=self.family, scheme_name="Audit Mutual Fund",
        )
        MutualFundHolding.objects.create(
            owner=self.user, family=self.family, scheme=scheme, units=Decimal("5"),
        )
        MutualFundUnderlying.objects.create(
            scheme=scheme, security_name="Underlying Equity", isin=self.isin,
            security_key=self.isin, percentage_of_nav=Decimal("2.5"),
            portfolio_date=date(2026, 10, 31),
        )
        pms_asset = Asset.objects.create(
            owner=self.user, family=self.family, name="PMS Portfolio",
            category=AssetCategory.OTHER,
        )
        Holding.objects.create(owner=self.user, family=self.family, asset=pms_asset, quantity=Decimal("1"))
        AssetUnderlyingHolding.objects.create(
            owner=self.user, family=self.family, asset=pms_asset,
            stock_name="Underlying Equity", isin=self.isin,
            holding_percentage=Decimal("3.0"),
        )

        exposures, errors = inspect_isin_exposures(self.isin)
        self.assertEqual(errors, [])
        self.assertEqual(len(exposures["direct_equity"]), 1)
        self.assertEqual(len(exposures["mutual_fund"]), 1)
        self.assertEqual(len(exposures["pms"]), 1)
        self.assertEqual(inspect_isin_exposures("INE999Z99999")[0]["direct_equity"], [])

    @patch("corporate_actions.management.commands.monitor_corporate_actions.HistoricalIdentityDiscoveryService.resolve_identifier")
    @patch("corporate_actions.management.commands.monitor_corporate_actions.YahooFinanceCorporateActionsProvider.fetch_symbol")
    def test_yahoo_refresh_preserves_nse_provenance_and_pending_reconciliation(
        self, fetch_symbol, resolve_identifier
    ):
        asset = Asset.objects.create(
            owner=self.user, family=self.family, name="Test Company Limited",
            category=AssetCategory.STOCK, symbol="TESTCO.NS", isin=self.isin,
        )
        Holding.objects.create(owner=self.user, family=self.family, asset=asset, quantity=Decimal("10"))
        action = CorporateAction.objects.create(
            owner=self.user,
            action_type="CASH_DIVIDEND",
            security_name="Test Company Limited",
            isin="",
            symbol="TESTCO",
            exchange="NSE",
            ex_date=date(2026, 6, 1),
            record_date=date(2026, 6, 2),
            cash_per_unit=Decimal("1.50"),
            source="NSE_CORPORATE_ACTIONS",
            source_reference="https://www.nseindia.com/original-event",
            status="PENDING",
            notes="Original review note",
            metadata={
                "provider": "nse_corporate_actions_api",
                "purpose": "Dividend - Rs 1.50 Per Share",
                "raw": {"source_event_id": "NSE-123"},
            },
        )
        reconciliation = CorporateActionReconciliation.objects.create(
            action=action,
            owner=self.user,
            status="PENDING_USER_APPROVAL",
            identity_match_method="SYMBOL",
            candidate_asset_ids=[asset.id],
            idempotency_key="b" * 64,
        )
        fetch_symbol.return_value = [{
            "exchange": "NSE", "symbol": "TESTCO", "company_name": "Test Company Limited",
            "purpose": "Historical cash dividend", "isin": "", "source_isin": "",
            "source_isin_required": True, "resolved_isin": "",
            "action_type": "CASH_DIVIDEND", "ex_date": date(2026, 6, 1),
            "record_date": None, "payment_date": None,
            "dividend_per_share": Decimal("1.75"), "old_units": None, "new_units": None,
            "status": "", "source_url": "https://finance.yahoo.com/quote/TESTCO.NS/",
            "provider_origin": "historical_actions",
        }]
        resolve_identifier.return_value = {"status": "UNRESOLVED"}

        call_command(
            "monitor_corporate_actions", "--source", "yahoo",
            "--since", "2026-01-01", "--until", "2026-12-31",
            verbosity=0,
        )

        action.refresh_from_db()
        reconciliation.refresh_from_db()
        self.assertEqual(CorporateAction.objects.filter(owner=self.user).count(), 1)
        self.assertEqual(action.pk, CorporateAction.objects.get(owner=self.user).pk)
        self.assertEqual(action.source, "YAHOO_FINANCE")
        self.assertEqual(action.status, "PENDING")
        self.assertEqual(action.notes, "Original review note")
        self.assertEqual(action.record_date, date(2026, 6, 2))
        self.assertEqual(action.cash_per_unit, Decimal("1.75"))
        self.assertEqual(action.source_reference, "https://finance.yahoo.com/quote/TESTCO.NS/")
        self.assertEqual(action.metadata["primary_source"], "YAHOO_FINANCE")
        self.assertEqual(
            action.metadata["source_provenance"]["NSE_CORPORATE_ACTIONS"]["source_reference"],
            "https://www.nseindia.com/original-event",
        )
        self.assertEqual(
            action.metadata["source_provenance"]["NSE_CORPORATE_ACTIONS"]["metadata"]["raw"]["source_event_id"],
            "NSE-123",
        )
        self.assertEqual(
            action.metadata["source_provenance"]["YAHOO_FINANCE"]["source_reference"],
            "https://finance.yahoo.com/quote/TESTCO.NS/",
        )
        self.assertEqual(reconciliation.status, "PENDING_USER_APPROVAL")
        self.assertIsNone(reconciliation.selected_asset_id)
        self.assertIsNone(reconciliation.reviewed_at)
        self.assertEqual(reconciliation.candidate_asset_ids, [asset.id])

    @patch("corporate_actions.management.commands.monitor_corporate_actions.YahooFinanceCorporateActionsProvider.fetch_symbol")
    def test_yahoo_dry_run_requires_identity_review_and_does_not_mutate_database(self, fetch_symbol):
        asset = Asset.objects.create(
            owner=self.user, name="Audit Direct Equity", category=AssetCategory.STOCK,
            symbol="AUDIT", isin=self.isin,
        )
        Holding.objects.create(owner=self.user, asset=asset, quantity=Decimal("10"))
        fetch_symbol.return_value = [{
            "exchange": "NSE", "symbol": "AUDIT", "company_name": "",
            "purpose": "Historical cash dividend", "isin": "", "source_isin": "",
            "source_isin_required": True, "resolved_isin": "",
            "action_type": "CASH_DIVIDEND", "ex_date": date(2026, 6, 1),
            "record_date": None, "payment_date": None,
            "dividend_per_share": Decimal("2.50"), "old_units": None, "new_units": None,
            "status": "", "source_url": "https://finance.yahoo.com/quote/AUDIT.NS/",
            "provider_origin": "historical_actions",
        }]
        before = {
            "actions": CorporateAction.objects.count(),
            "exposures": CorporateActionExposure.objects.count(),
            "reconciliations": CorporateActionReconciliation.objects.count(),
            "notifications": CorporateActionNotification.objects.count(),
        }
        with tempfile.TemporaryDirectory() as directory:
            report_path = os.path.join(directory, "yahoo_corporate_actions_audit.json")
            call_command(
                "monitor_corporate_actions", "--source", "yahoo", "--since", "2026-01-01",
                "--until", "2026-12-31", "--dry-run", "--report-json", report_path,
                verbosity=0,
            )
            with open(report_path, encoding="utf-8") as report_file:
                report = json.load(report_file)
        after = {
            "actions": CorporateAction.objects.count(),
            "exposures": CorporateActionExposure.objects.count(),
            "reconciliations": CorporateActionReconciliation.objects.count(),
            "notifications": CorporateActionNotification.objects.count(),
        }
        self.assertEqual(before, after)
        self.assertEqual(report["summary"]["yahoo_records"], 1)
        self.assertEqual(report["summary"]["yahoo_symbols"], 1)
        self.assertEqual(report["events"][0]["source"], "YAHOO_FINANCE")
        self.assertTrue(report["events"][0]["identity_match_required"])
        self.assertEqual(report["events"][0]["reconciliation_status"], "IDENTITY_REVIEW_REQUIRED")
        self.assertEqual(report["events"][0]["dividend_per_share"], "2.50")


    @patch("corporate_actions.management.commands.monitor_corporate_actions.HistoricalIdentityDiscoveryService.resolve_identifier")
    @patch("corporate_actions.management.commands.monitor_corporate_actions.YahooFinanceCorporateActionsProvider.fetch_symbol")
    def test_yahoo_event_uses_only_verified_dated_isin_mapping(self, fetch_symbol, resolve_identifier):
        asset = Asset.objects.create(
            owner=self.user, name="Audit Direct Equity", category=AssetCategory.STOCK,
            symbol="AUDIT", isin=self.isin,
        )
        Holding.objects.create(owner=self.user, asset=asset, quantity=Decimal("10"))
        fetch_symbol.return_value = [{
            "exchange": "NSE", "symbol": "AUDIT", "company_name": "Audit Direct Equity",
            "purpose": "Historical cash dividend", "isin": "", "source_isin": "",
            "source_isin_required": True, "resolved_isin": "",
            "action_type": "CASH_DIVIDEND", "ex_date": date(2026, 6, 1),
            "record_date": None, "payment_date": None,
            "dividend_per_share": Decimal("2.50"), "old_units": None, "new_units": None,
            "status": "", "source_url": "https://finance.yahoo.com/quote/AUDIT.NS/",
            "provider_origin": "historical_actions",
        }]
        mapping = type("Mapping", (), {"identifier_value": self.isin})()
        resolve_identifier.side_effect = [
            {"status": "MATCHED", "asset": asset, "mapping": object()},
            {"status": "MATCHED", "asset": asset, "mapping": mapping},
        ]
        with tempfile.TemporaryDirectory() as directory:
            report_path = os.path.join(directory, "historical_identity_audit.json")
            call_command(
                "monitor_corporate_actions", "--source", "yahoo", "--since", "2026-01-01",
                "--until", "2026-12-31", "--dry-run", "--report-json", report_path,
                verbosity=0,
            )
            with open(report_path, encoding="utf-8") as report_file:
                report = json.load(report_file)
        self.assertEqual(resolve_identifier.call_count, 2)
        self.assertEqual(resolve_identifier.call_args_list[0].kwargs["identifier_type"], "NSE_SYMBOL")
        self.assertEqual(resolve_identifier.call_args_list[1].kwargs["identifier_type"], "ISIN")
        self.assertEqual(report["events"][0]["historical_identity_status"], "MATCHED")
        self.assertEqual(report["events"][0]["isin"], self.isin)
        self.assertFalse(report["events"][0]["identity_match_required"])
        self.assertEqual(report["events"][0]["reconciliation_status"], "MATCHED_EXPOSURE")
        self.assertEqual(report["events"][0]["exposure_counts"]["direct_equity"], 1)

    @patch("corporate_actions.management.commands.monitor_corporate_actions.HistoricalIdentityDiscoveryService.resolve_identifier")
    @patch("corporate_actions.management.commands.monitor_corporate_actions.NseCorporateActionsProvider.fetch_symbol")
    def test_live_nse_event_without_historical_isin_enters_identity_approval(self, fetch_symbol, resolve_identifier):
        asset = Asset.objects.create(
            owner=self.user, name="Audit Direct Equity", category=AssetCategory.STOCK,
            isin=self.isin, symbol="AUDIT",
        )
        Holding.objects.create(owner=self.user, asset=asset, quantity=Decimal("10"))
        fetch_symbol.return_value = [{
            "exchange": "NSE", "symbol": "AUDIT", "company_name": "Audit Direct Equity",
            "purpose": "Dividend - Rs 4 Per Share", "isin": "",
            "ex_date": date(2026, 6, 1), "record_date": date(2026, 6, 2),
            "payment_date": None, "status": "",
            "source_url": "https://www.nseindia.com/companies-listing/corporate-filings-actions?symbol=AUDIT",
            "raw": {"symbol": "AUDIT", "subject": "Dividend - Rs 4 Per Share"},
        }]
        resolve_identifier.return_value = {"status": "UNRESOLVED"}
        call_command(
            "monitor_corporate_actions", "--source", "nse",
            "--since", "2026-01-01", "--until", "2026-12-31",
            verbosity=0,
        )
        action = CorporateAction.objects.get(owner=self.user, symbol="AUDIT")
        self.assertEqual(action.isin, "")
        self.assertEqual(action.status, "PENDING")
        self.assertEqual(action.action_type, "CASH_DIVIDEND")
        self.assertEqual(action.cash_per_unit, Decimal("4"))
        self.assertEqual(action.resulting_security_name, "")
        reconciliation = CorporateActionReconciliation.objects.get(action=action, owner=self.user)
        self.assertEqual(reconciliation.status, "PENDING_USER_APPROVAL")
        self.assertEqual(reconciliation.candidate_asset_ids, [asset.id])
        self.assertTrue(CorporateActionNotification.objects.filter(action=action, owner=self.user).exists())
        self.assertTrue(CorporateActionExposure.objects.filter(
            action=action, owner=self.user, exposure_type="DIRECT", investment_id=asset.id
        ).exists())
        resolve_identifier.assert_called_once()

    @patch("corporate_actions.management.commands.monitor_corporate_actions.NseCorporateActionsProvider.fetch_symbol")
    def test_dry_run_json_report_does_not_mutate_database(self, fetch_symbol):
        asset = Asset.objects.create(
            owner=self.user, name="Audit Direct Equity", category=AssetCategory.STOCK,
            isin=self.isin, symbol="AUDIT",
        )
        Holding.objects.create(owner=self.user, asset=asset, quantity=Decimal("10"))
        fetch_symbol.return_value = [{
            "exchange": "NSE", "symbol": "AUDIT", "company_name": "Audit Limited",
            "purpose": "Dividend - Rs 4 Per Share", "isin": self.isin,
            "ex_date": date(2026, 6, 1), "record_date": date(2026, 6, 2),
            "payment_date": None, "status": "", "source_url": "https://www.nseindia.com/companies-listing/corporate-filings-actions?symbol=AUDIT",
            "raw": {"symbol": "AUDIT", "subject": "Dividend - Rs 4 Per Share"},
        }]
        before = {
            "actions": CorporateAction.objects.count(),
            "exposures": CorporateActionExposure.objects.count(),
            "reconciliations": CorporateActionReconciliation.objects.count(),
            "notifications": CorporateActionNotification.objects.count(),
            "transactions": __import__("investments.models", fromlist=["Transaction"]).Transaction.objects.count(),
        }
        with tempfile.TemporaryDirectory() as directory:
            report_path = os.path.join(directory, "corporate_actions_audit.json")
            call_command(
                "monitor_corporate_actions", "--source", "nse", "--since", "2026-01-01",
                "--until", "2026-11-03", "--dry-run", "--report-json", report_path,
                verbosity=0,
            )
            with open(report_path, encoding="utf-8") as report_file:
                report = json.load(report_file)
        after = {
            "actions": CorporateAction.objects.count(),
            "exposures": CorporateActionExposure.objects.count(),
            "reconciliations": CorporateActionReconciliation.objects.count(),
            "notifications": CorporateActionNotification.objects.count(),
            "transactions": __import__("investments.models", fromlist=["Transaction"]).Transaction.objects.count(),
        }
        self.assertEqual(before, after)
        self.assertEqual(report["summary"]["audit_records"], 1)
        self.assertEqual(report["events"][0]["dividend_per_share"], "4")
        self.assertEqual(report["events"][0]["exposure_counts"]["direct_equity"], 1)
