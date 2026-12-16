"""Permissions of the collaborations app."""

from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.request import Request as DRFRequest

from apps.collaborations.models import Collaboration, CollaborationStatus
from apps.users.models import UserRole


def is_participant(user: Any, collaboration: Collaboration) -> bool:
    """Return True if the user is the blogger or the owner of the campaign."""
    return (
        collaboration.blogger_id == user.id
        or collaboration.campaign.business_id == user.id
    )


class IsCollaborationParticipant(BasePermission):
    """Only the blogger, the owner of the campaign or an admin."""

    message = _("You are not a participant of this collaboration.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Any logged-in user can try, the object check decides."""
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(
        self,
        request: DRFRequest,
        view: Any,
        obj: Collaboration,
    ) -> bool:
        """Admin or one of the two sides of the collaboration."""
        return request.user.is_staff or is_participant(request.user, obj)


class IsCollaborationBlogger(BasePermission):
    """Only the blogger who sent this collaboration."""

    message = _("Only the author of the application can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """The user is logged in and is a blogger."""
        user: Any = request.user
        return bool(user and user.is_authenticated and user.role == UserRole.BLOGGER)

    def has_object_permission(
        self,
        request: DRFRequest,
        view: Any,
        obj: Collaboration,
    ) -> bool:
        """The collaboration belongs to this blogger."""
        return obj.blogger_id == request.user.id


class IsCampaignOwnerOfCollaboration(BasePermission):
    """Only the business that owns the campaign of this collaboration."""

    message = _("Only the owner of the campaign can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """The user is logged in and is a business."""
        user: Any = request.user
        return bool(user and user.is_authenticated and user.role == UserRole.BUSINESS)

    def has_object_permission(
        self,
        request: DRFRequest,
        view: Any,
        obj: Collaboration,
    ) -> bool:
        """The campaign of the collaboration belongs to this business."""
        return obj.campaign.business_id == request.user.id


class CollaborationIsPending(BasePermission):
    """A collaboration can change only while it waits for an answer."""

    message = _("Only an application with the status 'sent' can be changed.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Nothing to check before the object is found."""
        return True

    def has_object_permission(
        self,
        request: DRFRequest,
        view: Any,
        obj: Collaboration,
    ) -> bool:
        """The status is still 'sent'."""
        return obj.status == CollaborationStatus.SENT


class IsAdminOrParticipantReadOnly(BasePermission):
    """Participants read the status history, only an admin changes it."""

    message = _("Only an administrator can change the status history.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Reading for logged-in users, writing only for admins."""
        user: Any = request.user
        if request.method in SAFE_METHODS:
            return bool(user and user.is_authenticated)
        return bool(user and user.is_staff)

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """Admin can do everything, a participant can only read."""
        if request.user.is_staff:
            return True
        return request.method in SAFE_METHODS and is_participant(
            request.user,
            obj.collaboration,
        )
