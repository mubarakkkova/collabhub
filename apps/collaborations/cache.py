"""Redis keys of the collaborations app: one place for views and tasks."""

from django.core.cache import cache

INCOMING_COUNT_KEY = "collaborations:incoming_count:{business_id}"
INCOMING_COUNT_TIMEOUT = 60 * 60 * 24 * 7  # 7 days
HISTORY_KEY = "collaborations:history:{collaboration_id}"
HISTORY_TIMEOUT = 60 * 10  # 10 minutes


def incoming_count_key(business_id: int) -> str:
    """Key of the counter of new applications for one business."""
    return INCOMING_COUNT_KEY.format(business_id=business_id)


def history_key(collaboration_id: int) -> str:
    """Key of the cached status history of one collaboration."""
    return HISTORY_KEY.format(collaboration_id=collaboration_id)


def add_incoming(business_id: int) -> None:
    """One more new application that the business has not seen yet."""
    key: str = incoming_count_key(business_id)
    cache.add(key, 0, timeout=INCOMING_COUNT_TIMEOUT)
    cache.incr(key)


def get_incoming_count(business_id: int) -> int:
    """How many new applications the business has not seen. 0 if no key."""
    return cache.get(incoming_count_key(business_id), 0)


def reset_incoming(business_id: int) -> None:
    """The business opened the list of incoming applications."""
    cache.delete(incoming_count_key(business_id))


def clear_history(collaboration_id: int) -> None:
    """Drop the cached history after the status changed."""
    cache.delete(history_key(collaboration_id))
