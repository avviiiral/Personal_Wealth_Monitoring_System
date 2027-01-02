from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from investments.models import (
    Asset, AssetCategory, SecurityIdentifierMapping,
    SecurityIdentityDiscoveryCheckpoint, Transaction, TransactionType,
)
from investments.services.historical_identity_discovery import (
    HistoricalIdentityDiscoveryService, IdentifierEvidence,
)
from users.models import FamilyGroup


class HistoricalIdentityDiscoveryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="identity_history", password="pw")
        self.family = FamilyGroup.objects.create(name="Identity History Family")
        self.asset = Asset.objects.create(
            owner=self.user, family=self.family, name="Example Limited",
            category=AssetCategory.STOCK, isin="INE000A01011",
        )
        self.tx = Transaction.objects.create(
            owner=self.user, family=self.family, asset=self.asset,
            transaction_type=TransactionType.BUY, transaction_date=date(2015, 1, 1),
            quantity="10", price_per_unit="100", amount="1000")

    def evidence(self, **overrides):
        values = dict(
            asset_id=self.asset.pk, identifier_type="ISIN", identifier_value="INE000A01011",
            exchange="NSE", valid_from=date(2010, 1, 1), valid_to=date(2016, 9, 11),
            source="OFFICIAL_ANNOUNCEMENT",
            source_reference="https://www.nseindia.com/example.pdf",
            verification_status="VERIFIED", confidence="0.9900",
            evidence={"document": "official"},
        )
        values.update(overrides)
        return IdentifierEvidence(**values)

    def test_verified_historical_isin_resolves_only_inside_interval(self):
        HistoricalIdentityDiscoveryService.persist_evidence(self.evidence())
        match = HistoricalIdentityDiscoveryService.resolve_identifier(
            identifier_type="ISIN", value="INE000A01011", exchange="NSE",
            event_date=date(2016, 9, 10))
        self.assertEqual(match["status"], "MATCHED")
        outside = HistoricalIdentityDiscoveryService.resolve_identifier(
            identifier_type="ISIN", value="INE000A01011", exchange="NSE",
            event_date=date(2016, 9, 12))
        self.assertEqual(outside["status"], "UNRESOLVED")

    def test_pending_mapping_never_resolves(self):
        HistoricalIdentityDiscoveryService.persist_evidence(
            self.evidence(verification_status="PENDING"))
        result = HistoricalIdentityDiscoveryService.resolve_identifier(
            identifier_type="ISIN", value="INE000A01011", exchange="NSE",
            event_date=date(2015, 1, 1))
        self.assertEqual(result["status"], "UNRESOLVED")

    def test_dry_run_does_not_write(self):
        result = HistoricalIdentityDiscoveryService.persist_evidence(self.evidence(), dry_run=True)
        self.assertEqual(result, "would_create")
        self.assertEqual(SecurityIdentifierMapping.objects.count(), 0)

    def test_duplicate_discovery_is_idempotent(self):
        item = self.evidence()
        HistoricalIdentityDiscoveryService.persist_evidence(item)
        HistoricalIdentityDiscoveryService.persist_evidence(item)
        self.assertEqual(SecurityIdentifierMapping.objects.count(), 1)

    def test_identifier_conflict_is_quarantined(self):
        other = Asset.objects.create(owner=self.user, family=self.family,
            name="Other Limited", category=AssetCategory.STOCK, isin="INE999A01011")
        HistoricalIdentityDiscoveryService.persist_evidence(self.evidence())
        result = HistoricalIdentityDiscoveryService.persist_evidence(self.evidence(asset_id=other.pk))
        self.assertEqual(result, "conflict")
        self.assertFalse(SecurityIdentifierMapping.objects.filter(verification_status="VERIFIED").exists())

    def test_unknown_validity_cannot_resolve_historically(self):
        item = self.evidence(valid_from=None, valid_to=None)
        HistoricalIdentityDiscoveryService.persist_evidence(item)
        result = HistoricalIdentityDiscoveryService.resolve_identifier(
            identifier_type="ISIN", value="INE000A01011", exchange="NSE",
            event_date=date(2015, 1, 1))
        self.assertEqual(result["status"], "UNRESOLVED")

    def test_dated_official_document_is_required_for_verification(self):
        with self.assertRaises(ValueError):
            HistoricalIdentityDiscoveryService.discover_from_document(
                asset=self.asset, identifier_type="ISIN", identifier_value="INE000A01011",
                exchange="NSE", valid_from=None, valid_to=None, source="NSE",
                source_reference="https://www.nseindia.com/example.pdf", document_bytes=b"pdf")

    def test_transaction_ledger_is_preserved(self):
        # Reload persisted DecimalField values before taking the snapshot.
        # A newly-created Django model instance may still hold the original
        # string inputs until it is refreshed from the database.
        self.tx.refresh_from_db()
        before = (self.tx.transaction_date, self.tx.quantity, self.tx.amount)
        HistoricalIdentityDiscoveryService.persist_evidence(self.evidence())
        self.tx.refresh_from_db()
        self.assertEqual((self.tx.transaction_date, self.tx.quantity, self.tx.amount), before)

    def test_discovery_dry_run_does_not_create_checkpoints(self):
        class EmptyProvider:
            name = "NSE_SECURITY_MASTER"

            def discover(self, asset, since, until):
                return iter(())

        with patch.object(HistoricalIdentityDiscoveryService, "PROVIDERS", (EmptyProvider(),)):
            result = HistoricalIdentityDiscoveryService.discover_asset(
                self.asset,
                since=date(2017, 1, 1),
                until=date(2027, 1, 1),
                dry_run=True,
                force_refresh=True,
                exchange="NSE",
            )

        self.assertEqual(result["providers"], 1)
        self.assertEqual(SecurityIdentityDiscoveryCheckpoint.objects.count(), 0)


    def test_nse_mii_parser_normalizes_udiff_and_legacy_headers(self):
        import gzip
        from investments.services.historical_identity_discovery import NSEHistoricalSecurityMasterProvider

        payload = gzip.compress(
            b"TckrSymb,SctySrs,ISIN,FinInstrmNm,STATUS\n"
            b"RELIANCE,EQ,INE002A01018,Reliance Industries Limited,Active\n"
        )
        rows = NSEHistoricalSecurityMasterProvider.parse_master(payload)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["symbol"], "RELIANCE")
        self.assertEqual(rows[0]["isin"], "INE002A01018")
        self.assertEqual(rows[0]["series"], "EQ")
        self.assertEqual(rows[0]["company_name"], "Reliance Industries Limited")

    def test_nse_mii_parser_rejects_invalid_gzip_and_empty_identity_rows(self):
        from investments.services.historical_identity_discovery import NSEHistoricalSecurityMasterProvider

        with self.assertRaisesRegex(ValueError, "valid gzip"):
            NSEHistoricalSecurityMasterProvider.parse_master(b"not-gzip")

        import gzip
        payload = gzip.compress(b"SYMBOL,SERIES,ISIN\n,,\n")
        with self.assertRaisesRegex(ValueError, "no rows"):
            NSEHistoricalSecurityMasterProvider.parse_master(payload)

    def test_nse_mii_snapshot_is_pending_and_not_historically_resolvable(self):
        from investments.services.historical_identity_discovery import NSEHistoricalSecurityMasterProvider

        item = IdentifierEvidence(
            asset_id=self.asset.pk, identifier_type="ISIN", identifier_value="INE000A01011",
            exchange="NSE", valid_from=date(2024, 2, 5), valid_to=date(2024, 2, 5),
            source="NSE_HISTORICAL_MII_MASTER",
            source_reference="https://nsearchives.nseindia.com/content/cm/NSE_CM_security_05022024.csv.gz",
            verification_status="PENDING", confidence="0.8000",
            evidence={"snapshot_only": True, "series": "EQ"},
            document_hash="a" * 64,
        )
        HistoricalIdentityDiscoveryService.persist_evidence(item)
        result = HistoricalIdentityDiscoveryService.resolve_identifier(
            identifier_type="ISIN", value="INE000A01011", exchange="NSE",
            event_date=date(2024, 2, 5))
        self.assertEqual(result["status"], "UNRESOLVED")

    def test_nse_mii_snapshot_dates_start_on_publication_start_date(self):
        from investments.services.historical_identity_discovery import NSEHistoricalSecurityMasterProvider

        dates = list(NSEHistoricalSecurityMasterProvider._trading_dates(
            date(2024, 2, 2), date(2024, 2, 6)))
        self.assertEqual(dates, [date(2024, 2, 5), date(2024, 2, 6)])

    def test_nse_mii_matches_historical_issuer_name_after_symbol_and_isin_change(self):
        from investments.services.historical_identity_discovery import NSEHistoricalSecurityMasterProvider

        asset = Asset.objects.create(
            owner=self.user, family=self.family, name="Reliance Industries Limited",
            category=AssetCategory.STOCK, symbol="NEWRELIANCE.NS", isin="INE999A01099",
        )
        old_observation = {
            "symbol": "RELIANCE", "isin": "INE002A01018",
            "series": "EQ", "company_name": "Reliance Industries Limited", "status": "Active",
        }
        self.assertTrue(NSEHistoricalSecurityMasterProvider._asset_matches(asset, old_observation))

    def test_nse_mii_symbol_match_requires_name_corroboration(self):
        from investments.services.historical_identity_discovery import NSEHistoricalSecurityMasterProvider

        asset = Asset.objects.create(
            owner=self.user, family=self.family, name="Reliance Industries Limited",
            category=AssetCategory.STOCK, symbol="RELIANCE.NS", isin="",
        )
        row = {
            "symbol": "RELIANCE", "isin": "INE002A01018",
            "series": "EQ", "company_name": "Reliance Industries Limited", "status": "Active",
        }
        self.assertTrue(NSEHistoricalSecurityMasterProvider._asset_matches(asset, row))
        row["company_name"] = "Reliance Power Limited"
        self.assertFalse(NSEHistoricalSecurityMasterProvider._asset_matches(asset, row))

    def test_nse_mii_archive_fetch_failure_is_cached_across_assets(self):
        import requests
        from django.core.cache import cache
        from investments.services.historical_identity_discovery import (
            NSEArchiveAccessError, NSEHistoricalSecurityMasterProvider,
        )

        snapshot_date = date(2024, 2, 5)
        date_token = snapshot_date.strftime("%d%m%Y")
        cache_key = f"pwms:security-identity:nse-mii:{date_token}:v1"
        cache.delete(cache_key)
        self.addCleanup(cache.delete, cache_key)

        other_asset = Asset.objects.create(
            owner=self.user, family=self.family, name="Another Example Limited",
            category=AssetCategory.STOCK, isin="INE111A01011",
        )
        provider = NSEHistoricalSecurityMasterProvider()

        with patch(
            "investments.services.historical_identity_discovery.requests.get",
            side_effect=requests.Timeout("read timed out"),
        ) as mocked_get:
            for asset in (self.asset, other_asset):
                with self.assertRaises(NSEArchiveAccessError):
                    list(provider.discover(asset, snapshot_date, snapshot_date))

        self.assertEqual(mocked_get.call_count, 1)
        self.assertEqual(mocked_get.call_args.kwargs["timeout"], (5, 15))

    def test_nse_mii_not_found_archive_is_cached_as_unavailable(self):
        from unittest.mock import Mock
        from django.core.cache import cache
        from investments.services.historical_identity_discovery import NSEHistoricalSecurityMasterProvider

        snapshot_date = date(2024, 2, 6)
        date_token = snapshot_date.strftime("%d%m%Y")
        cache_key = f"pwms:security-identity:nse-mii:{date_token}:v1"
        cache.delete(cache_key)
        self.addCleanup(cache.delete, cache_key)

        other_asset = Asset.objects.create(
            owner=self.user, family=self.family, name="Third Example Limited",
            category=AssetCategory.STOCK, isin="INE222A01011",
        )
        response = Mock(status_code=404)
        provider = NSEHistoricalSecurityMasterProvider()

        with patch(
            "investments.services.historical_identity_discovery.requests.get",
            return_value=response,
        ) as mocked_get:
            self.assertEqual(list(provider.discover(self.asset, snapshot_date, snapshot_date)), [])
            self.assertEqual(list(provider.discover(other_asset, snapshot_date, snapshot_date)), [])

        self.assertEqual(mocked_get.call_count, 1)

    def test_failed_discovery_is_not_suppressed_by_recent_successful_checkpoint(self):
        from django.utils import timezone
        from investments.services.historical_identity_discovery import NSEArchiveAccessError

        class FailingProvider:
            name = "TEST_RECENT_SUCCESS"

            def discover(self, asset, since, until):
                raise NSEArchiveAccessError("NSE archive temporarily unavailable")

        checkpoint = SecurityIdentityDiscoveryCheckpoint.objects.create(
            provider="TEST_RECENT_SUCCESS",
            scope=f"asset:{self.asset.pk}",
            last_success_at=timezone.now(),
            last_error="A previous retry failed",
            last_window_start=date(2024, 2, 5),
            last_window_end=date(2024, 2, 5),
        )

        with self.assertLogs(
            "investments.services.historical_identity_discovery",
            level="WARNING",
        ):
            result = HistoricalIdentityDiscoveryService.discover_with_providers(
                self.asset,
                providers=(FailingProvider(),),
                since=date(2024, 2, 5),
                until=date(2024, 2, 5),
                dry_run=False,
                force_refresh=False,
            )

        checkpoint.refresh_from_db()
        self.assertEqual(result["failures"], 1)
        self.assertIsNotNone(checkpoint.last_success_at)
        self.assertIn("temporarily unavailable", checkpoint.last_error)

    def test_checkpoint_is_scoped_and_unique(self):
        checkpoint, created = SecurityIdentityDiscoveryCheckpoint.objects.get_or_create(
            provider="TEST", scope=f"asset:{self.asset.pk}")
        self.assertTrue(created)
        same, created_again = SecurityIdentityDiscoveryCheckpoint.objects.get_or_create(
            provider="TEST", scope=f"asset:{self.asset.pk}")
        self.assertFalse(created_again)
        self.assertEqual(checkpoint.pk, same.pk)
