"""Celery tasks of the contracts app."""

from datetime import timedelta
from typing import Any, Callable

from celery import shared_task
from django.conf import settings
from django.core.mail import send_mail
from django.db import OperationalError
from django.db.models import QuerySet
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.contracts.cache import clear_summary, mark_reminded
from apps.contracts.models import Contract, ContractStatus

REMIND_BEFORE_DAYS = 2

CONTRACTS: QuerySet = Contract.objects.alive().select_related(
    "collaboration__campaign__business",
    "collaboration__blogger",
    "cancelled_by",
)


def get_contract(contract_id: int) -> Contract | None:
    """Find a not deleted contract with its campaign, business and blogger."""
    return CONTRACTS.filter(id=contract_id).first()


def other_party(contract: Contract) -> Any | None:
    """Who must hear about the new status: the side that did not change it.

    agreed - the blogger agreed, tell the business.
    in_progress, completed - the business did it, tell the blogger.
    cancelled - tell the side that did not cancel.
    """
    business: Any = contract.collaboration.campaign.business
    blogger: Any = contract.collaboration.blogger
    if contract.status == ContractStatus.AGREED:
        return business
    if contract.status in (ContractStatus.IN_PROGRESS, ContractStatus.COMPLETED):
        return blogger
    if contract.status == ContractStatus.CANCELLED:
        return business if contract.cancelled_by_id == blogger.id else blogger
    return None


def send_in_language(user: Any, build: Callable[[], tuple[str, str]]) -> None:
    """Build the subject and the body in the user's language and send them."""
    language: str = user.preferred_language or settings.LANGUAGE_CODE
    with translation.override(language):
        subject, body = build()
    send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email])


@shared_task(
    name="contracts.notify_contract_status_changed",
    autoretry_for=(OSError,),
    retry_backoff=True,
    max_retries=3,
)
def notify_contract_status_changed(contract_id: int) -> None:
    """Email the other side about the new status in its language."""
    contract: Contract | None = get_contract(contract_id)
    if contract is None:
        return
    recipient: Any | None = other_party(contract)
    if recipient is None:
        return

    def build() -> tuple[str, str]:
        subject: str = _('Contract #%(id)s for "%(title)s": %(status)s') % {
            "id": contract.id,
            "title": contract.collaboration.campaign.title,
            "status": contract.get_status_display(),
        }
        body: str = _(
            "The status of contract #%(id)s has changed to %(status)s. "
            "Deadline: %(deadline)s."
        ) % {
            "id": contract.id,
            "status": contract.get_status_display(),
            "deadline": contract.deadline.isoformat(),
        }
        if contract.status == ContractStatus.CANCELLED:
            body += "\n" + _("Reason: %(reason)s") % {
                "reason": contract.cancel_reason or "-",
            }
        return subject, body

    send_in_language(recipient, build)


@shared_task(
    name="contracts.recalculate_contract_total",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=3,
)
def recalculate_contract_total(contract_id: int) -> str | None:
    """Write the sum of the items into total_amount after the items changed."""
    contract: Contract | None = get_contract(contract_id)
    if contract is None:
        return None
    total: Any = contract.recalculate_total()
    clear_summary(contract.id)
    return str(total)


@shared_task(name="contracts.remind_contract_deadlines")
def remind_contract_deadlines() -> dict[str, int]:
    """Every morning: remind about deadlines of contracts in progress.

    The blogger hears 2 days before the deadline,
    the business hears about every overdue contract.
    """
    today: Any = timezone.localdate()
    day: str = today.isoformat()
    in_progress: QuerySet = CONTRACTS.filter(status=ContractStatus.IN_PROGRESS)
    sent: dict[str, int] = {"soon": 0, "overdue": 0}

    soon: QuerySet = in_progress.filter(
        deadline=today + timedelta(days=REMIND_BEFORE_DAYS),
    )
    for contract in soon:
        if not mark_reminded("soon", contract.id, day):
            continue

        def build_soon(contract: Contract = contract) -> tuple[str, str]:
            subject: str = _("Deadline of contract #%(id)s is in %(days)s days") % {
                "id": contract.id,
                "days": REMIND_BEFORE_DAYS,
            }
            body: str = _(
                'Please submit all posts for "%(title)s" by %(deadline)s.'
            ) % {
                "title": contract.collaboration.campaign.title,
                "deadline": contract.deadline.isoformat(),
            }
            return subject, body

        send_in_language(contract.collaboration.blogger, build_soon)
        sent["soon"] += 1

    overdue: QuerySet = in_progress.filter(deadline__lt=today)
    for contract in overdue:
        if not mark_reminded("overdue", contract.id, day):
            continue

        def build_overdue(contract: Contract = contract) -> tuple[str, str]:
            subject: str = _("Contract #%(id)s is overdue") % {"id": contract.id}
            body: str = _(
                'The deadline of the contract for "%(title)s" was %(deadline)s, '
                "but the contract is still in progress."
            ) % {
                "title": contract.collaboration.campaign.title,
                "deadline": contract.deadline.isoformat(),
            }
            return subject, body

        send_in_language(contract.collaboration.campaign.business, build_overdue)
        sent["overdue"] += 1

    return sent
