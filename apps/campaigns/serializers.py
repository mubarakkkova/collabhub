"""Serializers of the campaigns app."""

from decimal import Decimal
from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.serializers import (
    CharField,
    DecimalField,
    EmailField,
    IntegerField,
    ModelSerializer,
    Serializer,
    ValidationError,
)

from apps.campaigns.models import Campaign
from apps.deliverables.models import Deliverable
from apps.users.models import BloggerProfile


class CampaignListSerializer(ModelSerializer):
    """Short campaign card for lists."""

    business_name = CharField(
        source="business.business_profile.company_name",
        read_only=True,
        default="",
    )
    niche_name = CharField(source="niche.name", read_only=True)

    class Meta:
        model = Campaign
        fields = (
            "id",
            "title",
            "platform",
            "budget",
            "status",
            "start_date",
            "end_date",
            "business_name",
            "niche_name",
            "created_at",
        )


class CampaignDetailSerializer(ModelSerializer):
    """Full campaign card."""

    business_name = CharField(
        source="business.business_profile.company_name",
        read_only=True,
        default="",
    )
    niche_name = CharField(source="niche.name", read_only=True)

    class Meta:
        model = Campaign
        fields = (
            "id",
            "title",
            "description",
            "platform",
            "budget",
            "status",
            "start_date",
            "end_date",
            "business",
            "business_name",
            "niche",
            "niche_name",
            "created_at",
            "updated_at",
        )


class CampaignWriteSerializer(ModelSerializer):
    """Create and edit a campaign."""

    class Meta:
        model = Campaign
        fields = (
            "title",
            "description",
            "niche",
            "platform",
            "budget",
            "start_date",
            "end_date",
        )

    def validate_budget(self, value: Decimal) -> Decimal:
        """Budget must be positive."""
        if value <= 0:
            raise ValidationError(_("Budget must be greater than zero."))
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """End date must not precede start date."""
        start_date = attrs.get(
            "start_date",
            getattr(self.instance, "start_date", None),
        )
        end_date = attrs.get(
            "end_date",
            getattr(self.instance, "end_date", None),
        )
        if start_date and end_date and end_date < start_date:
            raise ValidationError(
                {"end_date": _("End date cannot be earlier than start date.")}
            )
        return attrs


class CampaignStatsSerializer(Serializer):
    """Application counts by status and average offered price."""

    sent = IntegerField()
    accepted = IntegerField()
    rejected = IntegerField()
    total = IntegerField()
    average_offer = DecimalField(max_digits=12, decimal_places=2)


class RecommendedBloggerSerializer(ModelSerializer):
    """Blogger profile annotated with platform followers and average rating."""

    email = EmailField(source="user.email", read_only=True)
    followers = IntegerField(read_only=True)
    average_rating = DecimalField(
        max_digits=3,
        decimal_places=2,
        read_only=True,
        allow_null=True,
    )

    class Meta:
        model = BloggerProfile
        fields = (
            "id",
            "user",
            "email",
            "bio",
            "price_per_post",
            "followers",
            "average_rating",
        )


class TopPostSerializer(ModelSerializer):
    """Short post summary inside campaign analytics."""

    class Meta:
        model = Deliverable
        fields = (
            "id",
            "post_url",
            "views",
            "likes",
            "comments",
            "published_at",
        )


class CampaignAnalyticsSerializer(Serializer):
    """Aggregated reach, spend, engagement rate, CPM and top posts."""

    posts = IntegerField()
    views = IntegerField()
    likes = IntegerField()
    comments = IntegerField()
    spent = DecimalField(max_digits=12, decimal_places=2)
    engagement_rate = DecimalField(max_digits=8, decimal_places=2)
    cpm = DecimalField(max_digits=10, decimal_places=2)
    top_posts = TopPostSerializer(many=True)
