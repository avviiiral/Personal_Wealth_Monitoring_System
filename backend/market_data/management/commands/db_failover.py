from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from config import db_failover


class Command(BaseCommand):
    help = "Show database standby status, or return to the primary after a failover."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Leave failover mode. Stop the web server first.",
        )
        parser.add_argument("--noinput", action="store_true", help="Skip the confirmation.")

    def handle(self, *args, reset, noinput, **options):
        config = settings.DB_FAILOVER
        db = settings.DATABASES["default"]
        sqlite = db["ENGINE"].endswith("sqlite3")
        switched = config["marker"].exists()

        if reset:
            if not switched:
                raise CommandError("Not in failover mode; nothing to reset.")
            warning = (
                "The standby data will replace the primary file (the old file is kept)."
                if sqlite
                else "PWMS will reconnect to POSTGRES_HOST/POSTGRES_PORT. That server MUST already "
                "hold the latest data, otherwise newer writes are left behind."
            )
            self.stdout.write(f"{warning}\nThe web server must be stopped.")
            if not noinput and input("Type yes to continue: ").strip() != "yes":
                raise CommandError("Cancelled.")
            if sqlite:
                db_failover.restore_sqlite(config, db)
            else:
                config["marker"].unlink()
            self.stdout.write(self.style.SUCCESS("Back on the primary. Restart the server."))
            return

        keys = ("NAME",) if sqlite else ("HOST", "PORT")
        show = lambda target: ":".join(str(target[key]) for key in keys)  # noqa: E731
        self.stdout.write(f"Active database : {show(db)}" + ("  (FAILED OVER)" if switched else ""))
        self.stdout.write(f"Primary         : {show(config['primary'])}")
        backup = config["backup"]
        if backup is None:
            self.stdout.write("Standby         : not configured")
            return
        self.stdout.write(f"Standby         : {show(backup)}")

        if sqlite:
            usable = db_failover.sqlite_ok(backup["NAME"])
            self.stdout.write(f"Standby usable  : {'yes' if usable else 'NO (not created yet?)'}")
            return
        try:
            with db_failover.pg_connect(db, backup) as con:
                replica, can_promote, lag = con.execute(
                    "SELECT pg_is_in_recovery(), "
                    "has_function_privilege('pg_promote(boolean, integer)', 'execute'), "
                    "now() - pg_last_xact_replay_timestamp()"
                ).fetchone()
                streaming = con.execute(
                    "SELECT count(*) > 0 FROM pg_stat_wal_receiver"
                ).fetchone()[0]
        except Exception as exc:
            raise CommandError(f"Standby unreachable: {exc}") from exc
        self.stdout.write(f"Is a replica    : {replica}")
        self.stdout.write(f"Streaming now   : {streaming}")
        self.stdout.write(f"May be promoted : {can_promote}")
        self.stdout.write(f"Last replayed   : {lag} ago (grows while the primary is idle)")
