from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError
from django.utils import timezone
from releases import services
from releases.models import ApplicationRelease, BuildJob, version_validator


class Command(BaseCommand):
    help = "Operator release management. No builds execute in this command."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["build", "publish", "rollback", "unpublish", "cancel", "validate", "cleanup"])
        parser.add_argument("version", nargs="?")
        parser.add_argument("--platform", choices=["windows", "linux", "both"], default="both")
        parser.add_argument("--packaging", choices=["onefile", "onedir"], default="onefile")
        parser.add_argument("--rebuild", action="store_true")
        parser.add_argument("--notes", default="")
        parser.add_argument("--channel", choices=["stable", "beta", "alpha"], default="stable")
        parser.add_argument("--apply", action="store_true", help="Apply cleanup; otherwise only list candidates.")

    def handle(self, *args, **options):
        try:
            action, version = options["action"], options["version"]
            if action == "cleanup":
                self.stdout.write(str(services.cleanup(dry_run=not options["apply"])))
                return
            version_validator(version or "")
            if action == "build":
                if "-" in version and options["channel"] == "stable":
                    raise ValidationError("Prerelease versions require alpha or beta channel.")
                release, _ = ApplicationRelease.objects.get_or_create(version=version, defaults={"title": "DocVer " + version,
                    "notes": options["notes"], "channel": options["channel"]})
                platforms = ["windows", "linux"] if options["platform"] == "both" else [options["platform"]]
                services.enqueue(release, platforms, rebuild=options["rebuild"], packaging=options["packaging"])
            else:
                release = ApplicationRelease.objects.get(version=version)
                if action in ("publish", "rollback"):
                    services.publish(release)
                elif action == "unpublish":
                    services.unpublish(release)
                elif action == "cancel":
                    jobs = release.jobs.filter(status__in=["queued", "running"])
                    if options["platform"] != "both":
                        jobs = jobs.filter(platform=options["platform"])
                    for job in jobs:
                        services.cancel(job)
                elif action == "validate":
                    if not options["notes"].strip() or options["platform"] == "both":
                        raise ValidationError("Select one platform and supply native test results with --notes.")
                    artifact = release.artifacts.get(platform=options["platform"])
                    services.verify(artifact)
                    artifact.validation_notes, artifact.validated_at = options["notes"], timezone.now()
                    artifact.save()
                    services.audit(release, None, "native_validation", options["notes"])
            from django.conf import settings
            state = "queued" if action in ("publish", "rollback") and not settings.RELEASE_WRITE_ENABLED else "recorded"
            self.stdout.write(self.style.SUCCESS(f"{action} {state}: {version}"))
        except (ValidationError, ApplicationRelease.DoesNotExist) as error:
            raise CommandError(str(error)) from error
