import os
import shutil
import sqlite3
import subprocess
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



class PostgresStandbyAutostartTests(SimpleTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

        self.data_dir = self.root / "standby"
        self.data_dir.mkdir()
        (self.data_dir / "standby.signal").touch()

        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        executable_name = "pg_ctl.exe" if os.name == "nt" else "pg_ctl"
        (self.bin_dir / executable_name).touch()

        self.db = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "pwms",
            "USER": "pwms_user",
            "PASSWORD": "test-password",
            "HOST": "localhost",
            "PORT": "5432",
            "CONN_MAX_AGE": 60,
        }
        env = {
            "DB_BACKUP_ENABLED": "true",
            "POSTGRES_BACKUP_HOST": "127.0.0.1",
            "POSTGRES_BACKUP_PORT": "5433",
            "DB_BACKUP_AUTOSTART_STANDBY": "true",
            "POSTGRES_STANDBY_DATA_DIR": str(self.data_dir),
            "POSTGRES_BIN_DIR": str(self.bin_dir),
            "POSTGRES_STANDBY_LISTEN_ADDRESSES": "127.0.0.1",
            "DB_STANDBY_START_TIMEOUT_SECONDS": "5",
            "DB_STANDBY_RESTART_INTERVAL_SECONDS": "10",
            "DB_FAILOVER_MARKER": str(self.root / ".db_failover"),
        }
        with mock.patch.dict(os.environ, env, clear=True):
            self.config = db_failover.configure(self.db, self.root)

    def test_does_not_start_when_standby_autostart_is_disabled(self):
        config = dict(self.config, autostart_standby=False)
        with mock.patch.object(db_failover.subprocess, "run") as run:
            self.assertFalse(db_failover.ensure_postgres_standby(config, self.db))
        run.assert_not_called()

    def test_does_not_start_when_persistent_failover_marker_exists(self):
        self.config["marker"].write_text('{"HOST":"127.0.0.1","PORT":"5433"}')
        with mock.patch.object(db_failover.subprocess, "run") as run:
            self.assertFalse(db_failover.ensure_postgres_standby(self.config, self.db))
        run.assert_not_called()

    def test_recognizes_an_already_running_standby_without_starting_another(self):
        with mock.patch.object(
            db_failover, "_postgres_standby_is_recovering", return_value=True
        ), mock.patch.object(db_failover.subprocess, "run") as run:
            self.assertTrue(db_failover.ensure_postgres_standby(self.config, self.db))
        run.assert_not_called()

    def test_starts_stopped_standby_and_waits_until_it_is_recovering(self):
        status_result = subprocess.CompletedProcess(
            args=["pg_ctl", "status"],
            returncode=3,
            stdout="pg_ctl: no server running\n",
            stderr="",
        )
        start_result = subprocess.CompletedProcess(
            args=["pg_ctl", "start"],
            returncode=0,
            stdout="server started\n",
            stderr="",
        )
        with (
            mock.patch.object(
                db_failover,
                "_postgres_standby_is_recovering",
                side_effect=[None, True],
            ),
            mock.patch.object(
                db_failover.subprocess,
                "run",
                side_effect=[status_result, start_result],
            ) as run,
            mock.patch.object(db_failover.time, "sleep"),
        ):
            self.assertTrue(db_failover.ensure_postgres_standby(self.config, self.db))

        self.assertEqual(run.call_count, 2)
        start_call = run.call_args_list[1]
        start_command = start_call.args[0]
        self.assertIn("-p 5433", start_command[start_command.index("-o") + 1])
        self.assertEqual(start_command[-1], "start")
        self.assertNotEqual(
            Path(start_command[start_command.index("-l") + 1]).parent,
            self.data_dir,
        )
        # The postmaster spawned by pg_ctl can inherit child handles on Windows.
        # Use DEVNULL rather than PIPE so subprocess.run() cannot wait forever
        # for EOF from the long-lived postgres.exe process.
        self.assertIs(start_call.kwargs["stdin"], db_failover.subprocess.DEVNULL)
        self.assertIs(start_call.kwargs["stdout"], db_failover.subprocess.DEVNULL)
        self.assertIs(start_call.kwargs["stderr"], db_failover.subprocess.DEVNULL)
        self.assertNotIn("capture_output", start_call.kwargs)

    def test_accepts_standby_that_becomes_ready_during_pg_ctl_timeout(self):
        status_result = subprocess.CompletedProcess(
            args=["pg_ctl", "status"],
            returncode=3,
            stdout="",
            stderr="",
        )
        timeout_error = subprocess.TimeoutExpired(
            cmd=["pg_ctl", "start"],
            timeout=20,
        )
        with (
            mock.patch.object(
                db_failover,
                "_postgres_standby_is_recovering",
                side_effect=[None, True],
            ),
            mock.patch.object(
                db_failover.subprocess,
                "run",
                side_effect=[status_result, timeout_error],
            ),
        ):
            self.assertTrue(db_failover.ensure_postgres_standby(self.config, self.db))

    def test_refuses_to_start_an_endpoint_that_is_not_a_standby(self):
        with mock.patch.object(
            db_failover, "_postgres_standby_is_recovering", return_value=False
        ), mock.patch.object(db_failover.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "not in recovery"):
                db_failover.ensure_postgres_standby(self.config, self.db)
        run.assert_not_called()

    def test_requires_standby_signal_before_running_pg_ctl(self):
        (self.data_dir / "standby.signal").unlink()
        with mock.patch.object(db_failover.subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "standby.signal"):
                db_failover.ensure_postgres_standby(self.config, self.db)
        run.assert_not_called()
