"""Analytics of the deliverables app: all sums are counted by the database."""

from decimal import Decimal
from typing import Any

from django.db.models import Avg, Count, Q, Sum

from apps.contracts.models import Contract, ContractStatus
from apps.deliverables.models import Deliverable, Review


def post_totals(deliverables: Any) -> dict[str, Any]:
    """Count posts by status and sum their numbers (one SQL query)."""
    return deliverables.aggregate(
        posts_total=Count("id"),
        posts_approved=Count("id", filter=Q(status=Deliverable.Status.APPROVED)),
        posts_submitted=Count("id", filter=Q(status=Deliverable.Status.SUBMITTED)),
        posts_needs_changes=Count(
            "id", filter=Q(status=Deliverable.Status.NEEDS_CHANGES)
        ),
        views=Sum("views", default=0),
        likes=Sum("likes", default=0),
        comments=Sum("comments", default=0),
    )


def engagement_rate(likes: int, comments: int, views: int) -> float:
    """(likes + comments) / views in percent. 0 if there are no views."""
    if views == 0:
        return 0.0
    return round((likes + comments) / views * 100, 2)


def contract_analytics(contract: Contract) -> dict[str, Any]:
    """Results of one contract: posts, numbers, ER and the price of 1000 views."""
    totals: dict[str, Any] = post_totals(
        Deliverable.objects.alive().filter(contract=contract)
    )
    views: int = totals["views"]
    cpm: Decimal | None = None
    if views > 0:
        cpm = round(contract.total_amount / views * 1000, 2)
    return {
        "contract": contract.id,
        "status": contract.status,
        "total_amount": contract.total_amount,
        **totals,
        "engagement_rate": engagement_rate(totals["likes"], totals["comments"], views),
        "cpm": cpm,
    }


def blogger_analytics(blogger: Any) -> dict[str, Any]:
    """Results of one blogger: reviews, contracts, posts and average ER."""
    reviews: dict[str, Any] = (
        Review.objects.alive()
        .filter(target=blogger)
        .aggregate(
            average_rating=Avg("rating"),
            reviews_count=Count("id"),
        )
    )
    contracts_completed: int = (
        Contract.objects.alive()
        .filter(collaboration__blogger=blogger, status=ContractStatus.COMPLETED)
        .count()
    )
    totals: dict[str, Any] = post_totals(
        Deliverable.objects.alive().filter(contract__collaboration__blogger=blogger)
    )
    average_rating: float | None = reviews["average_rating"]
    return {
        "blogger": blogger.id,
        "full_name": blogger.full_name,
        "average_rating": round(average_rating, 2) if average_rating else None,
        "reviews_count": reviews["reviews_count"],
        "contracts_completed": contracts_completed,
        **totals,
        "engagement_rate": engagement_rate(
            totals["likes"], totals["comments"], totals["views"]
        ),
    }
