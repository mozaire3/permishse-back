from datetime import timedelta

from django.utils import timezone


def touch_last_seen(user):
    """Met à jour last_seen au plus une fois par minute."""
    now = timezone.now()
    if not user.last_seen or now - user.last_seen > timedelta(minutes=1):
        type(user).objects.filter(pk=user.pk).update(last_seen=now)
        user.last_seen = now
