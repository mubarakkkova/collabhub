"""Serializers of the collaborations app: one serializer for one job."""

from decimal import Decimal
from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.serializers import (
    CharField,
    ChoiceField,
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


class CollaborationListSerializer(ModelSerializer):
    """Short view of a collaboration for lists."""

    campaign_title = CharField(source="campaign.title", read_only=True)
    blogger_name = CharField(source="blogger.full_name", read_only=True)
    status_display = CharField(source="get_status_display", read_only=True)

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
            "created_at",
        )


class CollaborationDetailSerializer(CollaborationListSerializer):
    """Full view of one collaboration."""

    class Meta(CollaborationListSerializer.Meta):
        """Meta class for CollaborationDetailSerializer."""

        fields = CollaborationListSerializer.Meta.fields + (
            "message",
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
    """Query params of the lists: ?status=sent&campaign=3."""

    status = ChoiceField(choices=CollaborationStatus.choices, required=False)
    campaign = IntegerField(required=False, min_value=1)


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
