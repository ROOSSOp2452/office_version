from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from user.accounts import audit, revoke
from user.models import Account, DeletedAccount, DeletionRequest, PendingObjectDeletion
from user.object_store import delete_pending
from user.repositories import delete_repository


class Command(BaseCommand):
    help = "Permanently remove accounts whose 30-day recovery period has expired."

    def handle(self, *args, **options):
        count = 0
        for pk in DeletionRequest.objects.filter(expires__lte=timezone.now()).values_list("account_id", flat=True).iterator():
            with transaction.atomic():
                account = Account.objects.select_for_update().filter(pk=pk, status=Account.State.PENDING).first()
                if not account or not DeletionRequest.objects.select_for_update().filter(
                        account=account, expires__lte=timezone.now()).exists():
                    continue
                revoke(account)
                for repo in list(account.repositories.all()):
                    delete_repository(repo)
                account.delete()
                DeletedAccount.objects.create()
                count += 1
                transaction.on_commit(lambda: audit.info("Permanently removed an expired account"))
        for pk in PendingObjectDeletion.objects.values_list("pk", flat=True).iterator():
            delete_pending(pk)
        self.stdout.write(f"Deleted {count} expired account(s). Storage deletions pending: {PendingObjectDeletion.objects.count()}.")
