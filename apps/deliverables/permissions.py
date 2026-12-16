"""Permissions of the deliverables app."""

from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.permissions import BasePermission
from rest_framework.request import Request as DRFRequest

from apps.contracts.models import Contract
from apps.users.models import UserRole


def get_contract(obj: Any) -> Contract:
    """The contract of a post, a review, a snapshot or the contract itself."""
    if isinstance(obj, Contract):
        return obj
    if hasattr(obj, "deliverable"):
        return obj.deliverable.contract
    return obj.contract


class IsContractParticipant(BasePermission):
    """Only the blogger or the business of the contract (or an admin)."""

    message = _("You do not take part in this contract.")

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """True if the user is a side of the contract of this object."""
        user: Any = request.user
        contract: Contract = get_contract(obj)
        participants: tuple[int, int] = (
            contract.collaboration.blogger_id,
            contract.collaboration.campaign.business_id,
        )
        return bool(user.is_staff or user.id in participants)


class IsDeliverableBlogger(BasePermission):
    """Only a blogger submits posts; only the blogger of the post changes it."""

    message = _("Only the blogger of this contract can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """True if the user is logged in and is a blogger."""
        user: Any = request.user
        return bool(user.is_authenticated and user.role == UserRole.BLOGGER)

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """True if the post belongs to the contract of this blogger."""
        return obj.contract.collaboration.blogger_id == request.user.id


class IsDeliverableBusiness(BasePermission):
    """Only the business of the contract checks the post."""

    message = _("Only the business of this contract can check posts.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """True if the user is logged in and is a business."""
        user: Any = request.user
        return bool(user.is_authenticated and user.role == UserRole.BUSINESS)

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """True if the post belongs to a campaign of this business."""
        return obj.contract.collaboration.campaign.business_id == request.user.id


class IsReviewAuthor(BasePermission):
    """Only the author changes or deletes a review"""

    message = _("Only the author can change this review.")

    def has_object_permission(self, request: DRFRequest, view: Any, obj: Any) -> bool:
        """True if the user wrote this review."""
        return obj.author_id == request.user.id
