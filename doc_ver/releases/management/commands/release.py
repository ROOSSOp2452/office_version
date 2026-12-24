from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError
from django.utils import timezone
from releases import services
from releases.models import ApplicationRelease, BuildJob, version_validator


class Command(BaseCommand):
    help = "Operator release management. No builds execute in this command."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["build", "publish", "rollback", "unpublish", "cancel", "validate", "status", "cleanup"])
        parser.add_argument("version", nargs="?")
        parser.add_argument("--platform", choices=["windows", "linux", "both"], default="both")
        parser.add_argument("--packaging", choices=["onefile", "onedir"], default="onefile")
        parser.add_argument("--rebuild", action="store_true")
        parser.add_argument("--notes", default="")
        parser.add_argument("--channel", choices=["stable", "beta", "alpha"])
        parser.add_argument("--apply", action="store_true", help="Apply cleanup; otherwise only list candidates.")

    def handle(self, *args, **options):
        try:
            action, version = options["action"], options["version"]
            if action == "cleanup":
                self.stdout.write(str(services.cleanup(dry_run=not options["apply"])))
                return
            version_validator(version or "")
            if action != "build":
                release = ApplicationRelease.objects.get(version=version)
            if action == "build":
                channel = options["channel"] or "stable"
                if "-" in version and channel == "stable":
                    raise ValidationError("Prerelease versions require alpha or beta channel.")
                release, _ = ApplicationRelease.objects.get_or_create(version=version, defaults={"title": "DocVer " + version,
                    "notes": options["notes"], "channel": channel})
                platforms = ["windows", "linux"] if options["platform"] == "both" else [options["platform"]]
                services.enqueue(release, platforms, rebuild=options["rebuild"], packaging=options["packaging"])
            elif action == "status":
                self.stdout.write(f"Release {release.version}: {release.status} · channel {release.channel}")
                for artifact in release.artifacts.order_by("platform"):
                    self.stdout.write(f"Artifact {artifact.platform}: build {artifact.build_status}; validation "
                        f"{'accepted' if artifact.validated_at and artifact.validation_notes else 'pending'}"
                        + (f" ({artifact.validation_notes})" if artifact.validation_notes else ""))
                for job in release.jobs.order_by("created_at", "pk"):
                    self.stdout.write(f"Build job {job.pk} {job.platform}: {job.status}" + (f" — {job.error}" if job.error else ""))
                for operation in release.operations.order_by("created_at", "pk"):
                    self.stdout.write(f"Operation {operation.pk} {operation.action}: {operation.status}" + (f" — {operation.error}" if operation.error else ""))
                return
            else:
                release = ApplicationRelease.objects.get(version=version)
                if action in ("publish", "rollback"):
                    services.publish(release, channel=options["channel"])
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
            operation = release.operations.order_by("-created_at", "-pk").first() if action in ("publish", "rollback") and not settings.RELEASE_WRITE_ENABLED else None
            state = f"queued (operation {operation.pk}; run release status {version} for completion)" if operation else "recorded"
            self.stdout.write(self.style.SUCCESS(f"{action} {state}: {version}"))
        except (ValidationError, ApplicationRelease.DoesNotExist) as error:
            raise CommandError(str(error)) from error
