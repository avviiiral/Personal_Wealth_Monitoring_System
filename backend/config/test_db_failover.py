import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from config import db_failover


def make_db(path, value):
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE IF NOT EXISTS django_migrations (id INTEGER PRIMARY KEY)")
        con.execute("INSERT INTO django_migrations DEFAULT VALUES")
        con.execute("CREATE TABLE IF NOT EXISTS item (value TEXT)")
        con.execute("INSERT INTO item VALUES (?)", [value])


def values(path):
    with closing(sqlite3.connect(path)) as con:
        return [row[0] for row in con.execute("SELECT value FROM item ORDER BY rowid")]


class SqliteFailoverTests(SimpleTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.primary = self.root / "db.sqlite3"
        self.backup = self.root / "db.backup.sqlite3"
        make_db(self.primary, "a")
        self.db = {"ENGINE": "django.db.backends.sqlite3", "NAME": self.primary}
        with mock.patch.dict(os.environ, {"DB_FAILOVER_AFTER_SECONDS": "10"}, clear=True):
            self.config = db_failover.configure(self.db, self.root)
        self.monitor = db_failover.Monitor(self.config, self.db)

    def kill_primary(self):
        for suffix in ("", "-wal", "-shm"):
            Path(f"{self.primary}{suffix}").unlink(missing_ok=True)

    def test_backup_follows_primary(self):
        self.monitor.step(now=0)
        self.assertEqual(values(self.backup), ["a"])
        make_db(self.primary, "b")
        self.monitor.step(now=1)
        self.assertEqual(values(self.backup), ["a", "b"])

    def test_switches_only_after_the_grace_period_and_stays_switched(self):
        self.monitor.step(now=0)
        self.kill_primary()
        self.assertFalse(self.monitor.step(now=1))
        self.assertFalse(self.monitor.step(now=10))
        self.assertTrue(self.monitor.step(now=11))
        self.assertEqual(self.db["NAME"], str(self.backup))

        # A primary that comes back is ignored by new processes.
        make_db(self.primary, "stale")
        restarted = {"ENGINE": self.db["ENGINE"], "NAME": self.primary}
        with mock.patch.dict(os.environ, {}, clear=True):
            db_failover.configure(restarted, self.root)
        self.assertEqual(restarted["NAME"], str(self.backup))

    def test_damaged_primary_never_overwrites_the_backup(self):
        self.monitor.step(now=0)
        self.kill_primary()
        self.primary.write_bytes(b"not a database" * 100)
        self.monitor.step(now=1)
        self.assertEqual(values(self.backup), ["a"])
        self.assertTrue(self.monitor.step(now=20))

    def test_empty_primary_never_overwrites_the_backup(self):
        self.monitor.step(now=0)
        self.kill_primary()
        sqlite3.connect(self.primary).close()
        self.monitor.step(now=1)
        self.assertEqual(values(self.backup), ["a"])

    def test_no_switch_without_a_usable_backup(self):
        self.kill_primary()
        self.monitor.step(now=0)
        with self.assertRaises(RuntimeError):
            self.monitor.step(now=20)
        self.assertFalse(self.config["marker"].exists())
        self.assertEqual(self.db["NAME"], self.primary)

    def test_busy_primary_counts_as_alive(self):
        with mock.patch.object(db_failover, "_has_schema", side_effect=sqlite3.OperationalError("database is locked")):
            self.assertTrue(db_failover.sqlite_ok(self.primary))

    def test_restore_brings_standby_data_back_and_keeps_the_old_file(self):
        self.monitor.step(now=0)
        self.primary.write_bytes(b"broken" * 100)
        self.monitor.step(now=1)
        self.monitor.step(now=20)
        make_db(self.backup, "written-during-outage")

        db_failover.restore_sqlite(self.config, self.db)

        self.assertEqual(values(self.primary), ["a", "written-during-outage"])
        self.assertFalse(self.config["marker"].exists())
        self.assertEqual(len(list(self.root.glob("db.failed-*.sqlite3"))), 1)


class PostgresConfigTests(SimpleTestCase):
    def database(self):
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "pwms",
            "HOST": "localhost",
            "PORT": "5432",
            "CONN_MAX_AGE": 60,
        }

    def test_off_without_a_standby(self):
        db = self.database()
        with mock.patch.dict(os.environ, {}, clear=True):
            config = db_failover.configure(db, Path(tempfile.gettempdir()) / "pwms-none")
        self.assertIsNone(config["backup"])
        self.assertEqual(db["CONN_MAX_AGE"], 60)

    def test_standby_on_another_port(self):
        db = self.database()
        with mock.patch.dict(os.environ, {"POSTGRES_BACKUP_PORT": "5433"}, clear=True):
            config = db_failover.configure(db, Path(tempfile.gettempdir()) / "pwms-none")
        self.assertEqual(config["backup"], {"HOST": "localhost", "PORT": "5433"})
        self.assertEqual(db["CONN_MAX_AGE"], 0)

    def test_standby_equal_to_primary_is_rejected(self):
        with mock.patch.dict(os.environ, {"POSTGRES_BACKUP_PORT": "5432"}, clear=True):
            with self.assertRaises(RuntimeError):
                db_failover.configure(self.database(), Path(tempfile.gettempdir()))
