"""Keep a standby database current and switch to it when the primary dies.

SQLite: this process copies the primary into a backup file after every change.
PostgreSQL: the server's own streaming replication keeps the standby current;
this module only promotes it and repoints Django.

After a switch a marker file keeps every later process on the standby, so a
primary that comes back (now stale) is ignored until `manage.py db_failover --reset`.
"""

import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

_SIDECARS = ("-wal", "-shm", "-journal")


def configure(db, base_dir):
    """Called by settings.py. Returns the failover config; repoints `db` if already switched."""
    sqlite = db["ENGINE"].endswith("sqlite3")
    enabled = os.environ.get("DB_BACKUP_ENABLED", "true").strip().lower() in ("true", "1", "yes")
    backup = None

    if enabled and sqlite:
        primary = Path(db["NAME"])
        custom = os.environ.get("SQLITE_BACKUP_PATH", "").strip()
        path = Path(custom) if custom else primary.with_name(f"{primary.stem}.backup.sqlite3")
        if path.resolve() == primary.resolve():
            raise RuntimeError("SQLITE_BACKUP_PATH must differ from the primary database.")
        backup = {"NAME": str(path)}
    elif enabled:
        host = os.environ.get("POSTGRES_BACKUP_HOST", "").strip()
        port = os.environ.get("POSTGRES_BACKUP_PORT", "").strip()
        if host or port:
            backup = {"HOST": host or db["HOST"], "PORT": port or db["PORT"]}
            if (backup["HOST"], str(backup["PORT"])) == (db["HOST"], str(db["PORT"])):
                raise RuntimeError("The PostgreSQL standby must differ from the primary.")
            # No persistent connections: none may stay attached to the old primary.
            db["CONN_MAX_AGE"] = 0
            db["OPTIONS"] = {**db.get("OPTIONS", {}), "connect_timeout": 5}

    marker = Path(os.environ.get("DB_FAILOVER_MARKER", "").strip() or base_dir / "data" / ".db_failover")
    config = {
        "marker": marker,
        "primary": {key: db[key] for key in ("NAME", "HOST", "PORT") if key in db},
        "backup": backup,
        "check_seconds": float(os.environ.get("DB_CHECK_SECONDS", "").strip() or 5),
        "after_seconds": float(os.environ.get("DB_FAILOVER_AFTER_SECONDS", "").strip() or 30),
    }

    if marker.exists():
        # The marker records where we switched to. Fail loudly if it is unreadable:
        # silently using the stale primary would lose data.
        db.update(json.loads(marker.read_text(encoding="utf-8")))

    return config


def _open(path):
    """Open an existing SQLite file; never creates one."""
    return closing(sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=rw", uri=True, timeout=10))


def _has_schema(con):
    return con.execute("SELECT COUNT(*) FROM django_migrations").fetchone()[0] > 0


def sqlite_ok(path):
    try:
        with _open(path) as con:
            return _has_schema(con)
    except sqlite3.DatabaseError as exc:
        # A busy database is alive.
        return "locked" in str(exc) or "busy" in str(exc)


def copy_sqlite(source, target):
    """Consistent copy that replaces `target` only after the copy passes checks."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(f"{target}.tmp")
    temp.unlink(missing_ok=True)
    try:
        with _open(source) as src, closing(sqlite3.connect(temp)) as dst:
            # shortcut: copies the whole file per change; use Litestream if it grows to gigabytes.
            src.backup(dst)
            if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok" or not _has_schema(dst):
                raise sqlite3.DatabaseError(f"{source} failed the integrity check")
            dst.execute("PRAGMA journal_mode=DELETE")
        for suffix in _SIDECARS:
            Path(f"{target}{suffix}").unlink(missing_ok=True)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def pg_connect(db, target):
    import psycopg

    return psycopg.connect(
        dbname=db["NAME"],
        user=db["USER"],
        password=db["PASSWORD"],
        host=target["HOST"],
        port=target["PORT"],
        connect_timeout=3,
        autocommit=True,
    )


class Monitor:
    def __init__(self, config, db):
        self.config = config
        self.db = db
        self.sqlite = db["ENGINE"].endswith("sqlite3")
        self.down_since = None
        self.synced = None

    def _signature(self):
        result = []
        for suffix in ("", "-wal"):
            try:
                stat = os.stat(f"{self.config['primary']['NAME']}{suffix}")
                result.append((stat.st_ino, stat.st_mtime_ns, stat.st_size))
            except FileNotFoundError:
                result.append(None)
        return result

    def _primary_ok(self):
        primary = self.config["primary"]
        if not self.sqlite:
            import psycopg

            try:
                with pg_connect(self.db, primary) as con:
                    con.execute("SELECT 1")
                return True
            except psycopg.OperationalError as exc:
                # Out of connection slots means busy, not dead.
                return "too many clients" in str(exc) or "connection slots" in str(exc)

        if not sqlite_ok(primary["NAME"]):
            return False

        backup = self.config["backup"]["NAME"]
        signature = self._signature()
        if signature != self.synced or not os.path.exists(backup):
            try:
                copy_sqlite(primary["NAME"], backup)
                self.synced = signature
            except (sqlite3.OperationalError, OSError):
                # Disk full, backup drive gone, file in use: the primary is fine.
                logger.exception("Database backup failed; retrying")
            except sqlite3.DatabaseError:
                logger.exception("Primary database is damaged; backup left untouched")
                return False
        return True

    def _activate_backup(self):
        backup = self.config["backup"]
        if self.sqlite:
            if not sqlite_ok(backup["NAME"]):
                raise RuntimeError("No usable backup database to switch to.")
        else:
            with pg_connect(self.db, backup) as con:
                if con.execute("SELECT pg_is_in_recovery()").fetchone()[0]:
                    if not con.execute("SELECT pg_promote(true, 60)").fetchone()[0]:
                        raise RuntimeError("Standby promotion timed out.")

        marker = self.config["marker"]
        marker.parent.mkdir(parents=True, exist_ok=True)
        temp = Path(f"{marker}.tmp")
        temp.write_text(json.dumps(backup), encoding="utf-8")
        os.replace(temp, marker)
        # Django connections share this dict, so every new connection uses the standby.
        self.db.update(backup)

    def step(self, now=None):
        """One check. Returns True once the application is on the standby."""
        if self.config["marker"].exists():
            return True

        now = time.monotonic() if now is None else now
        if self._primary_ok():
            self.down_since = None
            return False

        if self.down_since is None:
            self.down_since = now
            logger.error("Primary database check failed")
        if now - self.down_since < self.config["after_seconds"]:
            return False

        self._activate_backup()
        logger.critical(
            "PRIMARY DATABASE DOWN: switched to the standby. See `manage.py db_failover`."
        )
        return True

    def run(self):
        while True:
            try:
                if self.step():
                    return
            except Exception:
                logger.exception("Database failover check failed")
            time.sleep(self.config["check_seconds"])


_started = False


def start():
    global _started
    from django.conf import settings

    config = settings.DB_FAILOVER
    if _started or config["backup"] is None or config["marker"].exists():
        return
    _started = True
    monitor = Monitor(config, settings.DATABASES["default"])
    threading.Thread(target=monitor.run, name="db-failover", daemon=True).start()


def restore_sqlite(config, db):
    """Put the standby's data back at the primary path. Keeps the broken file."""
    primary = Path(config["primary"]["NAME"])
    current = db["NAME"]
    if not sqlite_ok(current):
        raise RuntimeError(f"{current} is not usable; nothing was changed.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    failed = primary.with_name(f"{primary.stem}.failed-{stamp}.sqlite3")
    for suffix in ("", *_SIDECARS):
        old = Path(f"{primary}{suffix}")
        if old.exists():
            old.rename(f"{failed}{suffix}")
    copy_sqlite(current, primary)
    config["marker"].unlink()
