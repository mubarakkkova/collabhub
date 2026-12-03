"""Object-level of permissions of the campaign app."""

from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.request import Request as DRFRequest

from apps.campaigns.models import Campaign, CampaignStatus
from apps.users.models import UserRole


class IsCampaignOwner(BasePermission):
    """The Business owner can touch it."""

    message = _("Only the owner of the campaign can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Only a logged-in business can own campaigns."""
        user: Any = request.user
        return bool(user and user.is_authenticated and user.role == UserRole.BUSINESS)

    def has_object_permission(
        self,
        request: DRFRequest,
        view: Any,
        obj: Campaign,
    ) -> bool:
        """Compare the author with user."""
        return obj.business_id == request.user.id


class CampaignIsEditable(BasePermission):
    """A closed campaign is read only."""

    message = _("A closed campaign cannot be changed.")

    def has_object_permission(
        self,
        request: DRFRequest,
        view: Any,
        obj: Campaign,
    ) -> bool:
        """Allow reading always."""
        if request.method in SAFE_METHODS:
            return True
        return obj.status != CampaignStatus.CLOSED


class CanViewCampaign(BasePermission):
    """The owner sees any of their campaigns."""

    message = _("This campaign is not published yet.")

    def has_object_permission(
        self,
        request: DRFRequest,
        view: Any,
        obj: Campaign,
    ) -> bool:
        """Owner sees a draft."""
        if obj.status == CampaignStatus.ACTIVE:
            return True
        return obj.business_id == request.user.id


class IsVerifiedBusiness(BasePermission):
    """Only a business account may create and run campaigns."""

    message = _("Only a business account can work with campaigns.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Check the role before the request reaches any campaign."""
        user: Any = request.user

        return bool(user and user.is_authenticated and user.role == UserRole.BUSINESS)
