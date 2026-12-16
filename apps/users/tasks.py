"""Celery tasks of the users app."""

# Python modules
from datetime import datetime, timedelta  # 🆕

# Celery
from celery import shared_task

# Django modules
from django.conf import settings
from django.core.mail import send_mail
from django.db.models import QuerySet  # 🆕
from django.utils import timezone, translation  # 🆕 timezone
from django.utils.translation import gettext as _

# Project modules
from apps.users.models import CustomUser
from apps.users.otp import OTP_TIMEOUT, RESET, VERIFY, get_otp

UNVERIFIED_USER_DAYS = 7


def send_code_email(user: CustomUser, purpose: str) -> str:
    code: str | None = get_otp(purpose, user.email)
    if code is None:
        return f"No active code for {user.email}"

    with translation.override(user.preferred_language):
        if purpose == VERIFY:
            subject: str = _("CollabHub: confirm your email")
        else:
            subject = _("CollabHub password reset")
        message: str = _(
            "Hello, %(name)s! Your code : %(code)s. It works %(minutes)s minutes."
        ) % {
            "name": user.full_name,
            "code": code,
            "minutes": OTP_TIMEOUT // 60,
        }
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
        )
    return f"Code ({purpose}) sent to {user.email}"


@shared_task(name="users.send_verification_code")
def send_verification_code(user_id: int) -> str:
    """Send the code that confirms the email after registration."""
    user: CustomUser = CustomUser.objects.get(id=user_id)
    return send_code_email(user, VERIFY)


@shared_task(name="users.send_password_reset_code")
def send_password_reset_code(user_id: int) -> str:
    """Send the code for a new password."""
    user: CustomUser = CustomUser.objects.get(id=user_id)
    return send_code_email(user, RESET)


@shared_task(name="users.cleanup_unverified_users")
def cleanup_unverified_users() -> str:
    """Every night: delete accounts that didn't confirm the email in 7 days."""
    deadline: datetime = timezone.now() - timedelta(days=UNVERIFIED_USER_DAYS)
    old_users: QuerySet[CustomUser] = CustomUser.objects.filter(
        is_email_verified=False,
        is_active=False,
        created_at__lt=deadline,
    )
    deleted_count, _details = old_users.delete()
    return f"Deleted {deleted_count} unverified users"
