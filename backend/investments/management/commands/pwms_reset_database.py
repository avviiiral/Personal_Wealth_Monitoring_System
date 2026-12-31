
from django.core.management.base import BaseCommand, CommandError
from django.core.management.color import no_style
from django.core.management.sql import emit_post_migrate_signal
from django.db import connections, transaction


MIGRATION_TABLE = "django_migrations"
CONFIRMATION_TEXT = "RESET PWMS DATA"


class Command(BaseCommand):
    help = (
        "Completely reset PWMS application data, including unmanaged "
        "tables, while preserving the database schema and migration history."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--database",
            default="default",
            choices=tuple(connections),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Display the tables and SQL without executing anything.",
        )
        parser.add_argument(
            "--check-only",
            action="store_true",
            help="Execute the flush inside a transaction and roll it back.",
        )
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="Explicitly authorize the destructive reset.",
        )
        parser.add_argument(
            "--noinput",
            action="store_true",
            help="Disable interactive confirmation. Requires --confirm.",
        )

    def handle(self, *args, **options):
        database = options["database"]
        connection = connections[database]

        if connection.vendor != "postgresql":
            raise CommandError(
                "PWMS reset currently supports PostgreSQL only."
            )

        if options["dry_run"] and options["check_only"]:
            raise CommandError(
                "--dry-run and --check-only cannot be combined."
            )

        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_schema()")
            database_name, schema_name = cursor.fetchone()

            tables = connection.introspection.table_names(cursor)

        if MIGRATION_TABLE not in tables:
            raise CommandError(
                f"{MIGRATION_TABLE} was not found in the active schema. "
                "Refusing to reset an unexpected database."
            )

        # Include managed AND unmanaged physical tables.
        # Preserve Django's migration history.
        reset_tables = sorted(
            table
            for table in tables
            if table != MIGRATION_TABLE
        )

        if not reset_tables:
            raise CommandError("No application tables were found.")

        self.stdout.write(
            self.style.WARNING("\n========== PWMS RESET PLAN ==========")
        )
        self.stdout.write(f"Database: {database_name}")
        self.stdout.write(f"Schema: {schema_name}")
        self.stdout.write(f"Database alias: {database}")
        self.stdout.write(f"Tables to reset: {len(reset_tables)}")
        self.stdout.write(
            f"Preserved table: {MIGRATION_TABLE}"
        )

        self.stdout.write("\nTables included:")

        for table in reset_tables:
            self.stdout.write(f"  - {table}")

        # Use Django's database backend SQL generation.
        # allow_cascade is an internal flush option, not a
        # command-line option exposed by Django's flush parser.
        sql_list = connection.ops.sql_flush(
            no_style(),
            reset_tables,
            reset_sequences=True,
            allow_cascade=True,
        )

        self.stdout.write("\nGenerated SQL:")

        for sql in sql_list:
            self.stdout.write(sql)

        if options["dry_run"]:
            self.stdout.write(
                self.style.SUCCESS(
                    "\nDRY RUN COMPLETE. No database changes made."
                )
            )
            return

        if options["check_only"]:
            try:
                with transaction.atomic(using=database):
                    connection.ops.execute_sql_flush(sql_list)
                    transaction.set_rollback(True, using=database)

                self.stdout.write(
                    self.style.SUCCESS(
                        "\nSUCCESS: Flush SQL executed and rolled back. "
                        "No data was deleted."
                    )
                )
            except Exception as exc:
                raise CommandError(
                    f"Rollback test failed: {type(exc).__name__}: {exc}"
                ) from exc

            return

        if options["noinput"] and not options["confirm"]:
            raise CommandError(
                "--noinput requires the explicit --confirm flag."
            )

        if not options["confirm"]:
            self.stdout.write(
                self.style.ERROR(
                    "\nWARNING: THIS OPERATION DELETES ALL APPLICATION DATA."
                )
            )

            try:
                response = input(
                    f"\nType '{CONFIRMATION_TEXT}' to continue: "
                )
            except EOFError as exc:
                raise CommandError(
                    "Confirmation was not received. Reset cancelled."
                ) from exc

            if response.strip() != CONFIRMATION_TEXT:
                raise CommandError("Confirmation mismatch. Reset cancelled.")

        try:
            with transaction.atomic(using=database):
                connection.ops.execute_sql_flush(sql_list)

            # Restore Django's standard post-flush behaviour:
            # recreate content types and permissions where applicable.
            emit_post_migrate_signal(
                options["verbosity"],
                False,
                database,
            )

        except Exception as exc:
            raise CommandError(
                f"PWMS reset failed: {type(exc).__name__}: {exc}"
            ) from exc

        self.stdout.write(
            self.style.SUCCESS(
                "\nPWMS RESET COMPLETED SUCCESSFULLY."
            )
        )
        self.stdout.write(
            "Database schema preserved."
        )
        self.stdout.write(
            "Django migration history preserved."
        )
        self.stdout.write(
            "Application table data truncated."
        )
