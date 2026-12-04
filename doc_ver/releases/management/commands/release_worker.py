from django.core.management.base import BaseCommand
from releases.worker import work


class Command(BaseCommand):
    help = "Run the trusted Ubuntu host build worker (requires local Docker access)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        work(options["once"])
