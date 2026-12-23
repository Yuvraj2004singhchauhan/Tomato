import logging
import threading

from django.conf import settings

from . import dispatch

logger = logging.getLogger("tomato.worker")

_started = False
_lock = threading.Lock()


def worker_loop(stop_event):
    logger.info("dispatch worker started (poll=%ss)", settings.WORKER_POLL_SECONDS)
    try:
        dispatch.reset_stale_jobs()
    except Exception:
        logger.exception("worker reset failed")
    while not stop_event.is_set():
        try:
            dispatch.run_once()
        except Exception:
            logger.exception("worker iteration failed")
        stop_event.wait(settings.WORKER_POLL_SECONDS)
    logger.info("dispatch worker stopped")


def ensure_worker_started():
    global _started
    with _lock:
        if _started:
            return
        _started = True
        stop_event = threading.Event()
        thread = threading.Thread(target=worker_loop, args=(stop_event,), daemon=True, name="tomato-dispatch-worker")
        thread.start()
