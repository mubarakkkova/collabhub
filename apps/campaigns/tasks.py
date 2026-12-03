"""Background tasks of the campaigns app."""

from celery import shared_task
from django.conf import settings
from django.core.mail import send_mass_mail
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import override

from apps.campaigns.models import Campaign, CampaignStatus
from apps.campaigns.services import invalidate_campaign_cache
from apps.users.models import BloggerProfile


def build_letter(campaign: Campaign) -> tuple[str, str]:
    """Subject and body of the letter, in the language that is active now."""
    subject: str = _("New campaign in your niche: {title}").format(
        title=campaign.title
    )
    body: str = _(
        "{company} is looking for bloggers in {niche} on {platform}.\n"
        "Budget: {budget} KZT. The campaign runs until {end_date}."
    ).format(
        company=campaign.business.full_name,
        niche=campaign.niche.name,
        platform=campaign.get_platform_display(),
        budget=campaign.budget,
        end_date=campaign.end_date,
    )

    return subject, body


@shared_task(name="campaigns.notify_niche_bloggers")
def notify_niche_bloggers(campaign_id: int) -> int:
    """Tell every blogger of this niche that a new campaign is open."""
    campaign: Campaign | None = (
        Campaign.objects.alive()
        .select_related("business", "niche")
        .filter(pk=campaign_id, status=CampaignStatus.ACTIVE)
        .first()
    )

    if campaign is None:
        return 0

    receivers = BloggerProfile.objects.alive().filter(
        niches=campaign.niche,
        price_per_post__lte=campaign.budget,
        user__is_active=True,
    )
    rows = receivers.values_list("user__email", "user__prefered_language")

    messages: list[tuple[str, str, str, list[str]]] = []
    for email, language in rows:
        with override(language or settings.LANGUAGE_CODE):
            subject, body = build_letter(campaign)
        messages.append((subject, body, settings.DEFAULT_FROM_EMAIL, [email]))

    if not messages:
        return 0

    send_mass_mail(tuple(messages))
    return len(messages)


@shared_task(name="campaigns.close_expired_campaigns")
def close_expired_campaigns() -> int:
    """Close every active campaign whose end date has passed."""
    closed: int = (
        Campaign.objects.alive()
        .filter(status=CampaignStatus.ACTIVE, end_date__lt=timezone.now().date())
        .update(status=CampaignStatus.CLOSED, updated_at=timezone.now())
    )

    if closed:
        invalidate_campaign_cache()

    return closed
