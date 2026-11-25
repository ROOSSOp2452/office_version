from django.contrib.staticfiles.management.commands.runserver import Command as StaticRunserver


class Command(StaticRunserver):
    def add_arguments(self, parser):
        super().add_arguments(parser)
        # The local development server supplies the dashboard assets even with DEBUG off.
        parser.set_defaults(insecure_serving=True)
