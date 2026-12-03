"""Contracts between a business and a blogger and the items of a contract."""

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.db.models import (
    CASCADE,
    PROTECT,
    SET_NULL,
    CharField,
    CheckConstraint,
    DateField,
    DateTimeField,
    DecimalField,
    F,
    ForeignKey,
    Index,
    Manager,
    PositiveIntegerField,
    Q,
    QuerySet,
    Sum,
    TextChoices,
    TextField,
    UniqueConstraint,
)
from django.utils.translation import gettext_lazy as _

from apps.abstracts.models import AbstractBaseModel


class ContractStatus(TextChoices):
    DRAFT = "draft", _("Draft")
    AGREED = "agreed", _("Agreed")
    IN_PROGRESS = "in_progress", _("In Progress")
    COMPLETED = "completed", _("Completed")
    CANCELLED = "cancelled", _("Cancelled")


class ContentType(TextChoices):
    POST = "post", _("Post")
    REELS = "reels", _("Reels")
    STORY = "story", _("Story")


# Which status can go to which. Every other transition is forbidden.
CONTRACT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    ContractStatus.DRAFT: (ContractStatus.AGREED, ContractStatus.CANCELLED),
    ContractStatus.AGREED: (ContractStatus.IN_PROGRESS, ContractStatus.CANCELLED),
    ContractStatus.IN_PROGRESS: (ContractStatus.COMPLETED, ContractStatus.CANCELLED),
    ContractStatus.COMPLETED: (),
    ContractStatus.CANCELLED: (),
}

# A "live" contract: not soft deleted and not cancelled.
# Only one live contract can exist for one collaboration.
LIVE_CONTRACT_Q: Q = Q(deleted_at__isnull=True) & ~Q(status=ContractStatus.CANCELLED)


class Contract(AbstractBaseModel):
    STATUS_MAX_LEN: int = 20
    TOTAL_AMOUNT_MAX_DIGITS: int = 12
    TOTAL_AMOUNT_DECIMAL_PLACES: int = 2

    collaboration = ForeignKey(
        to="collaborations.Collaboration",
        on_delete=PROTECT,
        related_name="contracts",
        verbose_name=_("collaboration"),
    )
    total_amount = DecimalField(
        max_digits=TOTAL_AMOUNT_MAX_DIGITS,
        decimal_places=TOTAL_AMOUNT_DECIMAL_PLACES,
        default=Decimal("0.00"),
        verbose_name=_("total amount"),
        help_text=_("Total contract amount in KZT."),
    )
    deadline = DateField(
        verbose_name=_("deadline"),
        help_text=_("Date by which all deliverables must be submitted."),
    )
    status = CharField(
        max_length=STATUS_MAX_LEN,
        choices=ContractStatus,
        default=ContractStatus.DRAFT,
        db_index=True,
        verbose_name=_("status"),
    )
    cancel_reason = TextField(
        blank=True,
        default="",
        verbose_name=_("cancel reason"),
        help_text=_("Why the contract was cancelled."),
    )
    cancelled_by = ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=SET_NULL,
        null=True,
        blank=True,
        related_name="cancelled_contracts",
        verbose_name=_("cancelled by"),
    )
    cancelled_at = DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("cancelled at"),
    )

    if TYPE_CHECKING:
        # Added by Django at runtime; declared here only for the type checker.
        items: "Manager[ContractItem]"

        def get_status_display(self) -> str: ...

    class Meta:
        verbose_name = _("contract")
        verbose_name_plural = _("contracts")
        ordering = ("-created_at",)
        constraints = [
            UniqueConstraint(
                fields=("collaboration",),
                condition=LIVE_CONTRACT_Q,
                name="unique_live_contract_per_collaboration",
            ),
            CheckConstraint(
                condition=Q(total_amount__gte=Decimal("0.00")),
                name="contract_total_amount_non_negative",
            ),
        ]
        indexes = [
            Index(
                fields=("status", "-created_at"),
                name="contract_status_created_idx",
            ),
        ]

    def __str__(self) -> str:
        return _("Contract #%(id)s — %(status)s") % {
            "id": self.pk,
            "status": self.get_status_display(),
        }

    # ---------------- Parties of the contract ----------------

    @property
    def business_id(self) -> int:
        """Id of the business that owns the campaign of the contract."""
        return self.collaboration.campaign.business_id

    @property
    def blogger_id(self) -> int:
        """Id of the blogger who sent the collaboration."""
        return self.collaboration.blogger_id

    def is_participant(self, user: Any) -> bool:
        """Return True if the user is the business or the blogger."""
        return user.id in (self.business_id, self.blogger_id)

    # ---------------- Status ----------------

    def can_move_to(self, new_status: str) -> bool:
        """Return True if the status can change from the current to new_status."""
        return new_status in CONTRACT_TRANSITIONS.get(self.status, ())

    # ---------------- Items ----------------

    def alive_items(self) -> QuerySet:
        """Items of the contract that are not soft deleted."""
        return self.items.filter(deleted_at__isnull=True)

    def items_total(self) -> Decimal:
        """Sum of quantity * price over the alive items."""
        total: Any = self.alive_items().aggregate(
            total=Sum(F("quantity") * F("price"), default=Decimal("0.00")),
        )["total"]
        return Decimal(total).quantize(Decimal("0.01"))

    def recalculate_total(self) -> Decimal:
        """Write the sum of the items into total_amount and return it."""
        self.total_amount = self.items_total()
        self.save(update_fields=("total_amount", "updated_at"))
        return self.total_amount


class ContractItem(AbstractBaseModel):
    CONTENT_TYPE_MAX_LEN: int = 20
    PRICE_MAX_DIGITS: int = 10
    PRICE_DECIMAL_PLACES: int = 2

    contract = ForeignKey(
        to="contracts.Contract",
        on_delete=CASCADE,
        related_name="items",
        verbose_name=_("contract"),
    )
    content_type = CharField(
        max_length=CONTENT_TYPE_MAX_LEN,
        choices=ContentType,
        verbose_name=_("content type"),
        help_text=_("What the blogger delivers: post, story or reels."),
    )
    quantity = PositiveIntegerField(
        default=1,
        verbose_name=_("quantity"),
        help_text=_("How many pieces of this content type."),
    )
    price = DecimalField(
        max_digits=PRICE_MAX_DIGITS,
        decimal_places=PRICE_DECIMAL_PLACES,
        default=Decimal("0.00"),
        verbose_name=_("price"),
        help_text=_("Price per piece in KZT."),
    )

    if TYPE_CHECKING:
        # Added by Django at runtime; declared here only for the type checker.
        def get_content_type_display(self) -> str: ...

    class Meta:
        verbose_name = _("contract item")
        verbose_name_plural = _("contract items")
        ordering = ("contract", "content_type")
        constraints = [
            UniqueConstraint(
                fields=("contract", "content_type"),
                condition=Q(deleted_at__isnull=True),
                name="unique_active_contract_content_type",
            ),
            CheckConstraint(
                condition=Q(quantity__gte=1),
                name="contract_item_quantity_positive",
            ),
            CheckConstraint(
                condition=Q(price__gte=Decimal("0.00")),
                name="contract_item_price_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_content_type_display()} ×{self.quantity}"

    @property
    def subtotal(self) -> Decimal:
        return self.quantity * self.price
