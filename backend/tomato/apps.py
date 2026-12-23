import os
import sys

from django.apps import AppConfig


def _sqlite_pragmas(sender, connection, **kwargs):
    """WAL + busy timeout give the SQLite fallback safe concurrent writes."""
    if connection.vendor != "sqlite":
        return
    try:
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA busy_timeout=30000;")
    except Exception:
        pass


class TomatoConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tomato"

    def ready(self):
        from django.db.backends.signals import connection_created

        connection_created.connect(_sqlite_pragmas, dispatch_uid="tomato_sqlite_pragmas")
        # Start the single embedded dispatch worker in serving processes only.
        if os.environ.get("DISABLE_WORKER", "").lower() in ("1", "true", "yes"):
            return
        if os.environ.get("RUN_EMBEDDED_WORKER", "true").lower() not in ("1", "true", "yes"):
            return
        argv = sys.argv
        # Do not start a worker inside test runs or management commands.
        if len(argv) > 1 and argv[1] in (
            "test",
            "migrate",
            "makemigrations",
            "collectstatic",
            "check",
            "shell",
            "run_worker",
            "createsuperuser",
        ):
            return
        if "pytest" in " ".join(argv):
            return
        from .worker import ensure_worker_started

        ensure_worker_started()
