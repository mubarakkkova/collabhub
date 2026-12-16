"""Celery tasks of the collaborations app."""

from datetime import timedelta
from typing import Any

from celery import shared_task
from django.apps import apps
from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.campaigns.models import CampaignStatus
from apps.collaborations.cache import history_key
from apps.collaborations.models import (
    Collaboration,
    CollaborationStatus,
    CollaborationStatusHistory,
)

STALE_AFTER_DAYS = 7


def get_collaboration(collaboration_id: int) -> Collaboration | None:
    """Find a not deleted collaboration with its campaign, business and blogger."""
    return (
        Collaboration.objects.alive()
        .select_related("campaign", "campaign__business", "blogger")
        .filter(id=collaboration_id)
        .first()
    )


@shared_task(
    name="collaborations.notify_business_new_collaboration",
    autoretry_for=(OSError,),
    retry_backoff=True,
    max_retries=3,
)
def notify_business_new_collaboration(collaboration_id: int) -> None:
    """Email the owner of the campaign about a new application."""
    collaboration: Collaboration | None = get_collaboration(collaboration_id)
    if collaboration is None:
        return
    business: Any = collaboration.campaign.business
    with translation.override(business.preferred_language):
        subject: str = _('New application to "%(title)s"') % {
            "title": collaboration.campaign.title,
        }
        body: str = _(
            "%(blogger)s applied to your campaign with the price %(price)s KZT."
        ) % {
            "blogger": collaboration.blogger.full_name,
            "price": collaboration.offered_price,
        }
    send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [business.email])


@shared_task(
    name="collaborations.notify_blogger_status_changed",
    autoretry_for=(OSError,),
    retry_backoff=True,
    max_retries=3,
)
def notify_blogger_status_changed(collaboration_id: int) -> None:
    """Email the blogger about the new status in the blogger's language."""
    collaboration: Collaboration | None = get_collaboration(collaboration_id)
    if collaboration is None:
        return
    blogger: Any = collaboration.blogger
    last_change: CollaborationStatusHistory | None = (
        collaboration.status_history.filter(deleted_at__isnull=True)
        .order_by("-created_at")
        .first()
    )
    comment: str = last_change.comment if last_change and last_change.comment else "-"
    with translation.override(blogger.preferred_language):
        subject: str = _('Your application to "%(title)s": %(status)s') % {
            "title": collaboration.campaign.title,
            "status": collaboration.get_status_display(),
        }
        body: str = _("Comment: %(comment)s") % {"comment": comment}
    send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [blogger.email])


@shared_task(name="collaborations.create_contract_draft")
def create_contract_draft(collaboration_id: int) -> int | None:
    """After accept: create a draft contract. Run twice, it creates only one."""
    collaboration: Collaboration | None = get_collaboration(collaboration_id)
    if collaboration is None or collaboration.status != CollaborationStatus.ACCEPTED:
        return None

    contract_model: Any = apps.get_model("contracts", "Contract")
    existing: Any = contract_model.objects.filter(
        collaboration=collaboration,
        deleted_at__isnull=True,
    ).first()
    if existing is not None:
        return existing.id

    contract: Any = contract_model.objects.create(
        collaboration=collaboration,
        total_amount=collaboration.offered_price,
        deadline=collaboration.campaign.end_date,
    )
    return contract.id


@shared_task(name="collaborations.expire_stale_collaborations")
def expire_stale_collaborations() -> int:
    """Every night: 'sent' applications without an answer become 'expired'."""
    now: Any = timezone.now()
    week_ago: Any = now - timedelta(days=STALE_AFTER_DAYS)
    today: Any = timezone.localdate()

    stale_ids: list[int] = list(
        Collaboration.objects.alive()
        .filter(status=CollaborationStatus.SENT)
        .filter(
            Q(created_at__lt=week_ago)
            | Q(campaign__status=CampaignStatus.CLOSED)
            | Q(campaign__end_date__lt=today)
        )
        .values_list("id", flat=True)
    )
    if not stale_ids:
        return 0

    with transaction.atomic():
        CollaborationStatusHistory.objects.bulk_create(
            [
                CollaborationStatusHistory(
                    collaboration_id=collaboration_id,
                    old_status=CollaborationStatus.SENT,
                    new_status=CollaborationStatus.EXPIRED,
                    comment="Expired automatically",
                )
                for collaboration_id in stale_ids
            ]
        )
        Collaboration.objects.filter(id__in=stale_ids).update(
            status=CollaborationStatus.EXPIRED,
            updated_at=now,
        )

    cache.delete_many([history_key(collaboration_id) for collaboration_id in stale_ids])
    for collaboration_id in stale_ids:
        notify_blogger_status_changed.delay(collaboration_id)
    return len(stale_ids)
