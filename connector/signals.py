"""A changed password ends every connection: whoever had the old one must not keep reading through an assistant."""
from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver

from .connections import disconnect_all


@receiver(post_save, sender=User)
def end_connections(sender, instance, created, raw=False, **kwargs):
    # Django keeps the new password on the object until the save is over, whoever changed it (the app's forms, a reset
    # link, the admin or a command). Re-hashing the same password at sign-in does not.
    if not created and not raw and instance._password is not None:
        disconnect_all(instance)
