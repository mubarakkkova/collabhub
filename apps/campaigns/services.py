"""Cache keys of the campaigns app and the one place that clears them."""

from django.core.cache import cache

ACTIVE_LIST_PREFIX = "campaigns:active"
STATS_KEY = "campaigns:stats:{campaign_id}"
CACHE_TIMEOUT = 60 * 5


def build_active_list_key(
    page: str,
    niche: str,
    platform: str,
    ordering: str,
) -> str:
    """One key per combination of page and filters."""
    return f"{ACTIVE_LIST_PREFIX}:{page}:{niche}:{platform}:{ordering}"


def build_stats_key(campaign_id: int) -> str:
    """Key of the stats answer of one campaign."""
    return STATS_KEY.format(campaign_id=campaign_id)


def invalidate_campaign_cache(campaign_id: int | None = None) -> None:
    """Drop the public list, and the stats of one campaign when it is given."""
    cache.delete_pattern(f"{ACTIVE_LIST_PREFIX}:*")
    if campaign_id is not None:
        cache.delete(build_stats_key(campaign_id))
