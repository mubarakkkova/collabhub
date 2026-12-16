"""Celery tasks of the deliverables app."""

from typing import Any

from celery import shared_task
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.contracts.models import ContractStatus
from apps.deliverables.models import Deliverable, DeliverableStatsSnapshot


def get_deliverable(deliverable_id: int) -> Deliverable | None:
    """Find a not deleted post with its campaign, business and blogger."""
    return (
        Deliverable.objects.alive()
        .select_related(
            "contract__collaboration__blogger",
            "contract__collaboration__campaign__business",
        )
        .filter(id=deliverable_id)
        .first()
    )


@shared_task(
    name="deliverables.notify_business_post_submitted",
    autoretry_for=(OSError,),
    retry_backoff=True,
    max_retries=3,
)
def notify_business_post_submitted(deliverable_id: int) -> None:
    """Email the business: the blogger submitted a post to check."""
    deliverable: Deliverable | None = get_deliverable(deliverable_id)
    if deliverable is None:
        return
    collaboration: Any = deliverable.contract.collaboration
    business: Any = collaboration.campaign.business
    with translation.override(business.preferred_language):
        subject: str = _('New post for "%(title)s"') % {
            "title": collaboration.campaign.title,
        }
        body: str = _(
            "%(blogger)s submitted a post: %(url)s. Approve it or request changes."
        ) % {
            "blogger": collaboration.blogger.full_name,
            "url": deliverable.post_url,
        }
    send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [business.email])


@shared_task(
    name="deliverables.notify_blogger_post_checked",
    autoretry_for=(OSError,),
    retry_backoff=True,
    max_retries=3,
)
def notify_blogger_post_checked(deliverable_id: int) -> None:
    """Email the blogger: the business approved the post or asked for changes."""
    deliverable: Deliverable | None = get_deliverable(deliverable_id)
    if deliverable is None:
        return
    collaboration: Any = deliverable.contract.collaboration
    blogger: Any = collaboration.blogger
    with translation.override(blogger.preferred_language):
        subject: str = _('Your post for "%(title)s": %(status)s') % {
            "title": collaboration.campaign.title,
            "status": deliverable.get_status_display(),
        }
        body: str = _("Comment: %(comment)s") % {
            "comment": deliverable.business_comment or "-",
        }
    send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [blogger.email])


@shared_task(name="deliverables.snapshot_deliverable_stats")
def snapshot_deliverable_stats() -> int:
    """Every night: save today's numbers of every live post for the growth chart."""
    today: Any = timezone.localdate()
    already_saved: Any = (
        DeliverableStatsSnapshot.objects.alive()
        .filter(date=today)
        .values("deliverable_id")
    )
    posts: list[dict[str, Any]] = list(
        Deliverable.objects.alive()
        .filter(
            contract__deleted_at__isnull=True,
            contract__status__in=(ContractStatus.IN_PROGRESS, ContractStatus.COMPLETED),
        )
        .exclude(id__in=already_saved)
        .values("id", "views", "likes", "comments")
    )
    DeliverableStatsSnapshot.objects.bulk_create(
        [
            DeliverableStatsSnapshot(
                deliverable_id=post["id"],
                date=today,
                views=post["views"],
                likes=post["likes"],
                comments=post["comments"],
            )
            for post in posts
        ],
        ignore_conflicts=True,
    )
    return len(posts)
