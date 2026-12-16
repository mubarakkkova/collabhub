"""Deliverables app: content published under a contract and reviews"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db.models import (
    PROTECT,
    CharField,
    CheckConstraint,
    DateField,
    DateTimeField,
    F,
    ForeignKey,
    PositiveIntegerField,
    PositiveSmallIntegerField,
    Q,
    TextChoices,
    TextField,
    UniqueConstraint,
    URLField,
)
from django.utils.translation import gettext_lazy as _

from apps.abstracts.models import AbstractBaseModel


class Deliverable(AbstractBaseModel):
    """A post / story / video that the blogger published under a contract."""

    class Status(TextChoices):
        SUBMITTED = "submitted", _("Submitted")
        APPROVED = "approved", _("Approved")
        NEEDS_CHANGES = "needs_changes", _("Needs changes")

    STATUS_MAX_LEN = 20

    contract = ForeignKey(
        to="contracts.Contract",
        on_delete=PROTECT,
        related_name="deliverables",
        verbose_name=_("Contract"),
    )
    post_url = URLField(
        verbose_name=_("Post link"),
    )
    published_at = DateTimeField(
        verbose_name=_("Published at"),
    )
    views = PositiveIntegerField(
        default=0,
        verbose_name=_("Views"),
    )
    likes = PositiveIntegerField(
        default=0,
        verbose_name=_("Likes"),
    )
    comments = PositiveIntegerField(
        default=0,
        verbose_name=_("Comments"),
    )
    status = CharField(
        max_length=STATUS_MAX_LEN,
        choices=Status,
        default=Status.SUBMITTED,
        db_index=True,
        verbose_name=_("Status"),
    )
    business_comment = TextField(
        blank=True,
        default="",
        verbose_name=_("Business comment"),
        help_text=_("What the business wants to change"),
    )

    class Meta:
        verbose_name = _("Deliverable")
        verbose_name_plural = _("Deliverables")
        ordering = ("-published_at",)
        constraints = [
            # the same post cannot be submitted twice for one contract
            UniqueConstraint(
                fields=("contract", "post_url"),
                condition=Q(deleted_at__isnull=True),
                name="unique_active_contract_post_url",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.post_url} ({self.get_status_display()})"

    @property
    def engagement(self) -> int:
        """Likes + comments: how actively people reacted to the post"""
        return self.likes + self.comments


class Review(AbstractBaseModel):
    """Feedback that one side of a contract leaves about the other side"""

    RATING_MIN = 1
    RATING_MAX = 5

    contract = ForeignKey(
        to="contracts.Contract",
        on_delete=PROTECT,
        related_name="reviews",
        verbose_name=_("Contract"),
    )
    author = ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=PROTECT,
        related_name="reviews_written",
        verbose_name=_("Author"),
    )
    target = ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=PROTECT,
        related_name="reviews_received",
        verbose_name=_("About whom"),
    )
    rating = PositiveSmallIntegerField(
        validators=[MinValueValidator(RATING_MIN), MaxValueValidator(RATING_MAX)],
        verbose_name=_("Rating"),
    )
    comment = TextField(
        blank=True,
        default="",
        verbose_name=_("Comment"),
    )

    class Meta:
        verbose_name = _("Review")
        verbose_name_plural = _("Reviews")
        ordering = ("-created_at",)
        constraints = [
            # one review from each side per contract
            UniqueConstraint(
                fields=("contract", "author"),
                condition=Q(deleted_at__isnull=True),
                name="unique_active_review_per_contract_author",
            ),
            CheckConstraint(
                condition=Q(rating__gte=1) & Q(rating__lte=5),
                name="review_rating_1_5",
            ),
            CheckConstraint(
                condition=~Q(author=F("target")),
                name="review_author_not_target",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.rating}/5 from {self.author} to {self.target}"

    def clean(self) -> None:
        """Nobody can review themselves"""
        if self.author_id and self.author_id == self.target_id:
            raise ValidationError({"target": _("You cannot review yourself")})


class DeliverableStatsSnapshot(AbstractBaseModel):
    """Statistics of one post on one day, saved by the nightly Celery task."""

    deliverable = ForeignKey(
        to=Deliverable,
        on_delete=PROTECT,
        related_name="snapshots",
        verbose_name=_("Deliverable"),
    )
    date = DateField(
        verbose_name=_("Date"),
    )
    views = PositiveIntegerField(
        default=0,
        verbose_name=_("Views"),
    )
    likes = PositiveIntegerField(
        default=0,
        verbose_name=_("Likes"),
    )
    comments = PositiveIntegerField(
        default=0,
        verbose_name=_("Comments"),
    )

    class Meta:
        verbose_name = _("Stats snapshot")
        verbose_name_plural = _("Stats snapshots")
        ordering = ("deliverable", "date")
        constraints = [
            # one snapshot per post per day
            UniqueConstraint(
                fields=("deliverable", "date"),
                condition=Q(deleted_at__isnull=True),
                name="unique_active_snapshot_per_deliverable_date",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.deliverable_id} on {self.date}: {self.views} views"
