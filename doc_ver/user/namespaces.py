"""Reserve URL namespaces in the same transaction as identity changes."""
from django.core.exceptions import ValidationError
from django.db import IntegrityError


def reserve(instance, name, kind):
    from .models import OwnerNamespace
    key = name.casefold()
    existing = OwnerNamespace.objects.filter(pk=key).first()
    if existing and getattr(existing, kind + "_id") != instance.pk:
        raise ValidationError("This username or organization slug is already reserved.")
    current = OwnerNamespace.objects.filter(**{kind: instance})
    if current.filter(key=key).exists():
        return
    current.delete()
    try:
        OwnerNamespace.objects.create(key=key, **{kind: instance})
    except IntegrityError as error:
        raise ValidationError("This username or organization slug is already reserved.") from error
