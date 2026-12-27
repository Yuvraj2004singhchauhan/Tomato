"""Entry point for Render and other hosted deployments.

Locally on Windows, this starts Django's development server. In Linux
containers it starts gunicorn with gthread workers (needed for SSE streams)
and runs migrations first.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


def main():
    port = os.environ.get("PORT", "8000")
    os.chdir(BACKEND)
    if os.name == "nt" or os.environ.get("USE_RUNSERVER", "").lower() in ("1", "true", "yes"):
        from django.core.management import execute_from_command_line

        execute_from_command_line(["manage.py", "runserver", f"0.0.0.0:{port}", "--noreload"])
        return

    # Run migrations in a child process so this process stays clean. Otherwise
    # Django setup here starts an extra worker thread and DB connection in the
    # gunicorn master, which then forks its web worker (two workers, two sets
    # of DB connections).
    if os.environ.get("RUN_MIGRATIONS", "true").lower() in ("1", "true", "yes"):
        import subprocess

        subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], check=True)

    from gunicorn.app.wsgiapp import run

    sys.argv = [
        "gunicorn",
        "config.wsgi:application",
        "--bind",
        f"0.0.0.0:{port}",
        "--workers",
        "1",
        "--threads",
        os.environ.get("GUNICORN_THREADS", "16"),
        "--timeout",
        "0",
        "--graceful-timeout",
        "5",
        "--access-logfile",
        "-",
        "--error-logfile",
        "-",
    ]
    run()


if __name__ == "__main__":
    main()
