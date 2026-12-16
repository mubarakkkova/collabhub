"""API of the contracts app: contracts, their items and status changes."""

from typing import Any, Callable

from django.db import IntegrityError, transaction
from django.db.models import Count, DecimalField, F, Q, QuerySet, Sum
from django.utils import timezone
from django.utils.translation import gettext as _
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.serializers import Serializer
from rest_framework.status import (
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
)
from rest_framework.viewsets import ViewSet

from apps.abstracts.decorators import find_queryset_object_by_query_pk
from apps.abstracts.mixins import DRFResponseMixin
from apps.abstracts.pagination import CustomPageNumberPagination
from apps.abstracts.ratelimit import rate_limit
from apps.contracts.cache import clear_summary, get_summary, set_summary
from apps.contracts.models import Contract, ContractItem, ContractStatus
from apps.contracts.permissions import (
    ContractIsDraft,
    IsContractBlogger,
    IsContractBusiness,
    IsContractParticipant,
)
from apps.contracts.serializers import (
    ContractCancelSerializer,
    ContractCreateSerializer,
    ContractDetailSerializer,
    ContractFilterSerializer,
    ContractItemSerializer,
    ContractItemWriteSerializer,
    ContractListSerializer,
    ContractUpdateSerializer,
)
from apps.contracts.tasks import (
    notify_contract_status_changed,
    recalculate_contract_total,
)
from apps.deliverables.models import Deliverable
from apps.users.permissions import IsBusiness

CREATE_LIMIT_PER_MINUTE = 5
STATUS_LIMIT_PER_MINUTE = 10

ALIVE_ITEM_Q: Q = Q(items__deleted_at__isnull=True)
CONTRACTS: QuerySet = (
    Contract.objects.alive()
    .select_related(
        "collaboration__campaign__business",
        "collaboration__blogger",
        "cancelled_by",
    )
    .annotate(
        items_count=Count("items", filter=ALIVE_ITEM_Q),
        items_sum=Sum(
            F("items__quantity") * F("items__price"),
            filter=ALIVE_ITEM_Q,
            default=0,
            output_field=DecimalField(max_digits=14, decimal_places=2),
        ),
    )
)


def validated(
    serializer_class: type[Serializer],
    request: DRFRequest,
    instance: Any = None,
    **context: Any,
) -> Serializer:
    """Check the request data. A wrong one raises ValidationError -> 400."""
    serializer: Serializer = serializer_class(
        instance=instance,
        data=request.data,
        partial=request.method == "PATCH",
        context={"request": request, **context},
    )
    serializer.is_valid(raise_exception=True)
    return serializer


def bad_request(message: str) -> DRFResponse:
    """Answer 400 with one message."""
    return DRFResponse(data={"detail": message}, status=HTTP_400_BAD_REQUEST)


def post_counts(contract: Contract) -> dict[str, int]:
    """How many posts the contract needs, how many are submitted and approved."""
    required: int = contract.alive_items().aggregate(
        required=Sum("quantity", default=0),
    )["required"]
    counts: dict[str, int] = (
        Deliverable.objects.alive()
        .filter(
            contract=contract,
        )
        .aggregate(
            submitted=Count("id"),
            approved=Count("id", filter=Q(status=Deliverable.Status.APPROVED)),
        )
    )
    return {"required": required, **counts}


def all_posts_approved(contract: Contract) -> bool:
    """Every submitted post is approved and there are enough of them."""
    counts: dict[str, int] = post_counts(contract)
    return (
        counts["submitted"] > 0
        and counts["approved"] == counts["submitted"]
        and counts["approved"] >= counts["required"]
    )


def after_items_changed(contract: Contract) -> None:
    """After the commit: drop the cached summary and recalculate the total.

    The total is recalculated by Celery; the task drops the summary again
    when the new total is saved.
    """
    contract_id: int = contract.id
    transaction.on_commit(lambda: clear_summary(contract_id))
    transaction.on_commit(lambda: recalculate_contract_total.delay(contract_id))


class ContractViewSet(DRFResponseMixin, ViewSet):
    """Contracts between a business and a blogger."""

    pagination_class = CustomPageNumberPagination

    def get_permissions(self) -> list[BasePermission]:
        """Permissions of every method and action."""
        by_action: dict[str, tuple] = {
            "list": (IsAuthenticated,),
            "my": (IsAuthenticated,),
            "create": (IsBusiness,),
            "retrieve": (IsContractParticipant,),
            "summary": (IsContractParticipant,),
            "update": (IsContractBusiness, ContractIsDraft),
            "partial_update": (IsContractBusiness, ContractIsDraft),
            "destroy": (IsContractBusiness, ContractIsDraft),
            "agree": (IsContractBlogger,),
            "start": (IsContractBusiness,),
            "complete": (IsContractBusiness,),
            "cancel": (IsContractParticipant,),
        }
        classes: Any = by_action.get(self.action, self.permission_classes)
        return [permission() for permission in classes]

    def own_contracts(self, user: Any) -> QuerySet:
        """Contracts where the user is the business or the blogger."""
        return CONTRACTS.filter(
            Q(collaboration__blogger=user) | Q(collaboration__campaign__business=user),
        )

    def visible_for(self, user: Any) -> QuerySet:
        """Admin sees all contracts, others see only their own."""
        if user.is_staff:
            return CONTRACTS.all()
        return self.own_contracts(user)

    def filtered_list(self, request: DRFRequest, queryset: QuerySet) -> DRFResponse:
        """Apply ?status= and return one page of the list."""
        filters: ContractFilterSerializer = ContractFilterSerializer(
            data=request.query_params,
        )
        filters.is_valid(raise_exception=True)
        params: dict[str, Any] = filters.validated_data
        if params.get("status"):
            queryset = queryset.filter(status=params["status"])
        if params.get("deadline_from"):
            queryset = queryset.filter(deadline__gte=params["deadline_from"])
        if params.get("deadline_to"):
            queryset = queryset.filter(deadline__lte=params["deadline_to"])
        queryset = queryset.order_by(params.get("ordering") or "-created_at", "-id")
        return self.get_drf_response(
            request=request,
            data=queryset,
            serializer_class=ContractListSerializer,
            many=True,
            paginator=self.pagination_class(),
        )

    def detail_response(self, request: DRFRequest, contract_id: int) -> DRFResponse:
        """Return a fresh contract with its items."""
        return self.get_drf_response(
            request=request,
            data=CONTRACTS.get(pk=contract_id),
            serializer_class=ContractDetailSerializer,
        )

    def move(
        self,
        request: DRFRequest,
        contract: Contract,
        new_status: str,
        extra_check: Callable[[Contract], str | None] | None = None,
        **fields: Any,
    ) -> DRFResponse:
        """Change the status if this transition is allowed.

        The row is locked, so two requests cannot change it at the same time.
        extra_check returns an error message or None.
        """
        with transaction.atomic():
            locked: Contract = (
                Contract.objects.select_for_update()
                .select_related("collaboration__campaign")
                .get(pk=contract.pk)
            )
            if not locked.can_move_to(new_status):
                return bad_request(
                    _("The contract cannot go from '%(old)s' to '%(new)s'.")
                    % {
                        "old": ContractStatus(locked.status).label,
                        "new": ContractStatus(new_status).label,
                    },
                )
            if extra_check is not None:
                error: str | None = extra_check(locked)
                if error:
                    return bad_request(error)

            locked.status = new_status
            for name, value in fields.items():
                setattr(locked, name, value)
            locked.save(update_fields=("status", "updated_at", *fields))
            transaction.on_commit(lambda: clear_summary(locked.id))
            transaction.on_commit(
                lambda: notify_contract_status_changed.delay(locked.id),
            )
        return self.detail_response(request, locked.id)

    # ---------------- CRUD ----------------

    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET contracts: the contracts the user is allowed to see, ?status=."""
        return self.filtered_list(request, self.visible_for(request.user))

    @find_queryset_object_by_query_pk(CONTRACTS, "Contract")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET contracts/<pk>: one contract for its participants."""
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)
        return self.get_drf_response(
            request=request,
            data=contract,
            serializer_class=ContractDetailSerializer,
        )

    @rate_limit(scope="user", limit=CREATE_LIMIT_PER_MINUTE, period="minute")
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST contracts: the business creates a draft for an accepted application.

        The serializer checks that there is no live contract yet. If two
        requests come at the same time, the database constraint stops the
        second one and we answer 400 too, not 500.
        """
        serializer: Serializer = validated(ContractCreateSerializer, request)
        try:
            with transaction.atomic():
                contract: Contract = serializer.save(status=ContractStatus.DRAFT)
        except IntegrityError:
            return bad_request(_("This application already has a contract."))
        return self.get_drf_response(
            request=request,
            data=CONTRACTS.get(pk=contract.pk),
            serializer_class=ContractDetailSerializer,
            status_code=HTTP_201_CREATED,
        )

    @find_queryset_object_by_query_pk(CONTRACTS, "Contract")
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT contracts/<pk>: the business changes the deadline of a draft."""
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)
        validated(ContractUpdateSerializer, request, instance=contract).save()
        clear_summary(contract.id)
        return self.detail_response(request, contract.id)

    def partial_update(
        self,
        request: DRFRequest,
        *args: Any,
        **kwargs: Any,
    ) -> DRFResponse:
        """PATCH contracts/<pk>: the same as PUT, fields are optional."""
        return self.update(request, *args, **kwargs)

    @find_queryset_object_by_query_pk(CONTRACTS, "Contract")
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE contracts/<pk>: soft delete of a draft by its business."""
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)
        contract.delete()
        clear_summary(contract.id)
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    # ---------------- Change of status ----------------

    @action(methods=("POST",), detail=True, url_path="agree")
    @rate_limit(scope="user", limit=STATUS_LIMIT_PER_MINUTE, period="minute")
    @find_queryset_object_by_query_pk(CONTRACTS, "Contract")
    def agree(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST contracts/<pk>/agree: the blogger agrees, draft -> agreed."""
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)
        return self.move(request, contract, ContractStatus.AGREED)

    @action(methods=("POST",), detail=True, url_path="start")
    @rate_limit(scope="user", limit=STATUS_LIMIT_PER_MINUTE, period="minute")
    @find_queryset_object_by_query_pk(CONTRACTS, "Contract")
    def start(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST contracts/<pk>/start: the business starts, agreed -> in_progress."""
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)
        return self.move(request, contract, ContractStatus.IN_PROGRESS)

    @action(methods=("POST",), detail=True, url_path="complete")
    @rate_limit(scope="user", limit=STATUS_LIMIT_PER_MINUTE, period="minute")
    @find_queryset_object_by_query_pk(CONTRACTS, "Contract")
    def complete(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST contracts/<pk>/complete: in_progress -> completed.

        Only when every post of the contract is approved by the business.
        """
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)

        def posts_check(locked: Contract) -> str | None:
            if all_posts_approved(locked):
                return None
            return _("The contract can be completed only when all posts are approved.")

        return self.move(
            request,
            contract,
            ContractStatus.COMPLETED,
            extra_check=posts_check,
        )

    @action(methods=("POST",), detail=True, url_path="cancel")
    @rate_limit(scope="user", limit=STATUS_LIMIT_PER_MINUTE, period="minute")
    @find_queryset_object_by_query_pk(CONTRACTS, "Contract")
    def cancel(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST contracts/<pk>/cancel: any side cancels with a reason.

        Possible from draft, agreed and in_progress, not after completed.
        """
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)
        serializer: Serializer = validated(ContractCancelSerializer, request)
        return self.move(
            request,
            contract,
            ContractStatus.CANCELLED,
            cancel_reason=serializer.validated_data["reason"],
            cancelled_by=request.user,
            cancelled_at=timezone.now(),
        )

    # ---------------- Summary and my ----------------

    @action(methods=("GET",), detail=True, url_path="summary")
    @find_queryset_object_by_query_pk(CONTRACTS, "Contract")
    def summary(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET contracts/<pk>/summary: items, their sum and posts. Cached 10 min.

        The permission is checked before Redis, so the cache never shows
        a contract to a stranger.
        """
        contract: Contract = kwargs["object"]
        self.check_object_permissions(request, contract)

        data: dict[str, Any] | None = get_summary(contract.id)
        if data is None:
            counts: dict[str, int] = post_counts(contract)
            data = {
                "contract": contract.id,
                "status": contract.status,
                "deadline": contract.deadline.isoformat(),
                "items": ContractItemSerializer(
                    contract.alive_items(),
                    many=True,
                ).data,
                "items_total": str(contract.items_total()),
                "posts_required": counts["required"],
                "posts_submitted": counts["submitted"],
                "posts_approved": counts["approved"],
            }
            set_summary(contract.id, data)
        return DRFResponse(data=data)

    @action(methods=("GET",), detail=False, url_path="my")
    def my(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET contracts/my: contracts of the current user, ?status=."""
        return self.filtered_list(request, self.own_contracts(request.user))


class ContractItemViewSet(DRFResponseMixin, ViewSet):
    """Items of one contract: contracts/<contract_pk>/items."""

    def get_permissions(self) -> list[BasePermission]:
        """Participants read, the business changes items of a draft."""
        if self.action in ("list", "retrieve"):
            classes: tuple = (IsContractParticipant,)
        else:
            classes = (IsContractBusiness, ContractIsDraft)
        return [permission() for permission in classes]

    def get_contract(self, request: DRFRequest, contract_pk: int) -> Contract:
        """Find the contract from the URL and check the permissions on it."""
        contract: Contract | None = CONTRACTS.filter(pk=contract_pk).first()
        if contract is None:
            raise NotFound(
                _("Contract with ID %(pk)s was not found.") % {"pk": contract_pk},
            )
        self.check_object_permissions(request, contract)
        return contract

    def get_item(self, contract: Contract, pk: int) -> ContractItem:
        """Find an alive item of this contract."""
        item: ContractItem | None = contract.alive_items().filter(pk=pk).first()
        if item is None:
            raise NotFound(
                _("Contract item with ID %(pk)s was not found.") % {"pk": pk},
            )
        return item

    def list(
        self,
        request: DRFRequest,
        contract_pk: int,
        *args: Any,
        **kwargs: Any,
    ) -> DRFResponse:
        """GET contracts/<contract_pk>/items: all items of the contract."""
        contract: Contract = self.get_contract(request, contract_pk)
        return self.get_drf_response(
            request=request,
            data=contract.alive_items(),
            serializer_class=ContractItemSerializer,
            many=True,
        )

    def retrieve(
        self,
        request: DRFRequest,
        contract_pk: int,
        pk: int,
        *args: Any,
        **kwargs: Any,
    ) -> DRFResponse:
        """GET contracts/<contract_pk>/items/<pk>: one item."""
        contract: Contract = self.get_contract(request, contract_pk)
        return self.get_drf_response(
            request=request,
            data=self.get_item(contract, pk),
            serializer_class=ContractItemSerializer,
        )

    def create(
        self,
        request: DRFRequest,
        contract_pk: int,
        *args: Any,
        **kwargs: Any,
    ) -> DRFResponse:
        """POST contracts/<contract_pk>/items: add an item to a draft."""
        contract: Contract = self.get_contract(request, contract_pk)
        serializer: Serializer = validated(
            ContractItemWriteSerializer,
            request,
            contract=contract,
        )
        try:
            with transaction.atomic():
                item: ContractItem = serializer.save(contract=contract)
                after_items_changed(contract)
        except IntegrityError:
            return bad_request(
                _("This contract already has an item with this content type."),
            )
        return self.get_drf_response(
            request=request,
            data=item,
            serializer_class=ContractItemSerializer,
            status_code=HTTP_201_CREATED,
        )

    def update(
        self,
        request: DRFRequest,
        contract_pk: int,
        pk: int,
        *args: Any,
        **kwargs: Any,
    ) -> DRFResponse:
        """PUT contracts/<contract_pk>/items/<pk>: change an item of a draft."""
        contract: Contract = self.get_contract(request, contract_pk)
        item: ContractItem = self.get_item(contract, pk)
        serializer: Serializer = validated(
            ContractItemWriteSerializer,
            request,
            instance=item,
            contract=contract,
        )
        try:
            with transaction.atomic():
                item = serializer.save()
                after_items_changed(contract)
        except IntegrityError:
            return bad_request(
                _("This contract already has an item with this content type."),
            )
        return self.get_drf_response(
            request=request,
            data=item,
            serializer_class=ContractItemSerializer,
        )

    def partial_update(
        self,
        request: DRFRequest,
        *args: Any,
        **kwargs: Any,
    ) -> DRFResponse:
        """PATCH contracts/<contract_pk>/items/<pk>: the same as PUT."""
        return self.update(request, *args, **kwargs)

    def destroy(
        self,
        request: DRFRequest,
        contract_pk: int,
        pk: int,
        *args: Any,
        **kwargs: Any,
    ) -> DRFResponse:
        """DELETE contracts/<contract_pk>/items/<pk>: soft delete from a draft."""
        contract: Contract = self.get_contract(request, contract_pk)
        item: ContractItem = self.get_item(contract, pk)
        with transaction.atomic():
            item.delete()
            after_items_changed(contract)
        return DRFResponse(status=HTTP_204_NO_CONTENT)
