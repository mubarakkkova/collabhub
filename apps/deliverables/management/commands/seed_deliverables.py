"""Fill the DB with test posts, reviews and daily stats.

Usage: python manage.py seed_deliverables 30
"""

import random
import uuid
from datetime import date, timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.utils import timezone

from apps.contracts.models import Contract, ContractStatus
from apps.deliverables.models import Deliverable, DeliverableStatsSnapshot, Review


class Command(BaseCommand):
    """Creates posts for contracts, reviews for completed contracts
    and daily stats snapshots for every created post."""

    help = "Create test posts, reviews and daily stats snapshots."

    DEFAULT_DAYS = 7
    POST_HOSTS = (
        "https://www.instagram.com/p/",
        "https://www.tiktok.com/@collabhub/video/",
        "https://www.youtube.com/watch?v=",
    )
    MIN_VIEWS = 1_000
    MAX_VIEWS = 80_000
    MIN_LIKE_SHARE = 0.02  # likes = 2-8% of views
    MAX_LIKE_SHARE = 0.08
    MIN_COMMENT_SHARE = 0.002  # comments = 0.2-1% of views
    MAX_COMMENT_SHARE = 0.01
    MIN_RATING = 3
    MAX_RATING = 5
    REVIEW_COMMENTS = (
        "Great work, everything on time.",
        "Good communication, would work again.",
        "The result was fine, a bit late.",
        "Very professional, thank you!",
    )
    CHANGE_COMMENTS = (
        "Please add the brand hashtag.",
        "Mention the promo code in the first line.",
        "Use the new product photo.",
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "count",
            type=int,
            help="How many posts to create.",
        )
        parser.add_argument(
            "--days",
            type=int,
            default=self.DEFAULT_DAYS,
            help="For how many days to create stats snapshots.",
        )

    def make_post_url(self) -> str:
        """A unique fake link to a post."""
        return f"{random.choice(self.POST_HOSTS)}{uuid.uuid4().hex[:11]}"

    def make_status(self, contract: Contract) -> str:
        """Posts of a completed contract are approved, others are random."""
        if contract.status == ContractStatus.COMPLETED:
            return Deliverable.Status.APPROVED
        return random.choice(Deliverable.Status.values)

    def make_deliverable(self, contract: Contract, days: int) -> Deliverable:
        """One post with numbers that look real."""
        views: int = random.randint(self.MIN_VIEWS, self.MAX_VIEWS)
        like_share: float = random.uniform(self.MIN_LIKE_SHARE, self.MAX_LIKE_SHARE)
        comment_share: float = random.uniform(
            self.MIN_COMMENT_SHARE, self.MAX_COMMENT_SHARE
        )
        status: str = self.make_status(contract)
        # published before the first snapshot day
        published_at = timezone.now() - timedelta(days=days + random.randint(0, 3))
        return Deliverable(
            contract=contract,
            post_url=self.make_post_url(),
            published_at=published_at,
            views=views,
            likes=int(views * like_share),
            comments=int(views * comment_share),
            status=status,
            business_comment=(
                random.choice(self.CHANGE_COMMENTS)
                if status == Deliverable.Status.NEEDS_CHANGES
                else ""
            ),
        )

    def make_snapshots(
        self, deliverable: Deliverable, days: int, today: date
    ) -> list[DeliverableStatsSnapshot]:
        """Numbers grow day by day and end at the post's current numbers.

        A post gets most views in the first days, so growth slows down.
        """
        snapshots: list[DeliverableStatsSnapshot] = []
        for day in range(days):
            share: float = 1 - (1 - (day + 1) / days) ** 2
            snapshots.append(
                DeliverableStatsSnapshot(
                    deliverable=deliverable,
                    date=today - timedelta(days=days - 1 - day),
                    views=int(deliverable.views * share),
                    likes=int(deliverable.likes * share),
                    comments=int(deliverable.comments * share),
                )
            )
        return snapshots

    def make_reviews(self, contracts: list[Contract]) -> list[Review]:
        """Business and blogger review each other after a completed contract."""
        taken: set[tuple[int, int]] = set(
            Review.objects.alive().values_list("contract_id", "author_id")
        )
        reviews: list[Review] = []
        for contract in contracts:
            if contract.status != ContractStatus.COMPLETED:
                continue
            business = contract.collaboration.campaign.business
            blogger = contract.collaboration.blogger
            for author, target in ((business, blogger), (blogger, business)):
                if (contract.id, author.id) in taken:
                    continue
                reviews.append(
                    Review(
                        contract=contract,
                        author=author,
                        target=target,
                        rating=random.randint(self.MIN_RATING, self.MAX_RATING),
                        comment=random.choice(self.REVIEW_COMMENTS),
                    )
                )
        return reviews

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        count: int = options["count"]
        days: int = options["days"]
        if count <= 0:
            raise CommandError("count must be greater than 0.")
        if days <= 0:
            raise CommandError("--days must be greater than 0.")

        contracts: list[Contract] = list(
            Contract.objects.filter(
                deleted_at__isnull=True,
                status__in=(ContractStatus.IN_PROGRESS, ContractStatus.COMPLETED),
            ).select_related(
                "collaboration__campaign__business",
                "collaboration__blogger",
            )
        )
        if not contracts:
            raise CommandError(
                "No contracts in progress or completed. Run seed_contracts first."
            )

        deliverables: list[Deliverable] = [
            self.make_deliverable(random.choice(contracts), days) for _ in range(count)
        ]
        Deliverable.objects.bulk_create(deliverables)

        today: date = timezone.localdate()
        snapshots: list[DeliverableStatsSnapshot] = []
        for deliverable in deliverables:
            snapshots.extend(self.make_snapshots(deliverable, days, today))
        DeliverableStatsSnapshot.objects.bulk_create(snapshots, ignore_conflicts=True)

        reviews: list[Review] = self.make_reviews(contracts)
        Review.objects.bulk_create(reviews)

        if options["verbosity"] >= 2:
            for deliverable in deliverables:
                self.stdout.write(f"Created {deliverable}")
        self.stdout.write(
            self.style.SUCCESS(
                f"Created {len(deliverables)} posts, {len(snapshots)} snapshots, "
                f"{len(reviews)} reviews"
            )
        )
