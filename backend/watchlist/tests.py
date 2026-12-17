from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from django.urls import reverse

from mutual_funds.models import AMFIMasterNAV, AMFIMasterScheme
from mutual_funds.services.amfi import AMFIService
from users.models import FamilyGroup
from rest_framework.test import APIClient

from investments.models import Asset, AssetCategory, PortfolioPosition, Transaction, TransactionType
from watchlist.models import BenchmarkMasterPoint, InvestmentProduct, MutualFundProduct, PMSProduct, PerformanceSnapshot, ProductType, WatchListEntry
from watchlist.services.ownership import OwnershipService
from watchlist.services.performance import AMFIPerformanceService
from watchlist.services.universe import AMFIUniverseService
from watchlist.services.pms import APMIPMSDiscoveryService
from watchlist.services.fund_managers import AMFIFundManagerService
from watchlist.services.benchmark import BenchmarkPerformanceService
from watchlist.services.amfi_history import WatchListAMFIHistoryService


class WatchListTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="watchlist-user", password="pw")
        family = FamilyGroup.objects.create(name="Watchlist Family")
        self.user.profile.family_groups.add(family)
        self.family = family
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_apmi_benchmark_parser_reads_official_label_value_table(self):
        html = """
        <table>
          <tr><td>PMS Provider Name</td><td>Example Portfolio Manager</td></tr>
          <tr><td>Benchmark</td><td>Nifty 500 TRI</td></tr>
        </table>
        """
        self.assertEqual(
            APMIPMSDiscoveryService._extract_benchmark(html),
            "Nifty 500 TRI",
        )

    def test_apmi_benchmark_parser_treats_placeholder_values_as_missing(self):
        for value in ("NA", "N/A", "N.A.", "-", "—", "Not Available"):
            with self.subTest(value=value):
                html = f"<table><tr><td>Benchmark</td><td>{value}</td></tr></table>"
                self.assertIsNone(APMIPMSDiscoveryService._extract_benchmark(html))

    @patch("watchlist.services.pms.requests.get")
    @patch.object(APMIPMSDiscoveryService, "_records")
    @patch.object(APMIPMSDiscoveryService, "_fetch_fund_manager_details")
    def test_apmi_universe_refresh_does_not_fetch_detail_pages(
        self, mocked_details, mocked_records, mocked_get
    ):
        mocked_get.return_value.text = "<html>APMI report</html>"
        mocked_get.return_value.raise_for_status.return_value = None
        product = InvestmentProduct.objects.create(
            product_type=ProductType.PMS,
            name="Placeholder Benchmark Strategy",
            identity_key="PMS:APMI:EXAMPLE PORTFOLIO MANAGER:IA-PLACEHOLDER",
            source="APMI",
        )
        pms_product = PMSProduct.objects.create(
            product=product,
            fund_manager="Existing Manager",
            fund_manager_checked_at=timezone.now(),
            benchmark="N/A",
            benchmark_checked_at=timezone.now(),
        )
        mocked_records.return_value = [{
            "provider": "Example Portfolio Manager",
            "name": "Placeholder Benchmark Strategy",
            "iaid": "IA-PLACEHOLDER",
            "aum": Decimal("125.50"),
            "performance": {},
            "benchmark": None,
        }]

        result = APMIPMSDiscoveryService.refresh()

        pms_product.refresh_from_db()
        self.assertIsNone(pms_product.benchmark)
        self.assertEqual(result["discovered"], 1)
        mocked_details.assert_not_called()
        mocked_get.assert_called_once()

    @patch("watchlist.services.pms.requests.get")
    @patch.object(APMIPMSDiscoveryService, "_records")
    @patch.object(APMIPMSDiscoveryService, "_fetch_fund_manager_details")
    def test_background_pms_universe_refresh_does_not_fetch_detail_pages(
        self, mocked_details, mocked_records, mocked_get
    ):
        from watchlist.services.background_refresh import BackgroundWatchListRefreshService

        mocked_get.return_value.text = "<html>APMI report</html>"
        mocked_get.return_value.raise_for_status.return_value = None
        existing_product = InvestmentProduct.objects.create(
            product_type=ProductType.PMS,
            name="Example Equity Strategy",
            identity_key="PMS:APMI:EXAMPLE PORTFOLIO MANAGER:IA-123",
            source="APMI",
        )
        PMSProduct.objects.create(
            product=existing_product,
            fund_manager="Existing Manager",
            benchmark="",
            benchmark_checked_at=timezone.now(),
        )
        mocked_records.return_value = [{
            "provider": "Example Portfolio Manager",
            "name": "Example Equity Strategy",
            "iaid": "IA-123",
            "aum": Decimal("125.50"),
            "performance": {},
            "benchmark": None,
        }]

        result = BackgroundWatchListRefreshService.refresh_pms()

        product = InvestmentProduct.objects.get(
            identity_key="PMS:APMI:EXAMPLE PORTFOLIO MANAGER:IA-123"
        )
        self.assertIsNone(product.pms.benchmark)
        self.assertEqual(result["discovered"], 1)
        mocked_details.assert_not_called()
        mocked_get.assert_called_once()

    @patch.object(APMIPMSDiscoveryService, "_fetch_fund_manager_details")
    def test_bounded_detail_enrichment_updates_benchmark_and_manager(self, mocked_details):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.PMS,
            name="Background Enrichment Strategy",
            identity_key="PMS:APMI:EXAMPLE:IA-BACKGROUND",
            source="APMI",
            external_identifier="IA-BACKGROUND",
        )
        pms_product = PMSProduct.objects.create(product=product, benchmark=None)
        mocked_details.return_value = {
            "fund_manager": "Jane Doe",
            "website": "https://www.apmiindia.org/apmi/IaInsight.htm?IAID=IA-BACKGROUND",
            "benchmark": "BSE 500 TRI",
        }

        result = APMIPMSDiscoveryService.refresh_missing_benchmarks(
            batch_size=1,
            max_workers=1,
        )

        pms_product.refresh_from_db()
        self.assertEqual(pms_product.benchmark, "BSE 500 TRI")
        self.assertEqual(pms_product.fund_manager, "Jane Doe")
        self.assertIsNotNone(pms_product.benchmark_checked_at)
        self.assertEqual(result["requested"], 1)
        self.assertEqual(result["benchmarks_updated"], 1)
        self.assertEqual(result["managers_updated"], 1)
        mocked_details.assert_called_once_with("IA-BACKGROUND")

    @patch.object(APMIPMSDiscoveryService, "_fetch_fund_manager_details")
    def test_bounded_detail_enrichment_throttles_successful_empty_benchmark(self, mocked_details):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.PMS,
            name="No Benchmark Strategy",
            identity_key="PMS:APMI:EXAMPLE:IA-NO-BENCHMARK",
            source="APMI",
            external_identifier="IA-NO-BENCHMARK",
        )
        pms_product = PMSProduct.objects.create(product=product, benchmark=None)
        mocked_details.return_value = {
            "fund_manager": None,
            "website": "https://www.apmiindia.org/apmi/IaInsight.htm?IAID=IA-NO-BENCHMARK",
            "benchmark": None,
        }

        first = APMIPMSDiscoveryService.refresh_missing_benchmarks(batch_size=1, max_workers=1)
        second = APMIPMSDiscoveryService.refresh_missing_benchmarks(batch_size=1, max_workers=1)

        pms_product.refresh_from_db()
        self.assertEqual(first["checked"], 1)
        self.assertEqual(second["requested"], 0)
        self.assertIsNotNone(pms_product.benchmark_checked_at)
        self.assertEqual(mocked_details.call_count, 1)

    def test_amfi_parser_is_data_driven(self):
        feed = "Scheme Code;ISIN1;ISIN2;Scheme Name;Plan;Option;NAV;Date;Benchmark\nProvider One\n1;INF000000001;-;Generic Equity Fund;Direct Plan;Growth;100.25;15-Sep-2026;Nifty 500 TRI\nProvider Two\n2;INF000000002;-;Another Fund;Regular Plan;IDCW;50.10;15-Sep-2026;\n"
        records = AMFIUniverseService.parse_latest_feed(feed)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["provider"], "Provider One")
        self.assertEqual(records[1]["provider"], "Provider Two")

    def test_amfi_nav_feed_does_not_invent_benchmark_values(self):
        feed = (
            "Scheme Code;ISIN;ISIN2;Scheme Name;Net Asset Value;Date\n"
            "Provider One\n"
            "1;INF000000001;-;Generic Equity Fund;100.25;15-Sep-2026\n"
        )
        record = AMFIUniverseService.parse_latest_feed(feed)[0]
        self.assertNotIn("benchmark", record)

    def test_amfi_parser_supports_six_column_legacy_format(self):
        feed = ("Scheme Code;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date\nProvider One\n1;INF000000001;-;Generic Equity Fund;100.25;15-Sep-2026\n")
        records = AMFIUniverseService.parse_latest_feed(feed)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["scheme_code"], "1")
        self.assertEqual(records[0]["isin"], "INF000000001")
        self.assertEqual(records[0]["name"], "Generic Equity Fund")
        self.assertEqual(records[0]["provider"], "Provider One")
        self.assertIsNone(records[0]["plan"])
        self.assertIsNone(records[0]["option"])
        self.assertEqual(records[0]["nav"], Decimal("100.25"))
        self.assertEqual(records[0]["date"], date(2026, 9, 15))

    def test_identity_prefers_isin(self):
        identity = AMFIUniverseService.identity({"isin": "inf123", "scheme_code": "9"})
        self.assertEqual(identity, "MUTUAL_FUND:ISIN:INF123")

    def test_duplicate_snapshot_is_upserted(self):
        product = InvestmentProduct.objects.create(product_type=ProductType.MUTUAL_FUND, name="Test Fund", identity_key="MUTUAL_FUND:SCHEME:1", source="AMFI")
        MutualFundProduct.objects.create(product=product, scheme_code="1", latest_nav=Decimal("10"))
        PerformanceSnapshot.objects.create(product=product, date="2026-09-15", nav_or_value=Decimal("10"), source="AMFI")
        PerformanceSnapshot.objects.update_or_create(product=product, date="2026-09-15", source="AMFI", defaults={"nav_or_value": Decimal("11")})
        self.assertEqual(PerformanceSnapshot.objects.filter(product=product).count(), 1)
        self.assertEqual(PerformanceSnapshot.objects.get(product=product).nav_or_value, Decimal("11"))

    def test_watchlist_api_returns_individual_manager_name_and_source_url(self):
        mutual_fund = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Manager Fund",
            identity_key="MUTUAL_FUND:SCHEME:MANAGER-FUND",
            source="AMFI",
        )
        MutualFundProduct.objects.create(
            product=mutual_fund,
            scheme_code="MANAGER-FUND",
            fund_manager="Jane Doe",
            fund_manager_website="https://example.com/jane-doe",
            aum=Decimal("100"),
        )
        pms = InvestmentProduct.objects.create(
            product_type=ProductType.PMS,
            name="Manager PMS",
            identity_key="PMS:SCHEME:MANAGER-PMS",
            source="APMI",
        )
        PMSProduct.objects.create(
            product=pms,
            fund_manager="John Smith",
            fund_manager_website="https://example.com/john-smith",
            benchmark="Nifty 50 TRI",
            aum=Decimal("100"),
        )

        mf_response = self.client.get("/api/watch-list/products/?product_type=MUTUAL_FUND")
        pms_response = self.client.get("/api/watch-list/products/?product_type=PMS")

        self.assertEqual(mf_response.status_code, 200)
        self.assertEqual(pms_response.status_code, 200)
        self.assertEqual(mf_response.data["results"][0]["mutual_fund"]["fund_manager"], "Jane Doe")
        self.assertEqual(
            mf_response.data["results"][0]["mutual_fund"]["fund_manager_website"],
            "https://example.com/jane-doe",
        )
        self.assertEqual(pms_response.data["results"][0]["pms"]["fund_manager"], "John Smith")
        self.assertEqual(
            pms_response.data["results"][0]["pms"]["fund_manager_website"],
            "https://example.com/john-smith",
        )
        self.assertEqual(pms_response.data["results"][0]["benchmark"], "Nifty 50 TRI")
        self.assertEqual(pms_response.data["results"][0]["pms"]["benchmark"], "Nifty 50 TRI")

    @patch("watchlist.services.fund_managers.requests.get")
    def test_mutual_fund_manager_refresh_persists_names_from_batch_details(self, mocked_get):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Manager Enrichment Fund",
            identity_key="MUTUAL_FUND:SCHEME:MANAGER-ENRICHMENT",
            source="AMFI",
        )
        mutual_fund = MutualFundProduct.objects.create(
            product=product,
            scheme_code="118989",
            aum=Decimal("100"),
        )
        mocked_response = Mock()
        mocked_response.json.return_value = {
            "count": 1,
            "data": [
                {
                    "scheme_code": 118989,
                    "ssd": {
                        "fund_managers": [
                            {"name": "Jane Doe", "role": "Fund Manager"},
                            {"name": "John Smith", "role": "Co-Fund Manager"},
                        ],
                        "document_url": "https://example.com/scheme-summary.pdf",
                    },
                }
            ],
        }
        mocked_get.return_value = mocked_response

        result = AMFIFundManagerService.refresh_missing()

        mutual_fund.refresh_from_db()
        self.assertEqual(result["updated"], 1)
        self.assertEqual(mutual_fund.fund_manager, "Jane Doe; John Smith")
        self.assertEqual(
            mutual_fund.fund_manager_website,
            "https://example.com/scheme-summary.pdf",
        )

    @patch("watchlist.services.fund_managers.requests.get")
    def test_missing_mutual_fund_manager_lookup_is_cached_and_retried_after_window(self, mocked_get):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Manager Unavailable Fund",
            identity_key="MUTUAL_FUND:SCHEME:MANAGER-UNAVAILABLE",
            source="AMFI",
        )
        mutual_fund = MutualFundProduct.objects.create(
            product=product,
            scheme_code="NO-MANAGER-DETAILS",
        )
        mocked_get.return_value.json.return_value = {"count": 0, "data": []}
        mocked_get.return_value.raise_for_status.return_value = None

        first_result = AMFIFundManagerService.refresh_missing()
        second_result = AMFIFundManagerService.refresh_missing()

        mutual_fund.refresh_from_db()
        self.assertEqual(first_result["checked"], 1)
        self.assertEqual(first_result["updated"], 0)
        self.assertEqual(second_result["requested"], 0)
        self.assertEqual(mocked_get.call_count, 1)
        self.assertIsNotNone(mutual_fund.fund_manager_checked_at)

        mutual_fund.fund_manager_checked_at = timezone.now() - timedelta(days=8)
        mutual_fund.save(update_fields=["fund_manager_checked_at"])
        AMFIFundManagerService.refresh_missing()
        self.assertEqual(mocked_get.call_count, 2)

    def test_api_pagination_and_filters(self):
        for index in range(3):
            product = InvestmentProduct.objects.create(product_type=ProductType.MUTUAL_FUND, name=f"Fund {index}", identity_key=f"MUTUAL_FUND:SCHEME:{index}", source="AMFI")
            MutualFundProduct.objects.create(product=product, scheme_code=str(index))
            PerformanceSnapshot.objects.create(
                product=product,
                date="2026-09-15",
                nav_or_value=Decimal("10"),
                return_1m=Decimal(str(index + 1)),
                source="AMFI",
            )
        response = self.client.get("/api/watch-list/products/?product_type=MUTUAL_FUND&page_size=2")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["results"]), 2)
        self.assertEqual(response.data["count"], 3)

    def test_api_hides_products_with_no_displayable_values(self):
        visible = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Visible Fund",
            identity_key="MUTUAL_FUND:SCHEME:VISIBLE",
            source="AMFI",
        )
        MutualFundProduct.objects.create(
            product=visible,
            scheme_code="VISIBLE",
            aum=Decimal("100"),
        )

        hidden = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Empty Fund",
            identity_key="MUTUAL_FUND:SCHEME:EMPTY",
            source="AMFI",
        )
        MutualFundProduct.objects.create(product=hidden, scheme_code="EMPTY")
        PerformanceSnapshot.objects.create(
            product=hidden,
            date="2026-09-15",
            nav_or_value=Decimal("10"),
            source="AMFI",
        )

        response = self.client.get(
            "/api/watch-list/products/?product_type=MUTUAL_FUND&page_size=100"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["name"], "Visible Fund")

    def test_watch_list_uses_latest_snapshot_for_metrics_and_performance(self):
        product = InvestmentProduct.objects.create(product_type=ProductType.MUTUAL_FUND, name="Snapshot Fund", identity_key="MUTUAL_FUND:SCHEME:SNAPSHOT", source="AMFI")
        MutualFundProduct.objects.create(product=product, scheme_code="SNAPSHOT")
        PerformanceSnapshot.objects.create(product=product, date="2026-09-14", nav_or_value=Decimal("10"), return_1m=Decimal("1"), source="AMFI")
        PerformanceSnapshot.objects.create(product=product, date="2026-09-15", nav_or_value=Decimal("11"), return_1m=Decimal("2.5"), return_1y=Decimal("12.5"), cagr=Decimal("3.75"), source="AMFI")
        response = self.client.get("/api/watch-list/products/?product_type=MUTUAL_FUND&search=Snapshot%20Fund&page_size=5")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["results"]), 1)
        result = response.data["results"][0]
        self.assertEqual(result["metrics"]["1M"], Decimal("2.5"))
        self.assertEqual(result["metrics"]["1Y"], Decimal("12.5"))
        self.assertEqual(result["metrics"]["CAGR"], Decimal("3.75"))
        self.assertEqual(len(result["performance"]), 1)
        self.assertEqual(result["performance"][0]["date"], "2026-09-15")
        self.assertEqual(Decimal(result["performance"][0]["nav_or_value"]), Decimal("11"))

    def test_owned_status_filter_matches_owned_mutual_fund(self):
        product = InvestmentProduct.objects.create(product_type=ProductType.MUTUAL_FUND, name="Owned Fund", isin="INFOWNED", identity_key="MUTUAL_FUND:ISIN:INFOWNED", source="AMFI")
        MutualFundProduct.objects.create(product=product, scheme_code="OWNED")
        asset = Asset.objects.create(owner=self.user, family=self.family, name="Owned Asset", symbol="OWNED", isin="INFOWNED", category=AssetCategory.MUTUAL_FUND)
        PortfolioPosition.objects.create(owner=self.user, family=self.family, asset=asset, quantity=1, current_value=100)
        response = self.client.get("/api/watch-list/products/?product_type=MUTUAL_FUND&status=OWNED")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["name"], "Owned Fund")

    def test_universal_status_filter_excludes_owned_mutual_fund(self):
        product = InvestmentProduct.objects.create(product_type=ProductType.MUTUAL_FUND, name="Owned Fund", isin="INFOWNED", identity_key="MUTUAL_FUND:ISIN:INFOWNED", source="AMFI")
        MutualFundProduct.objects.create(product=product, scheme_code="OWNED")
        asset = Asset.objects.create(owner=self.user, family=self.family, name="Owned Asset", symbol="OWNED", isin="INFOWNED", category=AssetCategory.MUTUAL_FUND)
        PortfolioPosition.objects.create(owner=self.user, family=self.family, asset=asset, quantity=1, current_value=100)
        response = self.client.get("/api/watch-list/products/?product_type=MUTUAL_FUND&status=UNIVERSAL")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)


    def test_watchlist_status_returns_only_watchlisted_products(self):
        watchlisted = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Watchlisted Fund",
            isin="INFWW001",
            identity_key="MUTUAL_FUND:ISIN:INFWW001",
            source="AMFI",
        )
        universal = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Universal Fund",
            isin="INFWW002",
            identity_key="MUTUAL_FUND:ISIN:INFWW002",
            source="AMFI",
        )
        MutualFundProduct.objects.create(product=watchlisted, scheme_code="WW001", aum=Decimal("100"))
        MutualFundProduct.objects.create(product=universal, scheme_code="WW002", aum=Decimal("200"))
        WatchListEntry.objects.create(user=self.user, product=watchlisted)

        response = self.client.get("/api/watch-list/products/?product_type=MUTUAL_FUND&status=WATCHLIST")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual([row["name"] for row in response.data["results"]], ["Watchlisted Fund"])
        self.assertTrue(response.data["results"][0]["is_watchlisted"])

    def test_watchlist_status_combines_with_search_provider_and_category_filters(self):
        matching = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Alpha Watch Fund",
            provider="Alpha AMC",
            category="Equity",
            identity_key="MUTUAL_FUND:SCHEME:ALPHA-WATCH",
            source="AMFI",
        )
        different_provider = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Alpha Other Fund",
            provider="Other AMC",
            category="Equity",
            identity_key="MUTUAL_FUND:SCHEME:ALPHA-OTHER",
            source="AMFI",
        )
        different_category = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Alpha Debt Fund",
            provider="Alpha AMC",
            category="Debt",
            identity_key="MUTUAL_FUND:SCHEME:ALPHA-DEBT",
            source="AMFI",
        )
        for product in (matching, different_provider, different_category):
            MutualFundProduct.objects.create(product=product, aum=Decimal("100"))
            WatchListEntry.objects.create(user=self.user, product=product)

        response = self.client.get(
            "/api/watch-list/products/?product_type=MUTUAL_FUND&status=WATCHLIST&search=Alpha&provider=Alpha%20AMC&category=Equity"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual([row["name"] for row in response.data["results"]], ["Alpha Watch Fund"])

    def test_universal_status_returns_only_non_owned_mutual_funds(self):
        watchlisted = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Universal Watchlisted Fund",
            isin="INFUN001",
            identity_key="MUTUAL_FUND:ISIN:INFUN001",
            source="AMFI",
        )
        owned = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Owned Fund",
            isin="INFOWN001",
            identity_key="MUTUAL_FUND:ISIN:INFOWN001",
            source="AMFI",
        )
        MutualFundProduct.objects.create(product=watchlisted, aum=Decimal("100"))
        MutualFundProduct.objects.create(product=owned, aum=Decimal("100"))
        WatchListEntry.objects.create(user=self.user, product=watchlisted)
        asset = Asset.objects.create(
            owner=self.user, family=self.family, name="Owned Asset",
            symbol="OWN001", isin="INFOWN001", category=AssetCategory.MUTUAL_FUND,
        )
        PortfolioPosition.objects.create(
            owner=self.user, family=self.family, asset=asset, quantity=1, current_value=100,
        )

        response = self.client.get("/api/watch-list/products/?product_type=MUTUAL_FUND&status=UNIVERSAL")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual([row["name"] for row in response.data["results"]], ["Universal Watchlisted Fund"])

    def test_all_status_returns_owned_universal_and_watchlisted_products(self):
        products = [
            InvestmentProduct.objects.create(
                product_type=ProductType.MUTUAL_FUND,
                name=name,
                isin=isin,
                identity_key=f"MUTUAL_FUND:ISIN:{isin}",
                source="AMFI",
            )
            for name, isin in (
                ("Owned Fund", "INFALL001"),
                ("Universal Fund", "INFALL002"),
                ("Watchlisted Fund", "INFALL003"),
            )
        ]
        for product in products:
            MutualFundProduct.objects.create(product=product, aum=Decimal("100"))
        WatchListEntry.objects.create(user=self.user, product=products[2])
        asset = Asset.objects.create(
            owner=self.user, family=self.family, name="Owned Asset",
            symbol="ALL001", isin="INFALL001", category=AssetCategory.MUTUAL_FUND,
        )
        PortfolioPosition.objects.create(
            owner=self.user, family=self.family, asset=asset, quantity=1, current_value=100,
        )

        response = self.client.get("/api/watch-list/products/?product_type=MUTUAL_FUND&status=ALL")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 3)
        self.assertEqual({row["name"] for row in response.data["results"]}, {
            "Owned Fund", "Universal Fund", "Watchlisted Fund",
        })

    def test_watchlist_accepts_all_supported_benchmarks(self):
        self.user.profile.role = "ADMIN"
        self.user.profile.save(update_fields=["role"])
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Benchmark Options Fund",
            identity_key="MUTUAL_FUND:SCHEME:BENCHMARK-OPTIONS",
            source="TEST",
        )
        MutualFundProduct.objects.create(product=product)

        expected = {
            "Nifty 50",
            "Nifty 100",
            "Nifty Small Cap 250",
            "Nifty Mid Cap 150",
            "BSE 500",
        }
        for benchmark in expected:
            with self.subTest(benchmark=benchmark):
                response = self.client.patch(
                    f"/api/watch-list/products/{product.id}/benchmark/",
                    {"benchmark": benchmark},
                    format="json",
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["comparison_benchmark"], benchmark)

    def test_comparison_benchmark_does_not_overwrite_source_benchmark_for_mf_or_pms(self):
        self.user.profile.role = "ADMIN"
        self.user.profile.save(update_fields=["role"])

        mutual_fund = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Source Benchmark Fund",
            identity_key="MUTUAL_FUND:SCHEME:SOURCE-BENCHMARK",
            source="TEST",
        )
        MutualFundProduct.objects.create(
            product=mutual_fund,
            scheme_code="SOURCE-BENCHMARK",
            benchmark="Nifty 50 TRI",
            aum=Decimal("100"),
        )
        pms = InvestmentProduct.objects.create(
            product_type=ProductType.PMS,
            name="Source Benchmark PMS",
            identity_key="PMS:SOURCE-BENCHMARK",
            source="TEST",
        )
        PMSProduct.objects.create(product=pms, benchmark="BSE 500 TRI", aum=Decimal("100"))

        for product, relation, source_benchmark in (
            (mutual_fund, "mutual_fund", "Nifty 50 TRI"),
            (pms, "pms", "BSE 500 TRI"),
        ):
            with self.subTest(product_type=product.product_type):
                response = self.client.patch(
                    f"/api/watch-list/products/{product.id}/benchmark/",
                    {"benchmark": "Nifty 100"},
                    format="json",
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["comparison_benchmark"], "Nifty 100")
                product.refresh_from_db()
                self.assertEqual(product.comparison_benchmark, "Nifty 100")
                source = getattr(product, relation)
                self.assertEqual(source.benchmark, source_benchmark)

                listing = self.client.get(
                    f"/api/watch-list/products/?product_type={product.product_type}"
                )
                row = next(item for item in listing.data["results"] if item["id"] == product.id)
                self.assertEqual(row["benchmark"], source_benchmark)
                self.assertEqual(row["comparison_benchmark"], "Nifty 100")

    def test_nifty_tri_history_requests_the_selected_official_index(self):
        start = date(2026, 9, 15)
        index_names = {
            "Nifty 50": "NIFTY 50",
            "Nifty 100": "NIFTY 100",
            "Nifty Small Cap 250": "NIFTY SMALLCAP 250",
            "Nifty Mid Cap 150": "NIFTY MIDCAP 150",
        }

        for benchmark, index_name in index_names.items():
            with self.subTest(benchmark=benchmark):
                session = Mock()
                response = Mock()
                response.json.return_value = {
                    "d": [{"Date": "15-Sep-2026", "TotalReturnsIndex": "100.0"}]
                }
                session.post.return_value = response
                session.get.return_value = Mock()
                with patch(
                    "watchlist.services.benchmark.curl_requests.Session",
                    return_value=session,
                ), patch.object(
                    BenchmarkPerformanceService, "MINIMUM_HISTORY_ROWS", 1
                ), patch.object(
                    BenchmarkPerformanceService, "MINIMUM_DAILY_COVERAGE_RATIO", 0
                ):
                    points = BenchmarkPerformanceService._nifty_tri_series(
                        start, start, index_name=index_name
                    )

                self.assertEqual(len(points), 1)
                self.assertEqual(points[0]["value"], 100.0)
                request_payload = session.post.call_args.kwargs.get("json")
                self.assertIsNotNone(request_payload)
                self.assertIn(f"'name':'{index_name}'", request_payload["cinfo"])
                self.assertIn(f"'indexName':'{index_name}'", request_payload["cinfo"])
                session.close.assert_called_once()

    def test_watchlist_toggle(self):
        product = InvestmentProduct.objects.create(product_type=ProductType.MUTUAL_FUND, name="Toggle Fund", identity_key="MUTUAL_FUND:SCHEME:TOGGLE", source="AMFI")
        response = self.client.post(f"/api/watch-list/products/{product.id}/toggle/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["is_watchlisted"])
        self.assertEqual(WatchListEntry.objects.filter(user=self.user, product=product).count(), 1)
        response = self.client.post(f"/api/watch-list/products/{product.id}/toggle/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["is_watchlisted"])
        self.assertFalse(WatchListEntry.objects.filter(user=self.user, product=product).exists())

    @patch("watchlist.views.prepare_mutual_fund_watchlist_history")
    def test_watchlist_toggle_prepares_new_mutual_fund_history(self, mocked_prepare):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Auto History Fund",
            identity_key="MUTUAL_FUND:SCHEME:AUTO-HISTORY",
            source="AMFI",
        )
        MutualFundProduct.objects.create(
            product=product,
            scheme_code="152075",
        )

        response = self.client.post(
            f"/api/watch-list/products/{product.id}/toggle/"
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["is_watchlisted"])
        mocked_prepare.assert_called_once_with(product)

    @patch("watchlist.views.prepare_mutual_fund_watchlist_history")
    def test_watchlist_toggle_does_not_prepare_pms_history(self, mocked_prepare):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.PMS,
            name="PMS Auto History Test",
            identity_key="PMS:SCHEME:AUTO-HISTORY",
            source="APMI",
        )
        PMSProduct.objects.create(product=product)

        response = self.client.post(
            f"/api/watch-list/products/{product.id}/toggle/"
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["is_watchlisted"])
        mocked_prepare.assert_not_called()

    @patch.object(
        AMFIService,
        "import_historical_master_navs",
        return_value={"schemes": 1, "nav_records": 7},
    )
    def test_amfi_history_service_imports_missing_master_history(self, mocked_import):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Coverage Fund",
            identity_key="MUTUAL_FUND:SCHEME:COVERAGE",
            source="AMFI",
        )
        MutualFundProduct.objects.create(product=product, scheme_code="COVERAGE")

        result = WatchListAMFIHistoryService.prepare_product(product)

        self.assertTrue(result["prepared"])
        self.assertTrue(result["downloaded"])
        self.assertEqual(result["scheme_code"], "COVERAGE")
        self.assertEqual(result["nav_records"], 7)
        mocked_import.assert_called_once()
        self.assertEqual(
            mocked_import.call_args.kwargs["scheme_codes"],
            {"COVERAGE"},
        )

    @patch("watchlist.views.prepare_mutual_fund_watchlist_history")
    def test_watchlist_bulk_add_prepares_only_new_mutual_funds(self, mocked_prepare):
        mutual_fund = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Bulk MF",
            identity_key="MUTUAL_FUND:SCHEME:BULK-MF",
            source="AMFI",
        )
        MutualFundProduct.objects.create(product=mutual_fund, scheme_code="BULK-MF")
        pms = InvestmentProduct.objects.create(
            product_type=ProductType.PMS,
            name="Bulk PMS",
            identity_key="PMS:SCHEME:BULK-PMS",
            source="APMI",
        )
        PMSProduct.objects.create(product=pms)

        response = self.client.post(
            reverse("watch-list-bulk-add"),
            {"product_ids": [mutual_fund.id, pms.id]},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["added"], 2)
        mocked_prepare.assert_called_once_with(mutual_fund)

    def test_amfi_performance_service_updates_snapshot(self):
        product = InvestmentProduct.objects.create(product_type=ProductType.MUTUAL_FUND, name="Performance Fund", isin="INFPERF", external_identifier="1", identity_key="MUTUAL_FUND:ISIN:INFPERF", source="AMFI")
        MutualFundProduct.objects.create(product=product, scheme_code="PERF")
        feed = "Scheme Code;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date\n1;INFPERF;-;Performance Fund;100;15-Sep-2026\n"
        with patch("watchlist.services.performance.requests.get") as mocked_get:
            mocked_get.return_value.text = feed
            mocked_get.return_value.raise_for_status.return_value = None
            AMFIPerformanceService.refresh()
        self.assertTrue(PerformanceSnapshot.objects.filter(product=product, source="AMFI").exists())


    @patch("watchlist.services.performance.AMFIPerformanceService.download_history")
    def test_performance_refresh_requests_only_missing_return_periods(self, mocked_download):
        latest_date = date(2026, 9, 15)
        target_date = AMFIPerformanceService._subtract_months(latest_date, 1)
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Single Missing Period Fund",
            external_identifier="1",
            identity_key="MUTUAL_FUND:SCHEME:SINGLE-MISSING-PERIOD",
            source="AMFI",
        )
        MutualFundProduct.objects.create(
            product=product,
            scheme_code="SINGLE-MISSING-PERIOD",
            option="Growth",
        )
        latest = PerformanceSnapshot.objects.create(
            product=product,
            date=latest_date,
            nav_or_value=Decimal("110"),
            return_1w=Decimal("1"),
            return_1m=None,
            return_3m=Decimal("3"),
            return_6m=Decimal("6"),
            return_1y=Decimal("12"),
            return_3y=Decimal("30"),
            return_5y=Decimal("50"),
            cagr=Decimal("8"),
            source="AMFI",
        )
        mocked_download.return_value = (
            "Scheme Code;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;"
            "Scheme Name;Net Asset Value;Date\n"
            f"1;INF000000001;-;Single Missing Period Fund;100;"
            f"{target_date.strftime('%d-%b-%Y')}\n"
        )

        result = AMFIPerformanceService.refresh()

        latest.refresh_from_db()
        self.assertEqual(mocked_download.call_count, 1)
        self.assertEqual(result["history_requests"], 1)
        self.assertEqual(latest.return_1m, Decimal("10.000000"))


    @patch.object(AMFIPerformanceService, "download_history")
    def test_performance_refresh_uses_each_products_own_latest_nav_date(self, mocked_download):
        recent_date = date(2026, 9, 15)
        stale_date = date(2022, 1, 27)
        recent_target = AMFIPerformanceService._subtract_months(recent_date, 1)
        stale_target = AMFIPerformanceService._subtract_months(stale_date, 1)

        recent = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Recent NAV Fund",
            external_identifier="RECENT-101",
            identity_key="MUTUAL_FUND:SCHEME:RECENT-101",
            source="AMFI",
        )
        MutualFundProduct.objects.create(product=recent, scheme_code="RECENT-101", option="Growth")
        recent_latest = PerformanceSnapshot.objects.create(
            product=recent,
            date=recent_date,
            nav_or_value=Decimal("110"),
            source="AMFI",
        )

        stale = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Stale NAV Fund",
            external_identifier="STALE-202",
            identity_key="MUTUAL_FUND:SCHEME:STALE-202",
            source="AMFI",
        )
        MutualFundProduct.objects.create(product=stale, scheme_code="STALE-202", option="Growth")
        stale_latest = PerformanceSnapshot.objects.create(
            product=stale,
            date=stale_date,
            nav_or_value=Decimal("220"),
            source="AMFI",
        )

        def history_response(start_date, end_date):
            if start_date.year >= 2026:
                return (
                    "Scheme Code;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;"
                    "Scheme Name;Net Asset Value;Date\\n"
                    f"RECENT-101;INFRECENT;-;Recent NAV Fund;100;"
                    f"{recent_target.strftime('%d-%b-%Y')}\\n"
                )
            return (
                "Scheme Code;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;"
                "Scheme Name;Net Asset Value;Date\\n"
                f"STALE-202;INFSTALE;-;Stale NAV Fund;200;"
                f"{stale_target.strftime('%d-%b-%Y')}\\n"
            )

        mocked_download.side_effect = history_response

        with patch.object(
            AMFIPerformanceService,
            "PERIODS",
            (("return_1m", 1),),
        ):
            result = AMFIPerformanceService.refresh()

        recent_latest.refresh_from_db()
        stale_latest.refresh_from_db()

        self.assertEqual(mocked_download.call_count, 2)
        self.assertEqual(result["history_requests"], 2)
        self.assertEqual(recent_latest.return_1m, Decimal("10.000000"))
        self.assertEqual(stale_latest.return_1m, Decimal("10.000000"))
        # A single monthly observation must never be used to manufacture CAGR.
        self.assertIsNone(recent_latest.cagr)
        self.assertIsNone(stale_latest.cagr)

    def test_performance_cagr_ignores_subannual_history(self):
        latest_date = date(2022, 1, 27)
        short_history = {
            "return_5y": {
                "date": date(2021, 12, 16),
                "nav": Decimal("0.1337"),
            }
        }

        with patch.object(
            AMFIPerformanceService,
            "PERIODS",
            (("return_5y", 60),),
        ):
            cagr = AMFIPerformanceService._calculate_cagr(
                Decimal("0.5342"),
                latest_date,
                short_history,
            )

        self.assertIsNone(cagr)

    def test_performance_return_rejects_values_outside_decimal_field_range(self):
        value = AMFIPerformanceService._return_percent(
            Decimal("100"),
            Decimal("0.000001"),
            elapsed_days=30,
        )
        self.assertIsNone(value)


class BenchmarkPerformanceTests(TestCase):
    @patch("watchlist.services.performance.requests.get")
    def test_idcw_performance_refresh_clears_nav_returns_without_history_requests(self, mocked_get):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="IDCW Performance Refresh Fund",
            external_identifier="IDCW-PERFORMANCE",
            identity_key="MUTUAL_FUND:SCHEME:IDCW-PERFORMANCE",
            source="AMFI",
        )
        MutualFundProduct.objects.create(
            product=product,
            scheme_code="IDCW-PERFORMANCE",
            option="IDCW",
        )
        snapshot = PerformanceSnapshot.objects.create(
            product=product,
            date="2026-09-28",
            nav_or_value=Decimal("10"),
            return_1m=Decimal("5"),
            return_1y=Decimal("12"),
            cagr=Decimal("8"),
            source="AMFI",
        )

        result = AMFIPerformanceService.refresh()

        snapshot.refresh_from_db()
        mocked_get.assert_not_called()
        self.assertIsNone(snapshot.return_1m)
        self.assertIsNone(snapshot.return_1y)
        self.assertIsNone(snapshot.cagr)
        self.assertEqual(result["history_requests"], 0)

    def test_bse500_csv_validation(self):
        csv_text = "Date,Close\n2021-01-01,100.0\n2021-01-04,101.5\n"
        points = BenchmarkPerformanceService._load_bse_csv(csv_text)
        self.assertEqual(points[0]["date"], "2021-01-01")
        self.assertEqual(points[-1]["value"], 101.5)

    def test_bse500_rejects_duplicate_dates(self):
        csv_text = "Date,Close\n2021-01-01,100.0\n2021-01-01,101.5\n"
        with self.assertRaises(ValueError):
            BenchmarkPerformanceService._load_bse_csv(csv_text)

    def test_bse500_rejects_non_positive_values(self):
        with self.assertRaises(ValueError):
            BenchmarkPerformanceService._load_bse_csv("Date,Close\n2021-01-01,0\n")

    def test_bse500_rejects_missing_values(self):
        with self.assertRaises(ValueError):
            BenchmarkPerformanceService._load_bse_csv("Date,Close\n2021-01-01,\n")

    @patch("watchlist.services.benchmark.requests.get")
    def test_bse500_fetches_automatically(self, mocked_get):
        mocked_get.return_value.text = (
            "Index Name,Date,Open,High,Low,Close\n"
            "BSE500T,01/01/2021,100,101,99,100\n"
            "BSE500T,04/01/2021,100,102,99,101\n"
        )
        mocked_get.return_value.raise_for_status.return_value = None
        points = BenchmarkPerformanceService._fetch_bse_points(
            date(2021, 1, 1), date(2021, 1, 4)
        )
        mocked_get.assert_called_once()
        self.assertEqual(
            mocked_get.call_args.kwargs["params"]["strIndex"], "BSE500T"
        )
        self.assertEqual(points[-1]["value"], 101.0)

    def test_bse500_insufficient_history_returns_unavailable(self):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="BSE TRI Fund",
            identity_key="MUTUAL_FUND:SCHEME:BSETRI",
            source="TEST",
        )
        MutualFundProduct.objects.create(product=product, scheme_code="BSETRI", benchmark="BSE 500")
        csv_text = "Date,Close\n2026-09-15,100.0\n2026-09-16,101.0\n"
        with patch.object(
            BenchmarkPerformanceService, "_bse_series",
            side_effect=AssertionError("comparison attempted a live BSE download"),
        ) as mocked_source:
            result = BenchmarkPerformanceService.calculate(product)
        self.assertFalse(result["available"])
        mocked_source.assert_not_called()

    def test_nifty50_regression_uses_existing_yahoo_path(self):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Nifty Fund",
            identity_key="MUTUAL_FUND:SCHEME:NIFTY",
            source="TEST",
        )
        MutualFundProduct.objects.create(product=product, scheme_code="NIFTY", benchmark="Nifty 50")
        points = [
            {"date": "2021-01-02", "value": 100.0},
            {"date": "2026-01-01", "value": 150.0},
        ]
        with patch.object(
            BenchmarkPerformanceService, "_benchmark_series", return_value=points
        ), patch.object(
            BenchmarkPerformanceService, "_nifty_tri_series",
            side_effect=AssertionError("comparison attempted a live NSE download"),
        ) as mocked_source:
            result = BenchmarkPerformanceService.calculate(product)
        mocked_source.assert_not_called()
        self.assertTrue(result["available"])
        self.assertEqual(result["benchmark"], "Nifty 50")
        self.assertIsNotNone(result["benchmark_metrics"]["5Y"])

    def test_idcw_fund_returns_are_unavailable_without_distribution_data(self):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="IDCW Benchmark Test",
            isin="INF579M01AZ6",
            identity_key="MUTUAL_FUND:ISIN:INF579M01AZ6",
            source="AMFI",
        )
        MutualFundProduct.objects.create(
            product=product,
            scheme_code="152073",
            option="IDCW",
            benchmark="BSE 500",
        )
        PerformanceSnapshot.objects.create(
            product=product,
            date="2026-09-28",
            nav_or_value=Decimal("13.68"),
            source="AMFI",
        )
        with patch.object(
            BenchmarkPerformanceService,
            "_benchmark_series",
            return_value=[
                {"date": "2025-09-28", "value": 100.0},
                {"date": "2026-09-28", "value": 98.0},
            ],
        ), patch.object(
            BenchmarkPerformanceService,
            "_bse_series",
            side_effect=AssertionError("comparison attempted a live BSE download"),
        ) as mocked_source:
            result = BenchmarkPerformanceService.calculate(product)
        mocked_source.assert_not_called()

        self.assertTrue(result["available"])
        self.assertIsNone(result["fund_metrics"]["1Y"])
        self.assertIsNone(result["fund_return_details"]["1Y"])
        self.assertEqual(result["benchmark_metrics"]["1Y"], -2.0)

    def test_benchmark_long_periods_are_cumulative_not_cagr(self):
        points = [
            {"date": "2021-01-02", "value": 100.0},
            {"date": "2026-01-01", "value": 150.0},
        ]
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Benchmark Return Basis Test",
            identity_key="MUTUAL_FUND:SCHEME:BENCHMARK-BASIS",
            source="TEST",
        )
        MutualFundProduct.objects.create(
            product=product,
            scheme_code="BENCHMARK-BASIS",
            benchmark="Nifty 50",
        )
        with patch.object(
            BenchmarkPerformanceService,
            "_benchmark_series",
            return_value=points,
        ), patch.object(
            BenchmarkPerformanceService,
            "_nifty_tri_series",
            side_effect=AssertionError("comparison attempted a live NSE download"),
        ) as mocked_source:
            result = BenchmarkPerformanceService.calculate(product)
        mocked_source.assert_not_called()

        self.assertEqual(result["benchmark_metrics"]["5Y"], 50.0)
        self.assertEqual(
            result["benchmark_return_details"]["5Y"]["method"],
            "Cumulative return",
        )
        self.assertNotIn("benchmark_cagr_3y", result)
        self.assertNotIn("benchmark_cagr_5y", result)

    def test_return_detail_exposes_exact_observations(self):
        points = [
            {"date": "2025-09-25", "value": 100.0},
            {"date": "2026-09-25", "value": 105.0},
            {"date": "2026-09-28", "value": 106.0},
        ]
        detail = BenchmarkPerformanceService._period_return_detail(points, 365)
        self.assertEqual(detail["start_date"], "2026-09-25")
        self.assertEqual(detail["end_date"], "2026-09-28")
        self.assertEqual(detail["start_value"], 105.0)
        self.assertEqual(detail["end_value"], 106.0)
        self.assertEqual(detail["method"], "Cumulative return")

    def test_benchmark_api_response_for_bse500(self):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="API BSE TRI Fund",
            identity_key="MUTUAL_FUND:SCHEME:API-BSETRI",
            source="TEST",
        )
        MutualFundProduct.objects.create(product=product, scheme_code="API-BSETRI", benchmark="BSE 500")
        api_client = APIClient()
        api_client.force_authenticate(
            user=User.objects.create_user(username="benchmark-api-user")
        )
        with patch.object(
            BenchmarkPerformanceService,
            "_benchmark_series",
            return_value=[
                {"date": "2021-01-01", "value": 100.0},
                {"date": "2026-01-01", "value": 150.0},
            ],
        ), patch(
            "watchlist.views.prepare_mutual_fund_watchlist_history",
            side_effect=AssertionError("comparison endpoint attempted AMFI history download"),
        ) as mocked_history, patch.object(
            BenchmarkPerformanceService,
            "_bse_series",
            side_effect=AssertionError("comparison endpoint attempted live BSE download"),
        ) as mocked_source:
            response = api_client.get(
                f"/api/watch-list/products/{product.id}/benchmark-performance/?period=1Y"
            )
        mocked_history.assert_not_called()
        mocked_source.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["available"])
        self.assertEqual(response.data["benchmark"], "BSE 500")

    def test_chart_reads_shared_benchmark_master_without_network_fetch(self):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Master Benchmark Read Test",
            identity_key="MUTUAL_FUND:SCHEME:MASTER-BENCHMARK-READ",
            source="TEST",
        )
        MutualFundProduct.objects.create(
            product=product,
            scheme_code="MASTER-BENCHMARK-READ",
            benchmark="Nifty 50",
        )
        AMFIMasterScheme.objects.create(
            scheme_code="MASTER-BENCHMARK-READ",
            scheme_name="Master Benchmark Read Test",
        )
        scheme = AMFIMasterScheme.objects.get(scheme_code="MASTER-BENCHMARK-READ")
        AMFIMasterNAV.objects.create(
            scheme=scheme,
            date="2025-01-02",
            nav=Decimal("100.00"),
            source="AMFI",
        )
        AMFIMasterNAV.objects.create(
            scheme=scheme,
            date="2026-09-28",
            nav=Decimal("120.00"),
            source="AMFI",
        )
        BenchmarkMasterPoint.objects.create(
            benchmark="Nifty 50",
            date="2025-01-02",
            value=Decimal("24000.00"),
            source="MASTER",
        )
        BenchmarkMasterPoint.objects.create(
            benchmark="Nifty 50",
            date="2026-09-28",
            value=Decimal("25000.00"),
            source="MASTER",
        )

        with patch.object(
            BenchmarkPerformanceService,
            "_nifty_tri_series",
            side_effect=AssertionError("chart endpoint attempted a live NSE fetch"),
        ) as mocked_nifty, patch.object(
            BenchmarkPerformanceService,
            "_bse_series",
            side_effect=AssertionError("chart endpoint attempted a live BSE fetch"),
        ) as mocked_bse:
            result = BenchmarkPerformanceService.calculate(product, "3Y")

        mocked_nifty.assert_not_called()
        mocked_bse.assert_not_called()

        self.assertTrue(result["available"])
        self.assertGreaterEqual(len(result["chart"]["aligned_points"]), 2)

    def test_chart_uses_actual_values_and_on_or_before_benchmark_alignment(self):
        aligned = BenchmarkPerformanceService._aligned_chart_series(
            [
                {"date": "2026-09-15", "value": 120.50},
                {"date": "2026-09-16", "value": 121.25},
                {"date": "2026-09-17", "value": 122.00},
            ],
            [
                {"date": "2026-09-14", "value": 25000.0},
                {"date": "2026-09-16", "value": 25100.0},
                {"date": "2026-09-18", "value": 25300.0},
            ],
            365,
        )

        self.assertEqual(
            aligned["points"],
            [
                {"date": "2026-09-15", "product_value": 120.50, "benchmark_value": 25000.0},
                {"date": "2026-09-16", "product_value": 121.25, "benchmark_value": 25100.0},
                {"date": "2026-09-17", "product_value": 122.00, "benchmark_value": 25100.0},
            ],
        )

    def test_weekly_chart_observations_keep_last_trading_day_per_iso_week(self):
        points = [
            {"date": "2026-09-14", "product_value": 100.0, "benchmark_value": 20000.0},
            {"date": "2026-09-15", "product_value": 101.0, "benchmark_value": 20100.0},
            {"date": "2026-09-18", "product_value": 103.0, "benchmark_value": 20300.0},
            {"date": "2026-09-21", "product_value": 104.0, "benchmark_value": 20400.0},
            {"date": "2026-09-25", "product_value": 105.0, "benchmark_value": 20500.0},
        ]

        weekly = BenchmarkPerformanceService._weekly_chart_observations(points)

        self.assertEqual(
            [point["date"] for point in weekly],
            ["2026-09-18", "2026-09-25"],
        )
        self.assertEqual(weekly[0]["product_value"], 103.0)
        self.assertEqual(weekly[0]["benchmark_value"], 20300.0)

    def test_weekly_indexed_chart_starts_both_investments_at_100(self):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Weekly Growth Fund",
            identity_key="MUTUAL_FUND:SCHEME:WEEKLY-GROWTH",
            source="AMFI",
        )
        scheme = AMFIMasterScheme.objects.create(
            scheme_code="WEEKLY-GROWTH",
            scheme_name="Weekly Growth Fund",
        )
        MutualFundProduct.objects.create(
            product=product,
            scheme_code="WEEKLY-GROWTH",
            benchmark="Nifty 50",
        )
        dates = [
            date(2026, 9, 14),
            date(2026, 9, 15),
            date(2026, 9, 18),
            date(2026, 9, 21),
            date(2026, 9, 25),
        ]
        navs = [Decimal("100"), Decimal("101"), Decimal("103"), Decimal("104"), Decimal("106")]
        benchmark_values = [20000.0, 20100.0, 20300.0, 20400.0, 20500.0]

        AMFIMasterNAV.objects.bulk_create([
            AMFIMasterNAV(scheme=scheme, date=point_date, nav=nav)
            for point_date, nav in zip(dates, navs)
        ])
        benchmark_points = [
            {"date": point_date.isoformat(), "value": value}
            for point_date, value in zip(dates, benchmark_values)
        ]

        with patch.object(
            BenchmarkPerformanceService,
            "_benchmark_series",
            return_value=benchmark_points,
        ):
            result = BenchmarkPerformanceService.calculate(product, "1M")

        self.assertTrue(result["available"])
        self.assertEqual(result["chart"]["frequency"], "weekly")
        self.assertEqual(result["chart"]["investment_amount"], 100)
        indexed = result["chart"]["indexed_points"]
        self.assertGreaterEqual(len(indexed), 2)
        self.assertEqual(indexed[0]["product_indexed"], 100.0)
        self.assertEqual(indexed[0]["benchmark_indexed"], 100.0)
        self.assertEqual(
            [point["date"] for point in indexed],
            ["2026-09-18", "2026-09-25"],
        )
        self.assertAlmostEqual(indexed[-1]["product_indexed"], (106 / 103) * 100, places=5)
        self.assertAlmostEqual(indexed[-1]["benchmark_indexed"], (20500 / 20300) * 100, places=5)

    def test_bse_history_uses_full_history_amfi_etf_nav_before_yahoo_etf_prices(self):
        end = timezone.now().date()
        start = end - timedelta(
            days=BenchmarkPerformanceService.PERIOD_DAYS["5Y"] + 31
        )
        scheme = AMFIMasterScheme.objects.create(
            scheme_code="143247",
            scheme_name="ICICI Prudential BSE 500 ETF",
        )
        AMFIMasterNAV.objects.bulk_create([
            AMFIMasterNAV(
                scheme=scheme,
                date=start,
                nav=Decimal("25.00"),
                source="AMFI",
            ),
            AMFIMasterNAV(
                scheme=scheme,
                date=end,
                nav=Decimal("40.00"),
                source="AMFI",
            ),
        ])

        with patch.object(
            BenchmarkPerformanceService,
            "BSE500_FILE",
            ".",
        ), patch.object(
            BenchmarkPerformanceService,
            "_fetch_bse_history",
            side_effect=ValueError("BSE endpoint returned HTTP 403"),
        ), patch.object(
            BenchmarkPerformanceService,
            "MINIMUM_HISTORY_ROWS",
            2,
        ), patch.object(
            BenchmarkPerformanceService,
            "MINIMUM_DAILY_COVERAGE_RATIO",
            0,
        ), patch.object(
            AMFIService,
            "import_historical_master_navs",
            return_value={"schemes": 1, "nav_records": 2},
        ) as import_history, patch.object(
            BenchmarkPerformanceService,
            "_series",
        ) as yahoo_proxy:
            points = BenchmarkPerformanceService._bse_series(start)

        import_history.assert_called_once_with(
            start,
            end,
            scheme_codes={"143247"},
        )
        yahoo_proxy.assert_not_called()
        self.assertEqual(len(points), 2)
        self.assertEqual(points[0]["source"], "BSE500_TRI_PROXY_AMFI_NAV")
        self.assertEqual(points[0]["value"], 25.0)
        self.assertEqual(points[-1]["value"], 40.0)

    def test_bse_sparse_official_response_falls_back_to_complete_tri_tracking_history(self):
        start = date(2025, 1, 1)
        end = timezone.now().date()
        proxy_points = []
        current = start
        value = 100.0
        while current <= end:
            if current.weekday() < 5:
                proxy_points.append({
                    "date": current.isoformat(),
                    "value": value,
                })
                value += 0.1
            current += timedelta(days=1)

        sparse_bse_points = [
            {"date": "2025-01-02", "value": 100.0},
            {"date": end.isoformat(), "value": 120.0},
        ]

        with patch.object(
            BenchmarkPerformanceService,
            "BSE500_FILE",
            ".",
        ), patch.object(
            BenchmarkPerformanceService,
            "_fetch_bse_history",
            return_value=sparse_bse_points,
        ), patch.object(
            BenchmarkPerformanceService,
            "_amfi_bse_tri_proxy_series",
            side_effect=ValueError("AMFI NAV proxy unavailable in this fallback test"),
        ), patch.object(
            BenchmarkPerformanceService,
            "BSE_TRI_PROXY_TICKERS",
            ("BSE500IETF.NS",),
        ), patch.object(
            BenchmarkPerformanceService,
            "_series",
            return_value=proxy_points,
        ) as mocked_proxy:
            result = BenchmarkPerformanceService._bse_series(start)

        mocked_proxy.assert_called_once_with("BSE500IETF.NS", start)
        self.assertGreater(len(result), 200)
        self.assertEqual(result[0]["source"], "BSE500_TRI_PROXY")
        self.assertEqual(result[-1]["date"], end.isoformat())

    def test_bse_proxy_observations_are_persisted_with_source_provenance(self):
        points = [
            {"date": "2026-09-25", "value": 100.0, "source": "BSE500_TRI_PROXY"},
            {"date": "2026-09-28", "value": 101.0, "source": "BSE500_TRI_PROXY"},
        ]

        saved = BenchmarkPerformanceService.save_benchmark_master("BSE 500", points)

        self.assertEqual(saved, 2)
        self.assertEqual(
            set(BenchmarkMasterPoint.objects.filter(
                benchmark="BSE 500",
                date__in=["2026-09-25", "2026-09-28"],
            ).values_list("source", flat=True)),
            {"BSE500_TRI_PROXY"},
        )

    def test_chart_never_uses_future_benchmark_value(self):
        aligned = BenchmarkPerformanceService._aligned_chart_series(
            [
                {"date": "2026-09-15", "value": 120.0},
                {"date": "2026-09-16", "value": 121.0},
            ],
            [
                {"date": "2026-09-16", "value": 25100.0},
                {"date": "2026-09-17", "value": 25200.0},
            ],
            31,
        )
        self.assertIsNone(aligned)

    def test_chart_supports_all_periods_for_pms_value_history(self):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.PMS,
            name="PMS Historical Value",
            identity_key="PMS:TEST:PMS-HISTORY",
            source="APMI",
        )
        PMSProduct.objects.create(product=product, benchmark="Nifty 50")
        start = date(2021, 1, 1)
        PerformanceSnapshot.objects.bulk_create(
            [
                PerformanceSnapshot(
                    product=product,
                    date=start + timedelta(days=day),
                    nav_or_value=Decimal("100.00") + Decimal(day) / Decimal("10"),
                    source="APMI",
                )
                for day in range(0, 365 * 5 + 20, 30)
            ]
        )
        benchmark_points = [
            {"date": (start + timedelta(days=day)).isoformat(), "value": 15000.0 + day}
            for day in range(0, 365 * 5 + 21, 7)
        ]

        with patch.object(BenchmarkPerformanceService, "_benchmark_series", return_value=benchmark_points):
            for period in BenchmarkPerformanceService.PERIOD_DAYS:
                result = BenchmarkPerformanceService.calculate(product, period)
                self.assertTrue(result["available"])
                self.assertGreaterEqual(len(result["chart"]["aligned_points"]), 2)
                self.assertEqual(
                    result["chart"]["fund"][0]["value"],
                    result["chart"]["aligned_points"][0]["product_value"],
                )
                self.assertEqual(
                    result["chart"]["benchmark"][0]["value"],
                    result["chart"]["aligned_points"][0]["benchmark_value"],
                )

    def test_chart_uses_shared_amfi_master_nav_for_mutual_fund(self):
        product = InvestmentProduct.objects.create(
            product_type=ProductType.MUTUAL_FUND,
            name="Master NAV Chart Fund",
            identity_key="MUTUAL_FUND:SCHEME:MASTER-CHART",
            source="AMFI",
        )
        scheme = AMFIMasterScheme.objects.create(
            scheme_code="MASTER-CHART",
            scheme_name="Master NAV Chart Fund",
        )
        MutualFundProduct.objects.create(
            product=product,
            scheme_code="MASTER-CHART",
            benchmark="Nifty 50",
        )
        AMFIMasterNAV.objects.create(
            scheme=scheme,
            date="2026-09-15",
            nav=Decimal("100.25"),
            source="AMFI",
        )
        AMFIMasterNAV.objects.create(
            scheme=scheme,
            date="2026-09-16",
            nav=Decimal("101.25"),
            source="AMFI",
        )

        series = BenchmarkPerformanceService._fund_series(
            product, date(2026, 9, 1), date(2026, 9, 30)
        )
        self.assertEqual(
            series,
            [
                {"date": "2026-09-15", "value": 100.25},
                {"date": "2026-09-16", "value": 101.25},
            ],
        )



class APMIPMSDiscoveryTests(TestCase):
    SAMPLE_HTML = '<table><tr><th>PMS Provider Name</th><th>IA Name</th><th>AUM (in INR Cr.)</th><th>1 Month</th><th>3 Months</th><th>6 Months</th><th>1 Year</th><th>2 Years</th><th>3 Years</th><th>4 Years</th><th>5 Years</th><th>Since Inception</th></tr><tr><td>ICICI Prudential Asset Management Company Ltd</td><td><a href="IaInsight.htm?IAID=2595">ICICI Prudential PMS Small and Midcap FPI Strategy</a></td><td>₹75.38</td><td>NA</td><td>NA</td><td>NA</td><td>NA</td><td>NA</td><td>NA</td><td>NA</td><td>NA</td><td>0.06</td></tr></table>'

    MANAGER_HTML = """
    <html><body>
      <div>Benchmark</div><div>BSE 500 TRI</div>
      <h4>Fund Manager Details</h4>
      <table>
        <tr><td><h4>Jane Doe</h4>Work Exp. 12 years</td></tr>
        <tr><td><h4>John Smith</h4>Work Exp. 8 years</td></tr>
      </table>
      <h4>Period-Wise Performance</h4>
    </body></html>
    """

    def test_apmi_parser_extracts_individual_fund_managers(self):
        self.assertEqual(
            APMIPMSDiscoveryService._extract_fund_manager_names(self.MANAGER_HTML),
            ["Jane Doe", "John Smith"],
        )
        self.assertEqual(
            APMIPMSDiscoveryService._extract_fund_manager_names(self.SAMPLE_HTML),
            [],
        )

    def test_mutual_fund_manager_parser_reads_individual_names(self):
        sample = {
            "managers": [
                {"name": "Jane Doe", "type": "Primary"},
                {"manager_name": "John Smith", "type": "Co-manager"},
            ],
            "document_url": "https://example.com/scheme-summary.pdf",
        }
        self.assertEqual(
            AMFIFundManagerService._manager_names(sample),
            ["Jane Doe", "John Smith"],
        )
        self.assertEqual(
            AMFIFundManagerService._manager_website(sample),
            "https://example.com/scheme-summary.pdf",
        )

    def test_mutual_fund_manager_parser_handles_flattened_ssd_and_wrapped_batch_records(self):
        flattened = {
            "ssd_fund_managers": (
                "Jane Doe (since 2019-01-01); John Smith (since 2022-06-15)"
            )
        }
        self.assertEqual(
            AMFIFundManagerService._manager_names(flattened),
            ["Jane Doe", "John Smith"],
        )

        payload = {
            "count": 1,
            "data": [
                {
                    "data": {
                        "scheme_code": 118989,
                        "ssd": {
                            "fund_managers": [
                                {"name": "Jane Doe", "role": "Fund Manager"}
                            ]
                        },
                    }
                }
            ],
        }
        records = AMFIFundManagerService._response_records(payload)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["scheme_code"], 118989)
        self.assertEqual(
            AMFIFundManagerService._manager_names(records[0]["ssd"]),
            ["Jane Doe"],
        )

    def test_apmi_parser_supports_bold_manager_cards(self):
        html = """
        <html><body>
          <strong>Fund Manager Details</strong>
          <div><b>Jane Doe</b><span>Work Exp. 12 years</span></div>
          <div><b>John Smith</b><span>Work Exp. 8 years</span></div>
          <strong>Period-Wise Performance</strong>
        </body></html>
        """
        self.assertEqual(
            APMIPMSDiscoveryService._extract_fund_manager_names(html),
            ["Jane Doe", "John Smith"],
        )

    def test_apmi_parser_reads_primary_benchmark_column_from_report(self):
        html = """
        <table>
          <tr><th>PMS Provider Name</th><th>IA Name</th><th>AUM</th><th>Benchmark</th><th>1 Month</th></tr>
          <tr><td>Example AMC</td><td><a href="IaInsight.htm?IAID=123">Example Strategy</a></td><td>100</td><td>Nifty 500 TRI</td><td>1.2</td></tr>
        </table>
        """
        records = APMIPMSDiscoveryService._records(html)
        self.assertEqual(records[0]["benchmark"], "Nifty 500 TRI")

    def test_apmi_insight_parser_reads_benchmark_from_live_label_value_layout(self):
        html = """
        <html><body>
          <h3>Investment Approach Details</h3>
          <div><span>PMS Provider Name</span><strong>Example Capital</strong></div>
          <div><span>Benchmark</span><strong>MSEI SX 40 TRI</strong></div>
          <div><span>Strategy Name</span><strong>Equity</strong></div>
          <div><span>Product Name</span><strong>Equity</strong></div>
          <h3>Fund Manager Details</h3>
          <strong>Jane Doe</strong>
        </body></html>
        """
        self.assertEqual(
            APMIPMSDiscoveryService._extract_benchmark(html),
            "MSEI SX 40 TRI",
        )

    def test_apmi_insight_parser_reads_inline_benchmark_label_and_value(self):
        html = """
        <html><body>
          <h3>Investment Approach Details</h3>
          <p>Benchmark MSEI SX 40 TRI Strategy Name Equity</p>
          <h3>Fund Manager Details</h3>
        </body></html>
        """
        self.assertEqual(
            APMIPMSDiscoveryService._extract_benchmark(html),
            "MSEI SX 40 TRI",
        )

    def test_apmi_parser_reads_html_rows(self):
        records = APMIPMSDiscoveryService._records(self.SAMPLE_HTML)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["iaid"], "2595")
        self.assertEqual(records[0]["aum"], Decimal("75.38"))
        self.assertEqual(records[0]["performance"]["si"], Decimal("0.06"))

    @patch("watchlist.services.pms.requests.get")
    def test_apmi_refresh_upserts_product_and_snapshot(self, mocked_get):
        mocked_get.return_value.text = self.SAMPLE_HTML
        mocked_get.return_value.raise_for_status.return_value = None
        result = APMIPMSDiscoveryService.refresh()
        self.assertEqual(result["discovered"], 1)
        product = InvestmentProduct.objects.get(product_type=ProductType.PMS)
        self.assertEqual(product.external_identifier, "2595")
        self.assertEqual(product.pms.aum, Decimal("75.38"))
        self.assertEqual(PerformanceSnapshot.objects.get(product=product, source="APMI").return_since_inception, Decimal("0.06"))

    @patch("watchlist.services.pms.requests.get")
    @patch.object(APMIPMSDiscoveryService, "_fetch_fund_manager_details")
    def test_apmi_refresh_persists_individual_manager_from_background_enrichment(
        self, mocked_details, mocked_get
    ):
        mocked_get.return_value.text = self.SAMPLE_HTML
        mocked_get.return_value.raise_for_status.return_value = None
        mocked_details.return_value = {
            "fund_manager": "Jane Doe; John Smith",
            "website": APMIPMSDiscoveryService.manager_details_url("2595"),
            "benchmark": None,
        }

        APMIPMSDiscoveryService.refresh()
        result = APMIPMSDiscoveryService.refresh_missing_benchmarks(
            batch_size=1,
            max_workers=1,
        )

        product = InvestmentProduct.objects.get(product_type=ProductType.PMS)
        self.assertEqual(result["managers_updated"], 1)
        self.assertEqual(product.pms.fund_manager, "Jane Doe; John Smith")
        self.assertEqual(
            product.pms.fund_manager_website,
            APMIPMSDiscoveryService.manager_details_url("2595"),
        )
        mocked_details.assert_called_once_with("2595")

    @patch("watchlist.services.pms.requests.get")
    @patch.object(APMIPMSDiscoveryService, "_fetch_fund_manager_details")
    def test_apmi_empty_manager_result_is_cached_for_retry_window(
        self, mocked_details, mocked_get
    ):
        mocked_get.return_value.text = self.SAMPLE_HTML
        mocked_get.return_value.raise_for_status.return_value = None
        mocked_details.return_value = {
            "fund_manager": None,
            "website": APMIPMSDiscoveryService.manager_details_url("2595"),
            "benchmark": None,
        }

        APMIPMSDiscoveryService.refresh()
        first_result = APMIPMSDiscoveryService.refresh_missing_benchmarks(
            batch_size=1,
            max_workers=1,
        )
        APMIPMSDiscoveryService.refresh()
        second_result = APMIPMSDiscoveryService.refresh_missing_benchmarks(
            batch_size=1,
            max_workers=1,
        )

        product = InvestmentProduct.objects.get(product_type=ProductType.PMS)
        self.assertEqual(first_result["checked"], 1)
        self.assertEqual(first_result["managers_updated"], 0)
        self.assertEqual(second_result["requested"], 0)
        self.assertEqual(mocked_get.call_count, 2)
        mocked_details.assert_called_once_with("2595")
        self.assertIsNotNone(product.pms.fund_manager_checked_at)

    @patch("watchlist.services.pms.requests.get")
    def test_apmi_refresh_preserves_existing_benchmark_without_detail_lookup(self, mocked_get):
        mocked_get.return_value.text = self.SAMPLE_HTML
        mocked_get.return_value.raise_for_status.return_value = None
        product = InvestmentProduct.objects.create(
            product_type=ProductType.PMS,
            name="Existing Benchmark Strategy",
            identity_key="PMS:APMI:ICICI:2595",
            source="APMI",
        )
        pms_product = PMSProduct.objects.create(
            product=product,
            benchmark="Existing Benchmark TRI",
            fund_manager="Existing Manager",
        )

        APMIPMSDiscoveryService.refresh()

        pms_product.refresh_from_db()
        self.assertEqual(pms_product.benchmark, "Existing Benchmark TRI")
        self.assertEqual(pms_product.fund_manager, "Existing Manager")
        self.assertEqual(mocked_get.call_count, 1)

    @patch("watchlist.services.pms.requests.get")
    def test_apmi_refresh_is_idempotent(self, mocked_get):
        mocked_get.return_value.text = self.SAMPLE_HTML
        mocked_get.return_value.raise_for_status.return_value = None
        APMIPMSDiscoveryService.refresh()
        APMIPMSDiscoveryService.refresh()
        self.assertEqual(InvestmentProduct.objects.filter(product_type=ProductType.PMS).count(), 1)
        self.assertEqual(PerformanceSnapshot.objects.filter(source="APMI").count(), 1)
