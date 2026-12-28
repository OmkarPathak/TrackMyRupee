"""A changed password ends every connection: whoever had the old one must not keep reading through an assistant."""
from allauth.account.signals import password_changed, password_reset, password_set
from django.dispatch import receiver

from .connections import disconnect_all


@receiver([password_changed, password_reset, password_set])
def end_connections(sender, user, **kwargs):
    disconnect_all(user)
