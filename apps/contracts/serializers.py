"""Serializers of the contracts app: one serializer for one job."""

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework.serializers import (
    CharField,
    ChoiceField,
    DateField,
    DecimalField,
    IntegerField,
    ModelSerializer,
    PrimaryKeyRelatedField,
    Serializer,
    ValidationError,
)

from apps.collaborations.models import Collaboration, CollaborationStatus
from apps.contracts.models import (
    LIVE_CONTRACT_Q,
    Contract,
    ContractItem,
    ContractStatus,
)

CANCEL_REASON_MAX_LENGTH = 500


# Contract items


class ContractItemSerializer(ModelSerializer):
    """One item of a contract for reading."""

    content_type_display = CharField(
        source="get_content_type_display",
        read_only=True,
    )
    subtotal = DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        """Meta class for ContractItemSerializer."""

        model = ContractItem
        fields = (
            "id",
            "contract",
            "content_type",
            "content_type_display",
            "quantity",
            "price",
            "subtotal",
            "created_at",
            "updated_at",
        )


class ContractItemWriteSerializer(ModelSerializer):
    """Create or change an item. The contract comes from the URL (context)."""

    class Meta:
        """Meta class for ContractItemWriteSerializer."""

        model = ContractItem
        fields = ("content_type", "quantity", "price")

    def validate_quantity(self, quantity: int) -> int:
        """At least one piece of content."""
        if quantity < 1:
            raise ValidationError(_("The quantity must be at least 1."))
        return quantity

    def validate_price(self, price: Decimal) -> Decimal:
        """The price cannot be below zero."""
        if price < 0:
            raise ValidationError(_("The price cannot be negative."))
        return price

    def validate_content_type(self, content_type: str) -> str:
        """One content type only once in one contract."""
        contract: Contract = self.context["contract"]
        same_type: Any = contract.alive_items().filter(content_type=content_type)
        if self.instance is not None:
            same_type = same_type.exclude(pk=self.instance.pk)
        if same_type.exists():
            raise ValidationError(
                _("This contract already has an item with this content type."),
            )
        return content_type


# Contracts


class ContractListSerializer(ModelSerializer):
    """Short view of a contract for lists."""

    campaign = IntegerField(source="collaboration.campaign_id", read_only=True)
    campaign_title = CharField(source="collaboration.campaign.title", read_only=True)
    business = IntegerField(source="business_id", read_only=True)
    business_name = CharField(
        source="collaboration.campaign.business.full_name",
        read_only=True,
    )
    blogger = IntegerField(source="blogger_id", read_only=True)
    blogger_name = CharField(source="collaboration.blogger.full_name", read_only=True)
    status_display = CharField(source="get_status_display", read_only=True)
    items_count = IntegerField(read_only=True)
    items_sum = DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        """Meta class for ContractListSerializer."""

        model = Contract
        fields = (
            "id",
            "collaboration",
            "campaign",
            "campaign_title",
            "business",
            "business_name",
            "blogger",
            "blogger_name",
            "total_amount",
            "deadline",
            "status",
            "status_display",
            "items_count",
            "items_sum",
            "created_at",
        )


class ContractDetailSerializer(ContractListSerializer):
    """Full view of one contract with its items."""

    items = ContractItemSerializer(source="alive_items", many=True, read_only=True)

    class Meta(ContractListSerializer.Meta):
        """Meta class for ContractDetailSerializer."""

        fields = ContractListSerializer.Meta.fields + (
            "items",
            "cancel_reason",
            "cancelled_by",
            "cancelled_at",
            "updated_at",
        )


def validate_deadline_not_in_past(deadline: date) -> date:
    """The deadline cannot be earlier than today."""
    if deadline < timezone.localdate():
        raise ValidationError(_("The deadline cannot be in the past."))
    return deadline


class ContractCreateSerializer(ModelSerializer):
    """The business creates a draft contract for an accepted collaboration."""

    collaboration = PrimaryKeyRelatedField(
        queryset=Collaboration.objects.filter(deleted_at__isnull=True).select_related(
            "campaign"
        ),
    )

    class Meta:
        """Meta class for ContractCreateSerializer."""

        model = Contract
        fields = ("collaboration", "deadline")

    def validate_deadline(self, deadline: date) -> date:
        """The deadline cannot be in the past."""
        return validate_deadline_not_in_past(deadline)

    def validate_collaboration(self, collaboration: Collaboration) -> Collaboration:
        """Own campaign, accepted application and no live contract yet."""
        user: Any = self.context["request"].user
        if collaboration.campaign.business_id != user.id:
            raise ValidationError(
                _("You can create a contract only for your own campaign."),
            )
        if collaboration.status != CollaborationStatus.ACCEPTED:
            raise ValidationError(
                _("A contract can be created only for an accepted application."),
            )
        has_live_contract: bool = (
            Contract.objects.filter(LIVE_CONTRACT_Q)
            .filter(collaboration=collaboration)
            .exists()
        )
        if has_live_contract:
            raise ValidationError(
                _("This application already has a contract."),
            )
        return collaboration


class ContractUpdateSerializer(ModelSerializer):
    """The business changes the deadline while the contract is a draft."""

    class Meta:
        """Meta class for ContractUpdateSerializer."""

        model = Contract
        fields = ("deadline",)

    def validate_deadline(self, deadline: date) -> date:
        """The deadline cannot be in the past."""
        return validate_deadline_not_in_past(deadline)


class ContractCancelSerializer(Serializer):
    """Cancel: the reason is required."""

    reason = CharField(
        max_length=CANCEL_REASON_MAX_LENGTH,
        allow_blank=False,
        trim_whitespace=True,
    )


class ContractFilterSerializer(Serializer):
    """Query params: status, deadline_from, deadline_to, ordering."""

    ORDERING_CHOICES = (
        "deadline",
        "-deadline",
        "total_amount",
        "-total_amount",
        "created_at",
        "-created_at",
    )

    status = ChoiceField(choices=ContractStatus.choices, required=False)
    deadline_from = DateField(required=False)
    deadline_to = DateField(required=False)
    ordering = ChoiceField(choices=ORDERING_CHOICES, required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """The start of the period cannot be later than its end."""
        start: date | None = attrs.get("deadline_from")
        end: date | None = attrs.get("deadline_to")
        if start and end and start > end:
            raise ValidationError(
                _("deadline_from cannot be later than deadline_to."),
            )
        return attrs
