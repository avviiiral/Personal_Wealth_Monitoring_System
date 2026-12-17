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
import shutil
import sqlite3
import subprocess
import threading
import time
from contextlib import closing, contextmanager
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
    autostart_standby = (
        enabled
        and not sqlite
        and os.environ.get("DB_BACKUP_AUTOSTART_STANDBY", "false").strip().lower()
        in ("true", "1", "yes")
    )
    standby_data_dir = os.environ.get("POSTGRES_STANDBY_DATA_DIR", "").strip()
    postgres_bin_dir = os.environ.get("POSTGRES_BIN_DIR", "").strip()
    standby_listen_addresses = os.environ.get("POSTGRES_STANDBY_LISTEN_ADDRESSES", "").strip()
    try:
        standby_start_timeout = float(
            os.environ.get("DB_STANDBY_START_TIMEOUT_SECONDS", "30").strip() or 30
        )
        standby_restart_interval = float(
            os.environ.get("DB_STANDBY_RESTART_INTERVAL_SECONDS", "30").strip() or 30
        )
    except ValueError as exc:
        raise RuntimeError("Standby startup and retry intervals must be numeric.") from exc
    if standby_start_timeout <= 0 or standby_restart_interval <= 0:
        raise RuntimeError("Standby startup and retry intervals must be greater than zero.")

    logs_dir = base_dir / "logs"
    config = {
        "marker": marker,
        "primary": {key: db[key] for key in ("NAME", "HOST", "PORT") if key in db},
        "backup": backup,
        "check_seconds": float(os.environ.get("DB_CHECK_SECONDS", "").strip() or 5),
        "after_seconds": float(os.environ.get("DB_FAILOVER_AFTER_SECONDS", "").strip() or 30),
        "autostart_standby": autostart_standby and backup is not None,
        "standby_data_dir": Path(standby_data_dir).expanduser() if standby_data_dir else None,
        "postgres_bin_dir": Path(postgres_bin_dir).expanduser() if postgres_bin_dir else None,
        "standby_listen_addresses": standby_listen_addresses,
        "standby_start_timeout": standby_start_timeout,
        "standby_restart_interval": standby_restart_interval,
        # Keep pg_ctl's startup log outside PostgreSQL's own data/log directory.
        "standby_startup_log": Path(
            os.environ.get("POSTGRES_STANDBY_STARTUP_LOG", "").strip()
            or logs_dir / "postgres_standby_startup.log"
        ).expanduser(),
        "standby_start_lock": logs_dir / ".postgres_standby_start.lock",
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


def _pg_ctl_executable(config):
    """Resolve pg_ctl without assuming that PostgreSQL's bin folder is on PATH."""
    bin_dir = config.get("postgres_bin_dir")
    names = ("pg_ctl.exe", "pg_ctl") if os.name == "nt" else ("pg_ctl", "pg_ctl.exe")

    if bin_dir:
        for name in names:
            candidate = Path(bin_dir) / name
            if candidate.is_file():
                return str(candidate)
        raise FileNotFoundError(
            f"pg_ctl was not found in POSTGRES_BIN_DIR: {bin_dir}"
        )

    for name in names:
        executable = shutil.which(name)
        if executable:
            return executable

    raise FileNotFoundError(
        "pg_ctl was not found. Set POSTGRES_BIN_DIR or add PostgreSQL bin to PATH."
    )


def _postgres_standby_is_recovering(db, target):
    """Return True for a streaming standby, False for a primary, or None if unreachable."""
    import psycopg

    try:
        with pg_connect(db, target) as con:
            return bool(con.execute("SELECT pg_is_in_recovery()").fetchone()[0])
    except psycopg.OperationalError as exc:
        # Authentication and database-selection failures are configuration errors,
        # not evidence that the server is merely starting or temporarily offline.
        sqlstate = getattr(exc, "sqlstate", None)
        if sqlstate and (sqlstate.startswith("28") or sqlstate.startswith("3D")):
            raise
        return None


@contextmanager
def _exclusive_file_lock(path):
    """Serialize standby startup across Django worker processes."""
    lock_path = Path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    with lock_path.open("a+b") as handle:
        acquired = False
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    acquired = True
                except OSError:
                    acquired = False
            else:
                import fcntl

                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                except BlockingIOError:
                    acquired = False

            yield acquired
        finally:
            if acquired:
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _wait_for_postgres_standby(db, target, timeout):
    """Wait until the configured endpoint accepts connections as a standby."""
    deadline = time.monotonic() + timeout
    while True:
        state = _postgres_standby_is_recovering(db, target)
        if state is True:
            return True
        if state is False:
            raise RuntimeError(
                "The configured standby endpoint is reachable but is not in recovery; "
                "refusing to use or restart it as a standby."
            )
        if time.monotonic() >= deadline:
            return False
        time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))


def _startup_log_tail(path, max_lines=30):
    """Return recent PostgreSQL startup diagnostics without masking the original error."""
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return f"Unable to read PostgreSQL startup log {path}: {exc}"
    return "\n".join(lines[-max_lines:])


def ensure_postgres_standby(config, db):
    """Start the configured PostgreSQL standby when it is stopped.

    This function never creates, replaces, promotes, or deletes a data directory.
    It only starts an existing cluster that contains standby.signal. A failover
    marker suppresses startup because the standby may already have been promoted.
    """
    if not config.get("autostart_standby") or config.get("backup") is None:
        return False
    if config["marker"].exists():
        return False

    data_dir = config.get("standby_data_dir")
    if data_dir is None:
        raise RuntimeError(
            "DB_BACKUP_AUTOSTART_STANDBY is enabled but "
            "POSTGRES_STANDBY_DATA_DIR is not configured."
        )
    data_dir = Path(data_dir).expanduser()
    if not data_dir.is_dir():
        raise RuntimeError(f"PostgreSQL standby data directory does not exist: {data_dir}")
    if not (data_dir / "standby.signal").is_file():
        raise RuntimeError(
            f"{data_dir} does not contain standby.signal; refusing to start it as a standby."
        )

    target = config["backup"]
    try:
        port = int(target["PORT"])
    except (TypeError, ValueError) as exc:
        raise RuntimeError("POSTGRES_BACKUP_PORT must be a valid TCP port.") from exc
    if not 1 <= port <= 65535:
        raise RuntimeError("POSTGRES_BACKUP_PORT must be between 1 and 65535.")

    timeout = config["standby_start_timeout"]
    lock_path = config["standby_start_lock"]

    with _exclusive_file_lock(lock_path) as acquired:
        if not acquired:
            # Another backend worker may be starting the same standby.
            if _wait_for_postgres_standby(db, target, timeout):
                return True
            raise RuntimeError(
                "Another process holds the standby startup lock, but the standby "
                "did not become ready before the startup timeout."
            )

        state = _postgres_standby_is_recovering(db, target)
        if state is True:
            logger.info("PostgreSQL standby is already running on %s:%s", target["HOST"], port)
            return True
        if state is False:
            raise RuntimeError(
                "The configured standby endpoint is reachable but is not in recovery; "
                "refusing to start another PostgreSQL instance."
            )

        pg_ctl = _pg_ctl_executable(config)
        status = subprocess.run(
            [pg_ctl, "-D", str(data_dir), "status"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        status_output = "\n".join(part for part in (status.stdout, status.stderr) if part).strip()

        if status.returncode == 0:
            if _wait_for_postgres_standby(db, target, timeout):
                return True
            raise RuntimeError(
                "pg_ctl reports that the standby process is running, but its configured "
                f"database endpoint did not become ready. {status_output}"
            )
        if status.returncode != 3:
            raise RuntimeError(
                "Unable to determine PostgreSQL standby process state. "
                f"pg_ctl exited {status.returncode}: {status_output}"
            )

        startup_log = Path(config["standby_startup_log"])
        startup_log.parent.mkdir(parents=True, exist_ok=True)
        # The startup log is deliberately outside the PostgreSQL data directory.
        try:
            startup_log.resolve().relative_to(data_dir.resolve())
        except ValueError:
            pass
        else:
            raise RuntimeError(
                "POSTGRES_STANDBY_STARTUP_LOG must be outside POSTGRES_STANDBY_DATA_DIR."
            )

        options = [f"-p {port}"]
        listen_addresses = config.get("standby_listen_addresses", "").strip()
        if listen_addresses:
            options.append(f"-c listen_addresses={listen_addresses}")

        command = [
            pg_ctl,
            "-D",
            str(data_dir),
            "-l",
            str(startup_log),
            "-o",
            " ".join(options),
            "-t",
            str(max(1, int(timeout))),
            "-w",
            "start",
        ]
        # Do not capture pg_ctl stdout/stderr with PIPE here. On Windows,
        # the PostgreSQL postmaster spawned by pg_ctl can inherit those pipe
        # handles. Python's communicate() then waits for EOF from a long-lived
        # postgres.exe process and Django never completes app initialization.
        # PostgreSQL server output is already redirected to startup_log via -l.
        try:
            result = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout + 15,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            # pg_ctl may have timed out after the postmaster became available.
            if _wait_for_postgres_standby(db, target, min(timeout, 5)):
                logger.info("PostgreSQL standby became ready while pg_ctl was timing out.")
                return True
            diagnostics = _startup_log_tail(startup_log)
            raise RuntimeError(
                f"pg_ctl did not finish starting the PostgreSQL standby within "
                f"{timeout + 15:g} seconds. Startup log: "
                f"{diagnostics or 'no startup diagnostics available'}"
            ) from exc

        diagnostics = _startup_log_tail(startup_log)
        if result.returncode != 0:
            # A concurrent/manual start can win the race after pg_ctl status.
            if _wait_for_postgres_standby(db, target, min(timeout, 5)):
                logger.info("PostgreSQL standby became ready during a concurrent start.")
                return True
            raise RuntimeError(
                f"pg_ctl could not start the PostgreSQL standby (exit {result.returncode}). "
                f"Startup log: {diagnostics or 'no startup diagnostics available'}"
            )

        if not _wait_for_postgres_standby(db, target, timeout):
            raise RuntimeError(
                f"PostgreSQL standby did not become reachable on {target['HOST']}:{port} "
                f"within {timeout:g} seconds. Startup log: "
                f"{diagnostics or 'no startup diagnostics available'}"
            )

        logger.info(
            "Started PostgreSQL standby on %s:%s from %s",
            target["HOST"],
            port,
            data_dir,
        )
        return True


class Monitor:
    def __init__(self, config, db):
        self.config = config
        self.db = db
        self.sqlite = db["ENGINE"].endswith("sqlite3")
        self.down_since = None
        self.synced = None
        self.last_standby_attempt = 0.0

    def ensure_standby(self, force=False):
        """Start/restart the configured standby, with a retry interval."""
        if not self.config.get("autostart_standby") or self.config["marker"].exists():
            return False

        now = time.monotonic()
        retry_interval = self.config.get("standby_restart_interval", 30)
        if not force and now - self.last_standby_attempt < retry_interval:
            return False

        self.last_standby_attempt = now
        try:
            return ensure_postgres_standby(self.config, self.db)
        except Exception:
            logger.exception("Unable to ensure PostgreSQL standby is running")
            return False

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
            if self.config["marker"].exists():
                return
            # Keep a configured PostgreSQL standby available while PWMS is serving.
            # The retry interval prevents a tight pg_ctl restart loop.
            self.ensure_standby()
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
    # Try once during backend startup so the API does not depend on a separate
    # Windows service or Task Scheduler entry. Failures are logged; the monitor
    # keeps retrying while the backend is running.
    monitor.ensure_standby(force=True)
    try:
        threading.Thread(target=monitor.run, name="db-failover", daemon=True).start()
    except Exception:
        _started = False
        logger.exception("Unable to start database failover monitor")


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
