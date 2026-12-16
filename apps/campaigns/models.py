"""Advertising campaigns that businesses create for bloggers."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import (
    PROTECT,
    CharField,
    CheckConstraint,
    DateField,
    DecimalField,
    F,
    ForeignKey,
    Index,
    Q,
    TextChoices,
    TextField,
    UniqueConstraint,
)
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.abstracts.models import AbstractBaseModel
from apps.users.models import UserRole


class CampaignPlatform(TextChoices):
    """Social platforms a campaign can run on."""

    INSTAGRAM = "instagram", _("Instagram")
    TIKTOK = "tiktok", _("Tiktok")
    YOUTUBE = "youtube", _("Youtube")
    TELEGRAM = "telegram", _("Telegram")


class CampaignStatus(TextChoices):
    """Life cycle of a campaign: draft, then active, then closed."""

    DRAFT = "draft", _("Draft")
    ACTIVE = "active", _("Active")
    CLOSED = "closed", _("Closed")


class Campaign(AbstractBaseModel):
    """One advertising campaign of a business."""

    TITLE_MAX_LENGTH = 200
    PLATFORM_MAX_LENGTH = 20
    STATUS_MAX_LENGTH = 20
    MONEY_MAX_DIGITS = 12
    MONEY_DECIMAL_PLACES = 2

    business = ForeignKey(
        to=settings.AUTH_USER_MODEL,
        on_delete=PROTECT,
        related_name="campaigns",
        limit_choices_to={"role": UserRole.BUSINESS},
        verbose_name=_("business"),
    )
    niche = ForeignKey(
        to="users.Niche",
        on_delete=PROTECT,
        related_name="campaigns",
        verbose_name=_("niche"),
    )
    title = CharField(
        max_length=TITLE_MAX_LENGTH,
        verbose_name=_("title"),
    )
    description = TextField(
        blank=True,
        default="",
        verbose_name=_("description"),
    )
    platform = CharField(
        max_length=PLATFORM_MAX_LENGTH,
        choices=CampaignPlatform,
        db_index=True,
        verbose_name=_("platform"),
    )
    budget = DecimalField(
        max_digits=MONEY_MAX_DIGITS,
        decimal_places=MONEY_DECIMAL_PLACES,
        verbose_name=_("budget"),
        help_text=_("Total budget of the campaign, KZT"),
    )
    start_date = DateField(
        verbose_name=_("start date"),
        help_text=_("First day of the campaign"),
    )
    end_date = DateField(
        verbose_name=_("end date"),
        help_text=_("Last day of the campaign"),
    )
    status = CharField(
        max_length=STATUS_MAX_LENGTH,
        choices=CampaignStatus,
        default=CampaignStatus.DRAFT,
        db_index=True,
        verbose_name=_("status"),
    )

    class Meta:
        """Meta class for Campaign."""

        verbose_name = _("campaign")
        verbose_name_plural = _("campaigns")
        ordering = ("-created_at",)
        constraints = [
            UniqueConstraint(
                fields=("business", "title"),
                condition=Q(deleted_at__isnull=True),
                name="unique_active_campaign_title_per_business",
            ),
            CheckConstraint(
                condition=Q(budget__gte=0),
                name="check_campaign_budget_non_negative",
            ),
            CheckConstraint(
                condition=Q(end_date__gte=F("start_date")),
                name="check_campaign_end_date_after_start_date",
            ),
        ]
        indexes = [
            Index(
                fields=("status", "niche"),
                name="campaign_status_niche_idx",
            ),
            Index(
                fields=("status", "platform"),
                name="campaign_status_platform_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.get_platform_display()})"

    @property
    def is_running(self) -> bool:
        """Campaign is active and today is inside its dates."""
        today = timezone.now().date()
        return (
            self.status == CampaignStatus.ACTIVE
            and self.start_date <= today <= self.end_date
        )

    @property
    def days_left(self) -> int:
        """Days from today to the end date, negative if it is over."""
        return (self.end_date - timezone.now().date()).days

    def activate(self) -> None:
        """Move the campaign from draft to active. Save it."""
        if self.status != CampaignStatus.DRAFT:
            raise ValidationError(
                _("Only a draft campaign can be activated."),
                code="wrong_status",
            )
        if self.end_date < timezone.now().date():
            raise ValidationError(
                _("The end date of the campaign is already in the past."),
                code="expired",
            )
        self.status = CampaignStatus.ACTIVE
        self.save(update_fields=("status", "updated_at"))

    def close(self) -> None:
        """Close the campaign. A closed campaign cannot be closed twice."""
        if self.status == CampaignStatus.CLOSED:
            raise ValidationError(
                _("The campaign is already closed."),
                code="wrong_status",
            )
        self.status = CampaignStatus.CLOSED
        self.save(update_fields=("status", "updated_at"))
