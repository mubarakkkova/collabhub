"""Serializers of the deliverables app: one serializer per endpoint."""

from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.serializers import (
    CharField,
    DateField,
    DecimalField,
    FloatField,
    IntegerField,
    ModelSerializer,
    Serializer,
    ValidationError,
)

from apps.contracts.models import Contract, ContractStatus
from apps.deliverables.models import Deliverable, DeliverableStatsSnapshot, Review


class DeliverableBaseSerializer(ModelSerializer):
    """Parent class: only gives the model to the serializers below."""

    class Meta:
        model = Deliverable
        fields = "__all__"


class DeliverableListSerializer(DeliverableBaseSerializer):
    """Short data of a post for the list."""

    class Meta(DeliverableBaseSerializer.Meta):
        fields = (
            "id",
            "contract",
            "post_url",
            "published_at",
            "status",
            "views",
            "likes",
            "comments",
        )


class DeliverableDetailSerializer(DeliverableBaseSerializer):
    """Full data of one post."""

    engagement = IntegerField(read_only=True)

    class Meta(DeliverableBaseSerializer.Meta):
        fields = (
            "id",
            "contract",
            "post_url",
            "published_at",
            "status",
            "views",
            "likes",
            "comments",
            "engagement",
            "business_comment",
            "created_at",
            "updated_at",
        )


class DeliverableCreateSerializer(DeliverableBaseSerializer):
    """The blogger submits a post under their contract."""

    class Meta(DeliverableBaseSerializer.Meta):
        fields = ("contract", "post_url", "published_at", "views", "likes", "comments")

    def validate_contract(self, contract: Contract) -> Contract:
        """Only the blogger of this contract, only while it is in progress."""
        user: Any = self.context["request"].user
        if contract.deleted_at is not None:
            raise ValidationError(_("This contract was deleted."))
        if contract.collaboration.blogger_id != user.id:
            raise ValidationError(_("This is not your contract."))
        if contract.status != ContractStatus.IN_PROGRESS:
            raise ValidationError(
                _("Posts can be submitted only to a contract in progress.")
            )
        return contract

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """The same link cannot be submitted twice for one contract."""
        exists: bool = (
            Deliverable.objects.alive()
            .filter(contract=attrs["contract"], post_url=attrs["post_url"])
            .exists()
        )
        if exists:
            raise ValidationError({"post_url": _("This post is already submitted.")})
        return attrs


class DeliverableUpdateSerializer(DeliverableBaseSerializer):
    """The blogger fixes the link or updates the numbers of the post."""

    class Meta(DeliverableBaseSerializer.Meta):
        fields = ("post_url", "published_at", "views", "likes", "comments")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """An approved post cannot be changed; the link must stay unique."""
        deliverable: Deliverable = self.instance
        if deliverable.contract.status != ContractStatus.IN_PROGRESS:
            raise ValidationError(
                _("Posts can be changed only while the contract is in progress.")
            )
        if deliverable.status == Deliverable.Status.APPROVED:
            raise ValidationError(_("An approved post cannot be changed."))

        post_url: str | None = attrs.get("post_url")
        if post_url:
            exists: bool = (
                Deliverable.objects.alive()
                .filter(contract=deliverable.contract, post_url=post_url)
                .exclude(id=deliverable.id)
                .exists()
            )
            if exists:
                raise ValidationError(
                    {"post_url": _("This post is already submitted.")}
                )
        return attrs


class DeliverableApproveSerializer(Serializer):
    """The business approves a post. The comment is not required."""

    comment = CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Only a submitted post of a contract in progress can be checked."""
        if self.instance.contract.status != ContractStatus.IN_PROGRESS:
            raise ValidationError(
                _("Posts can be changed only while the contract is in progress.")
            )
        if self.instance.status != Deliverable.Status.SUBMITTED:
            raise ValidationError(_("Only a submitted post can be checked."))
        return attrs


class DeliverableRequestChangeSerializer(DeliverableApproveSerializer):
    """The business sends a post back. The comment is required."""

    comment = CharField(required=True, allow_blank=False)


class DeliverableGrowthSerializer(Serializer):
    """One day of the growth chart."""

    date = DateField()
    views = IntegerField()
    likes = IntegerField()
    comments = IntegerField()
    views_gain = IntegerField(allow_null=True)
    likes_gain = IntegerField(allow_null=True)


class ReviewBaseSerializer(ModelSerializer):
    """Parent class: only gives the model to the serializers below."""

    class Meta:
        model = Review
        fields = "__all__"


class ReviewListSerializer(ReviewBaseSerializer):
    """Data of a review for the list and for one review."""

    class Meta(ReviewBaseSerializer.Meta):
        fields = (
            "id",
            "contract",
            "author",
            "target",
            "rating",
            "comment",
            "created_at",
        )


class ReviewCreateSerializer(ReviewBaseSerializer):
    """One side of a completed contract reviews the other side."""

    class Meta(ReviewBaseSerializer.Meta):
        fields = ("contract", "rating", "comment")

    def validate_contract(self, contract: Contract) -> Contract:
        """Only a participant, only after the contract is completed."""
        user: Any = self.context["request"].user
        blogger_id: int = contract.collaboration.blogger_id
        business_id: int = contract.collaboration.campaign.business_id
        if contract.deleted_at is not None:
            raise ValidationError(_("This contract was deleted."))
        if user.id not in (blogger_id, business_id):
            raise ValidationError(_("This is not your contract."))
        if contract.status != ContractStatus.COMPLETED:
            raise ValidationError(
                _("A review can be left only after the contract is completed.")
            )
        return contract

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """One review from each side; the target is the other side."""
        user: Any = self.context["request"].user
        contract: Contract = attrs["contract"]

        exists: bool = (
            Review.objects.alive().filter(contract=contract, author=user).exists()
        )
        if exists:
            raise ValidationError(_("You have already reviewed this contract."))

        attrs["author"] = user
        if user.id == contract.collaboration.blogger_id:
            attrs["target"] = contract.collaboration.campaign.business
        else:
            attrs["target"] = contract.collaboration.blogger
        return attrs


class ReviewUpdateSerializer(ReviewBaseSerializer):
    """The author changes the rating or the text."""

    class Meta(ReviewBaseSerializer.Meta):
        fields = ("rating", "comment")


class SnapshotSerializer(ModelSerializer):
    """Statistics of one post on one day: for reading and for the admin."""

    class Meta:
        model = DeliverableStatsSnapshot
        fields = ("id", "deliverable", "date", "views", "likes", "comments")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Only one snapshot of a post per day."""
        deliverable: Deliverable = attrs.get(
            "deliverable", getattr(self.instance, "deliverable", None)
        )
        date: Any = attrs.get("date", getattr(self.instance, "date", None))
        same_day = DeliverableStatsSnapshot.objects.alive().filter(
            deliverable=deliverable, date=date
        )
        if self.instance is not None:
            same_day = same_day.exclude(id=self.instance.id)
        if same_day.exists():
            raise ValidationError(_("This post already has a snapshot for this day."))
        return attrs


# Analytics


class PostTotalsSerializer(Serializer):
    """Numbers of posts: the same part of both analytics answers."""

    posts_total = IntegerField()
    posts_approved = IntegerField()
    posts_submitted = IntegerField()
    posts_needs_changes = IntegerField()
    views = IntegerField()
    likes = IntegerField()
    comments = IntegerField()
    engagement_rate = FloatField()


class ContractAnalyticsSerializer(PostTotalsSerializer):
    """GET /analytics/contracts/<pk>."""

    contract = IntegerField()
    status = CharField()
    total_amount = DecimalField(max_digits=12, decimal_places=2)
    cpm = DecimalField(max_digits=12, decimal_places=2, allow_null=True)


class BloggerAnalyticsSerializer(PostTotalsSerializer):
    """GET /analytics/bloggers/<pk>."""

    blogger = IntegerField()
    full_name = CharField()
    average_rating = FloatField(allow_null=True)
    reviews_count = IntegerField()
    contracts_completed = IntegerField()
