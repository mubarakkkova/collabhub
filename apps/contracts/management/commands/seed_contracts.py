###
import random
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.utils import timezone

from apps.collaborations.models import Collaboration, CollaborationStatus
from apps.contracts.models import (
    ContentType,
    Contract,
    ContractItem,
    ContractStatus,
)


class Command(BaseCommand):
    help = "Create test contracts (all statuses) and their items."
    MIN_ITEMS = 1
    MAX_ITEMS = 3
    MAX_QUANTITY = 5
    MIN_PRICE = 5_000
    MAX_PRICE = 150_000
    PRICE_STEP = 500
    MIN_DEADLINE_DAYS = 7
    MAX_DEADLINE_DAYS = 60
    CANCEL_REASONS = (
        "Changed the marketing plan.",
        "Could not agree on the deadline.",
        "Blogger is not available anymore.",
        "Budget was cut.",
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "count",
            type=int,
            help="How many contracts to create.",
        )

    def make_items(self) -> list[tuple[str, int, Decimal]]:
        """Random (content_type, quantity, price) rows, one row per content type."""
        types: list[str] = random.sample(
            ContentType.values,
            k=random.randint(self.MIN_ITEMS, self.MAX_ITEMS),
        )
        return [
            (
                content_type,
                random.randint(1, self.MAX_QUANTITY),
                Decimal(
                    random.randint(self.MIN_PRICE, self.MAX_PRICE)
                    // self.PRICE_STEP
                    * self.PRICE_STEP
                ),
            )
            for content_type in types
        ]

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        count: int = options["count"]
        if count <= 0:
            raise CommandError("count must be greater than 0.")

        accepted = Collaboration.objects.filter(
            status=CollaborationStatus.ACCEPTED,
            deleted_at__isnull=True,
        )
        if not accepted.exists():
            raise CommandError(
                "No accepted collaborations. Run seed_collaborations first."
            )
        taken = (
            Contract.objects.filter(deleted_at__isnull=True)
            .exclude(status=ContractStatus.CANCELLED)
            .values_list("collaboration_id", flat=True)
        )
        collaborations: list[Collaboration] = list(
            accepted.exclude(pk__in=taken).select_related("campaign__business")
        )
        if not collaborations:
            raise CommandError(
                "All accepted collaborations already have a contract. "
                "Run seed_collaborations with a bigger number."
            )
        if len(collaborations) < count:
            self.stdout.write(
                self.style.WARNING(
                    f"Only {len(collaborations)} free accepted collaborations left."
                )
            )
        random.shuffle(collaborations)
        collaborations = collaborations[:count]
        statuses: list[str] = list(ContractStatus.values)
        now = timezone.now()
        today = now.date()

        contracts: list[Contract] = []
        items_by_index: list[list[tuple[str, int, Decimal]]] = []
        for index, collaboration in enumerate(collaborations):
            status: str = statuses[index % len(statuses)]
            rows = self.make_items()
            contract = Contract(
                collaboration=collaboration,
                total_amount=sum(
                    (quantity * price for _, quantity, price in rows),
                    Decimal("0.00"),
                ),
                deadline=today
                + timedelta(
                    days=random.randint(
                        self.MIN_DEADLINE_DAYS, self.MAX_DEADLINE_DAYS
                    )
                ),
                status=status,
            )
            if status == ContractStatus.CANCELLED:
                contract.cancel_reason = random.choice(self.CANCEL_REASONS)
                contract.cancelled_by = random.choice(
                    (collaboration.campaign.business, collaboration.blogger)
                )
                contract.cancelled_at = now
            contracts.append(contract)
            items_by_index.append(rows)
        Contract.objects.bulk_create(contracts)

        items: list[ContractItem] = [
            ContractItem(
                contract=contract,
                content_type=content_type,
                quantity=quantity,
                price=price,
            )
            for contract, rows in zip(contracts, items_by_index)
            for content_type, quantity, price in rows
        ]
        ContractItem.objects.bulk_create(items)

        if options["verbosity"] >= 2:
            for contract in contracts:
                self.stdout.write(f"Created {contract}: {contract.total_amount}")
        self.stdout.write(
            self.style.SUCCESS(
                f"Created {len(contracts)} contracts and {len(items)} items"
            )
        )
