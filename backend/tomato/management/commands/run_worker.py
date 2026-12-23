import logging
import threading

from django.core.management.base import BaseCommand

from tomato.worker import worker_loop

logger = logging.getLogger("tomato.worker")


class Command(BaseCommand):
    help = "Run the dispatch worker in the foreground (standalone mode)."

    def handle(self, *args, **options):
        stop = threading.Event()
        try:
            worker_loop(stop)
        except KeyboardInterrupt:
            stop.set()
            self.stdout.write("Worker stopped.")
