"""Permissions of the users app. Other apps import IsBusiness and IsBlogger."""

# Python modules
from typing import Any

# Django modules
from django.utils.translation import gettext_lazy as _

# Django REST Framework
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.request import Request as DRFRequest

# Project modules
from apps.users.models import SocialAccount, UserRole


class IsBusiness(BasePermission):
    """Allow access only for logged-in users with the business role."""

    message = _("Only a business can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Return True if the user is logged in and is a business."""
        user: Any = request.user
        return bool(user and user.is_authenticated and user.role == UserRole.BUSINESS)


class IsBlogger(BasePermission):
    """Allow access only for logged-in users with the blogger role."""

    message = _("Only a blogger can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Return True if the user is logged in and is a blogger."""
        user: Any = request.user
        return bool(user and user.is_authenticated and user.role == UserRole.BLOGGER)


class IsAccountOwner(BasePermission):
    """Allow access only to your own account."""

    message = _("This is not your account.")

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """Return True if the object is the logged-in user."""
        return obj.id == request.user.id


class IsProfileOwner(BasePermission):
    """Allow access only to your own profile or social account."""

    message = _("This is not your profile.")

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """Return True if the profile (or the account's profile) is yours."""
        if isinstance(obj, SocialAccount):
            return obj.blogger.user_id == request.user.id
        return obj.user_id == request.user.id


class IsAdminOrReadOnly(BasePermission):
    """Everybody may read, only the admin may change."""

    message = _("Only the admin can change this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """GET, HEAD and OPTIONS are open. Other methods need is_staff."""
        if request.method in SAFE_METHODS:
            return True
        return bool(request.user and request.user.is_staff)
