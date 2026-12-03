"""Redis keys of the contracts app: one place for views and tasks."""

from typing import Any

from django.core.cache import cache

SUMMARY_KEY = "contracts:summary:{contract_id}"
SUMMARY_TIMEOUT = 60 * 10  # 10 minutes




REMINDER_KEY = "contracts:reminder:{kind}:{contract_id}:{day}"
REMINDER_TIMEOUT = 60 * 60 * 24  # 1 day


def mark_reminded(kind: str, contract_id: int, day: str) -> bool:
    """Remember that a reminder was sent today.

    Return True the first time and False if it was already sent today,
    so a restarted task does not send the same email twice.
    """
    key: str = REMINDER_KEY.format(kind=kind, contract_id=contract_id, day=day)
    return cache.add(key, 1, timeout=REMINDER_TIMEOUT)
