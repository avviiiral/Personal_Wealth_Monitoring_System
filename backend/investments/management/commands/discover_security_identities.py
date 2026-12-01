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
        parser.add_argument("--report-json", help="Write discovery results as JSON (dry-run only).")
        parser.add_argument("--force-refresh", action="store_true")

    def handle(self, *args, **options):
        import json
        from pathlib import Path
        if options["since"] > options["until"]:
            raise CommandError("--since must be on or before --until")
        if options.get("report_json") and not options["dry_run"]:
            raise CommandError("--report-json is available only with --dry-run.")
        if options["exchange"] == "BSE":
            self.stderr.write(self.style.WARNING(
                "No verified BSE historical identity feed is integrated; no BSE aliases will be inferred."
            ))
        stats = HistoricalIdentityDiscoveryService.run(
            since=options["since"], until=options["until"], exchange=options["exchange"],
            asset_id=options["asset_id"], dry_run=options["dry_run"],
            force_refresh=options["force_refresh"])
        self.stdout.write(f"Security identity discovery: {stats}")
        if options.get("report_json"):
            Path(options["report_json"]).write_text(json.dumps({
                "dry_run": True, "since": options["since"].isoformat(),
                "until": options["until"].isoformat(), "exchange": options["exchange"],
                "asset_id": options["asset_id"], "summary": stats,
            }, indent=2), encoding="utf-8")
        if stats["failures"]:
            self.stderr.write(self.style.WARNING("One or more providers failed; inspect structured logs/checkpoints."))
