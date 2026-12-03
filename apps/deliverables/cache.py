"""Redis keys of the deliverables app: cached analytics and how to clear it."""

from typing import Any

from django.core.cache import cache

from apps.contracts.cache import clear_summary
from apps.contracts.models import Contract
from apps.deliverables.models import Deliverable
from apps.deliverables.services import blogger_analytics, contract_analytics

ANALYTICS_TIMEOUT = 60 * 10  # 10 minutes
CONTRACT_ANALYTICS_KEY = "deliverables:contract_analytics:{contract_id}"
BLOGGER_ANALYTICS_KEY = "deliverables:blogger_analytics:{blogger_id}"


def contract_analytics_key(contract_id: int) -> str:
    """Key of the cached analytics of one contract."""
    return CONTRACT_ANALYTICS_KEY.format(contract_id=contract_id)


def blogger_analytics_key(blogger_id: int) -> str:
    """Key of the cached analytics of one blogger."""
    return BLOGGER_ANALYTICS_KEY.format(blogger_id=blogger_id)


def get_contract_analytics(contract: Contract) -> dict[str, Any]:
    """Analytics of a contract from Redis; count it only if it is not there."""
    key: str = contract_analytics_key(contract.id)
    data: dict[str, Any] | None = cache.get(key)
    if data is None:
        data = contract_analytics(contract)
        cache.set(key, data, ANALYTICS_TIMEOUT)
    return data


def get_blogger_analytics(blogger: Any) -> dict[str, Any]:
    """Analytics of a blogger from Redis; count it only if it is not there."""
    key: str = blogger_analytics_key(blogger.id)
    data: dict[str, Any] | None = cache.get(key)
    if data is None:
        data = blogger_analytics(blogger)
        cache.set(key, data, ANALYTICS_TIMEOUT)
    return data


def clear_blogger_analytics(blogger_id: int) -> None:
    """Drop the cached analytics of a blogger (a review changed)."""
    cache.delete(blogger_analytics_key(blogger_id))


def clear_post_analytics(deliverable: Deliverable) -> None:
    """A post changed: its contract and its blogger must be counted again."""
    cache.delete(contract_analytics_key(deliverable.contract_id))
    clear_blogger_analytics(deliverable.contract.collaboration.blogger_id)
    clear_summary(deliverable.contract_id)
