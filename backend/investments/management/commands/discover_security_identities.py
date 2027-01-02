from datetime import date
from django.core.management.base import BaseCommand, CommandError
from investments.services.historical_identity_discovery import HistoricalIdentityDiscoveryService


class Command(BaseCommand):
    help = "Discover security identifiers from official exchange/depository evidence."

    def add_arguments(self, parser):
        parser.add_argument("--since", type=date.fromisoformat, default=date(2000, 1, 1))
        parser.add_argument("--until", type=date.fromisoformat, default=date.today())
        parser.add_argument("--exchange", choices=["NSE", "BSE", "NSDL", "CDSL"], default="")
        parser.add_argument("--asset-id", type=int)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--force-refresh", action="store_true")
        parser.add_argument("--provider", choices=["all", "nse-current", "nse-historical"], default="all",
                            help="Restrict discovery to a specific public NSE master provider.")

    def handle(self, *args, **options):
        if options["since"] > options["until"]:
            raise CommandError("--since must be on or before --until")
        if options["provider"] != "all" and options["exchange"] not in ("", "NSE"):
            raise CommandError("--provider nse-current/nse-historical can only be used with --exchange NSE or no exchange filter")
        if options["exchange"] == "BSE":
            self.stderr.write(self.style.WARNING(
                "No verified BSE historical identity feed is integrated; no BSE aliases will be inferred."
            ))
        if options["provider"] == "all":
            stats = HistoricalIdentityDiscoveryService.run(
                since=options["since"], until=options["until"], exchange=options["exchange"],
                asset_id=options["asset_id"], dry_run=options["dry_run"],
                force_refresh=options["force_refresh"])
        else:
            from investments.models import Asset, Transaction
            from investments.services.historical_identity_discovery import (
                NSEHistoricalSecurityMasterProvider, NSESecurityMasterProvider,
            )
            provider = (
                NSEHistoricalSecurityMasterProvider()
                if options["provider"] == "nse-historical"
                else NSESecurityMasterProvider()
            )
            assets = Asset.objects.filter(is_active=True).order_by("id")
            if options["asset_id"]:
                assets = assets.filter(pk=options["asset_id"])
            else:
                assets = assets.filter(
                    pk__in=Transaction.objects.values_list("asset_id", flat=True).distinct()
                )
            stats = {"assets": 0, "providers": 0, "created": 0, "would_create": 0,
                     "duplicates": 0, "conflicts": 0, "rejected": 0, "failures": 0, "skipped": 0}
            for asset in assets.iterator():
                stats["assets"] += 1
                result = HistoricalIdentityDiscoveryService.discover_with_providers(
                    asset, providers=(provider,), since=options["since"], until=options["until"],
                    dry_run=options["dry_run"], force_refresh=options["force_refresh"])
                for key, value in result.items():
                    stats[key] += value
        self.stdout.write(f"Security identity discovery: {stats}")
        if stats["failures"]:
            self.stderr.write(self.style.WARNING("One or more providers failed; inspect structured logs/checkpoints."))
