"""Serializers of the collaborations app: one serializer for one job."""

from decimal import Decimal
from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.serializers import (
    CharField,
    ChoiceField,
    DecimalField,
    IntegerField,
    ModelSerializer,
    PrimaryKeyRelatedField,
    Serializer,
    ValidationError,
)

from apps.campaigns.models import Campaign, CampaignStatus
from apps.collaborations.models import (
    Collaboration,
    CollaborationStatus,
    CollaborationStatusHistory,
)

COMMENT_MAX_LENGTH = 500
PRICE_MAX_DIGITS = 12
PRICE_DECIMAL_PLACES = 2
ORDERING_CHOICES = ("created_at", "-created_at", "offered_price", "-offered_price")


class CampaignShortSerializer(ModelSerializer):
    """A campaign inside a collaboration: only what the client needs."""

    class Meta:
        """Meta class for CampaignShortSerializer."""

        model = Campaign
        fields = ("id", "title", "platform", "status", "start_date", "end_date")


class StatusHistorySerializer(ModelSerializer):
    """One row of the status history."""

    class Meta:
        """Meta class for StatusHistorySerializer."""

        model = CollaborationStatusHistory
        fields = (
            "id",
            "collaboration",
            "old_status",
            "new_status",
            "comment",
            "created_at",
        )
        read_only_fields = ("id", "created_at")


class CollaborationListSerializer(ModelSerializer):
    """Short view of a collaboration for lists."""

    campaign_title = CharField(source="campaign.title", read_only=True)
    blogger_name = CharField(source="blogger.full_name", read_only=True)
    status_display = CharField(source="get_status_display", read_only=True)
    status_changes = IntegerField(read_only=True)

    class Meta:
        """Meta class for CollaborationListSerializer."""

        model = Collaboration
        fields = (
            "id",
            "campaign",
            "campaign_title",
            "blogger",
            "blogger_name",
            "offered_price",
            "status",
            "status_display",
            "status_changes",
            "created_at",
        )


class CollaborationDetailSerializer(ModelSerializer):
    """Full view of one collaboration with the campaign and the history."""

    campaign = CampaignShortSerializer(read_only=True)
    blogger_name = CharField(source="blogger.full_name", read_only=True)
    status_display = CharField(source="get_status_display", read_only=True)
    history = StatusHistorySerializer(
        source="status_history",
        many=True,
        read_only=True,
    )

    class Meta:
        """Meta class for CollaborationDetailSerializer."""

        model = Collaboration
        fields = (
            "id",
            "campaign",
            "blogger",
            "blogger_name",
            "message",
            "offered_price",
            "status",
            "status_display",
            "history",
            "created_at",
            "updated_at",
        )


class CollaborationCreateSerializer(ModelSerializer):
    """A blogger applies to a campaign. The blogger comes from the token."""

    campaign = PrimaryKeyRelatedField(queryset=Campaign.objects.alive())

    class Meta:
        """Meta class for CollaborationCreateSerializer."""

        model = Collaboration
        fields = ("campaign", "message", "offered_price")

    def validate_campaign(self, campaign: Campaign) -> Campaign:
        """Only an active campaign takes applications."""
        if campaign.status != CampaignStatus.ACTIVE:
            raise ValidationError(_("You can apply only to an active campaign."))
        return campaign

    def validate_offered_price(self, price: Decimal) -> Decimal:
        """The price cannot be below zero."""
        if price < 0:
            raise ValidationError(_("The price cannot be negative."))
        return price

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """One blogger can apply to one campaign only once."""
        blogger: Any = self.context["request"].user
        already_applied: bool = (
            Collaboration.objects.alive()
            .filter(campaign=attrs["campaign"], blogger=blogger)
            .exists()
        )
        if already_applied:
            raise ValidationError(_("You have already applied to this campaign."))
        return attrs


class CollaborationUpdateSerializer(ModelSerializer):
    """The blogger changes the message or the price while status is 'sent'."""

    class Meta:
        """Meta class for CollaborationUpdateSerializer."""

        model = Collaboration
        fields = ("message", "offered_price")

    def validate_offered_price(self, price: Decimal) -> Decimal:
        """The price cannot be below zero."""
        if price < 0:
            raise ValidationError(_("The price cannot be negative."))
        return price


class CollaborationDecisionSerializer(Serializer):
    """Accept or withdraw: the comment is optional."""

    comment = CharField(
        required=False,
        allow_blank=True,
        max_length=COMMENT_MAX_LENGTH,
    )


class CollaborationRejectSerializer(Serializer):
    """Reject: the business must explain why."""

    comment = CharField(max_length=COMMENT_MAX_LENGTH)


class CollaborationFilterSerializer(Serializer):
    """Query params of the lists: ?status=sent&campaign=3&ordering=-offered_price."""

    status = ChoiceField(choices=CollaborationStatus.choices, required=False)
    campaign = IntegerField(required=False, min_value=1)
    min_price = DecimalField(
        required=False,
        min_value=Decimal("0"),
        max_digits=PRICE_MAX_DIGITS,
        decimal_places=PRICE_DECIMAL_PLACES,
    )
    max_price = DecimalField(
        required=False,
        min_value=Decimal("0"),
        max_digits=PRICE_MAX_DIGITS,
        decimal_places=PRICE_DECIMAL_PLACES,
    )
    ordering = ChoiceField(choices=ORDERING_CHOICES, required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """The lowest price cannot be bigger than the highest."""
        low: Decimal | None = attrs.get("min_price")
        high: Decimal | None = attrs.get("max_price")
        if low is not None and high is not None and low > high:
            raise ValidationError(_("min_price cannot be bigger than max_price."))
        return attrs


class StatusHistoryFilterSerializer(Serializer):
    """Query params of the status history: ?collaboration=5&new_status=accepted."""

    collaboration = IntegerField(required=False, min_value=1)
    new_status = ChoiceField(choices=CollaborationStatus.choices, required=False)
