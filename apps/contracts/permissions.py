"""Permissions of the contracts app.

The object can be a Contract or a ContractItem: for an item the check
is done on its contract (obj.contract).
"""

from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.permissions import BasePermission
from rest_framework.request import Request as DRFRequest

from apps.contracts.models import Contract, ContractItem, ContractStatus
from apps.users.models import UserRole


def get_contract(obj: Contract | ContractItem) -> Contract:
    """Return the contract itself or the contract of an item."""
    if isinstance(obj, ContractItem):
        return obj.contract
    return obj


def is_logged_in(request: DRFRequest) -> bool:
    """The user is logged in."""
    return bool(request.user and request.user.is_authenticated)


class IsContractParticipant(BasePermission):
    """Only the business, the blogger of the contract or an admin."""

    message = _("You are not a participant of this contract.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Any logged-in user can try, the object check decides."""
        return is_logged_in(request)

    def has_object_permission(
        self,
        request: DRFRequest,
        view: Any,
        obj: Contract | ContractItem,
    ) -> bool:
        """Admin or one of the two sides of the contract."""
        return request.user.is_staff or get_contract(obj).is_participant(
            request.user,
        )


class IsContractBusiness(BasePermission):
    """Only the business that owns the campaign of the contract."""

    message = _("Only the business of this contract can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """The user is logged in and is a business."""
        return is_logged_in(request) and request.user.role == UserRole.BUSINESS

    def has_object_permission(
        self,
        request: DRFRequest,
        view: Any,
        obj: Contract | ContractItem,
    ) -> bool:
        """The contract belongs to this business."""
        return get_contract(obj).business_id == request.user.id


class IsContractBlogger(BasePermission):
    """Only the blogger of the contract."""

    message = _("Only the blogger of this contract can do this.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """The user is logged in and is a blogger."""
        return is_logged_in(request) and request.user.role == UserRole.BLOGGER

    def has_object_permission(
        self,
        request: DRFRequest,
        view: Any,
        obj: Contract | ContractItem,
    ) -> bool:
        """The contract belongs to this blogger."""
        return get_contract(obj).blogger_id == request.user.id


class ContractIsDraft(BasePermission):
    """A contract and its items can change only while the contract is a draft."""

    message = _("Only a contract with the status 'draft' can be changed.")

    def has_permission(self, request: DRFRequest, view: Any) -> bool:
        """Nothing to check before the object is found."""
        return True

    def has_object_permission(
        self,
        request: DRFRequest,
        view: Any,
        obj: Contract | ContractItem,
    ) -> bool:
        """The status of the contract is still 'draft'."""
        return get_contract(obj).status == ContractStatus.DRAFT
