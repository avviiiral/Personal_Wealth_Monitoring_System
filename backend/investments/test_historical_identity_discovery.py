from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from investments.models import (
    Asset, AssetCategory, SecurityIdentifierMapping,
    SecurityIdentityDiscoveryCheckpoint, SecurityIdentifierRelationship, Transaction, TransactionType,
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
            verification_status="PENDING", confidence="0.9900",
            evidence={"document": "official"}, document_hash="a" * 64,
        )
        values.update(overrides)
        return IdentifierEvidence(**values)

    def persist_verified_evidence(self, item):
        result = HistoricalIdentityDiscoveryService.persist_evidence(item)
        self.assertIn(result, {"created", "duplicate"})
        mapping = SecurityIdentifierMapping.objects.get(
            asset_id=item.asset_id,
            identifier_type=item.identifier_type,
            identifier_value=item.identifier_value,
            valid_from=item.valid_from,
            source=item.source,
        )
        HistoricalIdentityDiscoveryService.review_mapping(
            mapping.pk, verified=True, valid_from=item.valid_from,
            valid_to=item.valid_to, evidence_reference=item.source_reference,
            reviewer=self.user,
        )
        return mapping

    def test_verified_historical_isin_resolves_only_inside_interval(self):
        self.persist_verified_evidence(self.evidence())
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
        self.persist_verified_evidence(self.evidence())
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

    def test_discovered_evidence_cannot_self_mark_verified(self):
        item = self.evidence(verification_status="VERIFIED")
        result = HistoricalIdentityDiscoveryService.persist_evidence(item)
        self.assertEqual(result, "rejected")
        self.assertEqual(SecurityIdentifierMapping.objects.count(), 0)

    def test_verified_identifier_relationship_resolves_historical_isin(self):
        self.persist_verified_evidence(self.evidence(
            identifier_value="INE000A01012", valid_from=date(2010, 1, 1),
            valid_to=date(2016, 12, 31)))
        self.persist_verified_evidence(self.evidence(
            identifier_value="INE000A01020", valid_from=date(2017, 1, 1),
            valid_to=None))
        edge = SecurityIdentifierRelationship.objects.create(
            asset=self.asset, from_identifier="INE000A01012", to_identifier="INE000A01020",
            identifier_type="ISIN", relationship_type="IDENTIFIER_CHANGE",
            effective_date=date(2017, 1, 1), source="OFFICIAL_ISSUER_REPORT",
            source_reference="https://issuer.example/report.pdf",
            source_document_hash="a" * 64, review_status="VERIFIED")
        result = HistoricalIdentityDiscoveryService.resolve_identifier(
            identifier_type="ISIN", value="INE000A01012", exchange="NSE",
            event_date=date(2017, 2, 1))
        self.assertEqual(result["status"], "MATCHED")
        self.assertEqual(result["relationship"].pk, edge.pk)

    def test_merger_relationship_never_collapses_security_identity(self):
        HistoricalIdentityDiscoveryService.persist_evidence(self.evidence(
            identifier_value="INE000A01012", valid_from=date(2010, 1, 1),
            valid_to=date(2016, 12, 31)))
        HistoricalIdentityDiscoveryService.persist_evidence(self.evidence(
            identifier_value="INE000A01020", valid_from=date(2017, 1, 1),
            valid_to=None))
        SecurityIdentifierRelationship.objects.create(
            asset=self.asset, from_identifier="INE000A01012", to_identifier="INE000A01020",
            identifier_type="ISIN", relationship_type="MERGER",
            effective_date=date(2017, 1, 1), source="OFFICIAL_ISSUER_REPORT",
            source_reference="https://issuer.example/merger.pdf",
            source_document_hash="b" * 64, review_status="VERIFIED")
        result = HistoricalIdentityDiscoveryService.resolve_identifier(
            identifier_type="ISIN", value="INE000A01012", exchange="NSE",
            event_date=date(2017, 2, 1))
        self.assertEqual(result["status"], "UNRESOLVED")

    def test_relationship_discovery_stays_pending_and_is_idempotent(self):
        kwargs = dict(
            asset=self.asset, from_identifier="INE000A01012", to_identifier="INE000A01020",
            relationship_type="FACE_VALUE_SUBDIVISION", effective_date=date(2017, 1, 1),
            source="ISSUER_REPORT", source_reference="https://issuer.example/report.pdf",
            document_bytes=b"official-pdf-evidence", numerator="1", denominator="10",
        )
        self.assertEqual(HistoricalIdentityDiscoveryService.create_relationship(**kwargs), "created")
        self.assertEqual(HistoricalIdentityDiscoveryService.create_relationship(**kwargs), "duplicate")
        edge = SecurityIdentifierRelationship.objects.get()
        self.assertEqual(edge.review_status, "PENDING")

    def test_checkpoint_is_scoped_and_unique(self):
        checkpoint, created = SecurityIdentityDiscoveryCheckpoint.objects.get_or_create(
            provider="TEST", scope=f"asset:{self.asset.pk}")
        self.assertTrue(created)
        same, created_again = SecurityIdentityDiscoveryCheckpoint.objects.get_or_create(
            provider="TEST", scope=f"asset:{self.asset.pk}")
        self.assertFalse(created_again)
        self.assertEqual(checkpoint.pk, same.pk)
