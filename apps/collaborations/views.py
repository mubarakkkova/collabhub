"""API of the collaborations app: applications of bloggers to campaigns."""

from typing import Any

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Prefetch, Q, QuerySet
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAdminUser
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.serializers import IntegerField
from rest_framework.status import (
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_403_FORBIDDEN,
)
from rest_framework.viewsets import ViewSet

from apps.abstracts.decorators import (
    find_queryset_object_by_query_pk,
    validate_serializer_data,
)
from apps.abstracts.mixins import DRFResponseMixin
from apps.abstracts.pagination import CustomPageNumberPagination
from apps.abstracts.ratelimit import rate_limit
from apps.collaborations.cache import (
    HISTORY_TIMEOUT,
    add_incoming,
    clear_history,
    get_incoming_count,
    history_key,
    reset_incoming,
)
from apps.collaborations.models import (
    Collaboration,
    CollaborationStatus,
    CollaborationStatusHistory,
)
from apps.collaborations.permissions import (
    CollaborationIsPending,
    IsAdminOrParticipantReadOnly,
    IsCampaignOwnerOfCollaboration,
    IsCollaborationBlogger,
    IsCollaborationParticipant,
)
from apps.collaborations.serializers import (
    CollaborationCreateSerializer,
    CollaborationDecisionSerializer,
    CollaborationDetailSerializer,
    CollaborationFilterSerializer,
    CollaborationListSerializer,
    CollaborationRejectSerializer,
    CollaborationUpdateSerializer,
    StatusHistoryFilterSerializer,
    StatusHistorySerializer,
)
from apps.collaborations.tasks import (
    create_contract_draft,
    notify_blogger_status_changed,
    notify_business_new_collaboration,
)
from apps.users.permissions import IsBlogger, IsBusiness

COLLABORATION_NAME = gettext_lazy("Collaboration")
HISTORY_NAME = gettext_lazy("Status history")

ALIVE_HISTORY: QuerySet = CollaborationStatusHistory.objects.alive().order_by(
    "created_at",
)
COLLABORATIONS: QuerySet = Collaboration.objects.alive().select_related(
    "campaign",
    "blogger",
)
COLLABORATION_DETAILS: QuerySet = COLLABORATIONS.prefetch_related(
    Prefetch("status_history", queryset=ALIVE_HISTORY),
)
HISTORY: QuerySet = CollaborationStatusHistory.objects.alive().select_related(
    "collaboration__campaign",
)


def with_status_changes(queryset: QuerySet) -> QuerySet:
    """Add status_changes: how many history rows each collaboration has."""
    return queryset.annotate(
        status_changes=Count(
            "status_history",
            filter=Q(status_history__deleted_at__isnull=True),
        ),
    )


def apply_filters(queryset: QuerySet, filters: dict[str, Any]) -> QuerySet:
    """Filter and sort a list by the checked query params."""
    if filters.get("status"):
        queryset = queryset.filter(status=filters["status"])
    if filters.get("campaign"):
        queryset = queryset.filter(campaign_id=filters["campaign"])
    if filters.get("min_price") is not None:
        queryset = queryset.filter(offered_price__gte=filters["min_price"])
    if filters.get("max_price") is not None:
        queryset = queryset.filter(offered_price__lte=filters["max_price"])
    return queryset.order_by(filters.get("ordering") or "-created_at")


class CollaborationViewSet(DRFResponseMixin, ViewSet):
    """Applications of bloggers to campaigns."""

    queryset = COLLABORATIONS
    pagination_class = CustomPageNumberPagination

    def get_permissions(self) -> list[BasePermission]:
        """Permissions of the standard methods. Actions set their own."""
        by_action: dict[str, tuple] = {
            "create": (IsBlogger,),
            "retrieve": (IsCollaborationParticipant,),
            "update": (IsCollaborationBlogger, CollaborationIsPending),
            "partial_update": (IsCollaborationBlogger, CollaborationIsPending),
            "destroy": (IsCollaborationBlogger | IsAdminUser,),
        }
        classes: Any = by_action.get(self.action, self.permission_classes)
        return [permission() for permission in classes]

    def visible_for(self, user: Any) -> QuerySet:
        """Admin sees all, a blogger sees own, a business sees its campaigns."""
        if user.is_staff:
            return COLLABORATIONS.all()
        return COLLABORATIONS.filter(Q(blogger=user) | Q(campaign__business=user))

    def list_response(self, request: DRFRequest, queryset: QuerySet) -> DRFResponse:
        """One page of a list with the number of status changes."""
        return self.get_drf_response(
            request=request,
            data=with_status_changes(queryset),
            serializer_class=CollaborationListSerializer,
            many=True,
            paginator=self.pagination_class(),
        )

    def detail_response(
        self,
        request: DRFRequest,
        collaboration_id: int,
        status_code: int | None = None,
    ) -> DRFResponse:
        """Read the collaboration again with its history and return it."""
        collaboration: Collaboration = COLLABORATION_DETAILS.get(pk=collaboration_id)
        if status_code is None:
            return self.get_drf_response(
                request=request,
                data=collaboration,
                serializer_class=CollaborationDetailSerializer,
            )
        return self.get_drf_response(
            request=request,
            data=collaboration,
            serializer_class=CollaborationDetailSerializer,
            status_code=status_code,
        )

    def change_status(
        self,
        collaboration: Collaboration,
        status: str,
        comment: str,
    ) -> None:
        """Save the new status; save() writes the history row with the comment."""
        collaboration.status = status
        collaboration.status_comment = comment
        collaboration.save(update_fields=("status", "updated_at"))
        clear_history(collaboration.id)

    # ---------------- CRUD ----------------

    @extend_schema(
        operation_id="collaborations_list",
        parameters=[CollaborationFilterSerializer],
        responses=CollaborationListSerializer(many=True),
    )
    @validate_serializer_data(CollaborationFilterSerializer)
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET collaborations: the list the user is allowed to see."""
        queryset: QuerySet = apply_filters(
            self.visible_for(request.user),
            kwargs["validated_data"],
        )
        return self.list_response(request, queryset)

    @extend_schema(responses=CollaborationDetailSerializer)
    @find_queryset_object_by_query_pk(COLLABORATION_DETAILS, COLLABORATION_NAME)
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET collaborations/<pk>: one collaboration for its participants."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        return self.get_drf_response(
            request=request,
            data=collaboration,
            serializer_class=CollaborationDetailSerializer,
        )

    @extend_schema(
        request=CollaborationCreateSerializer,
        responses={201: CollaborationDetailSerializer},
    )
    @rate_limit(scope="user", limit=10, period="minute")
    @validate_serializer_data(CollaborationCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST collaborations: a blogger applies to an active campaign."""
        with transaction.atomic():
            collaboration: Collaboration = kwargs["serializer"].save(
                blogger=request.user,
            )
            transaction.on_commit(
                lambda: notify_business_new_collaboration.delay(collaboration.id)
            )
        add_incoming(collaboration.campaign.business_id)
        return self.detail_response(request, collaboration.id, HTTP_201_CREATED)

    @extend_schema(
        request=CollaborationUpdateSerializer,
        responses=CollaborationDetailSerializer,
    )
    @find_queryset_object_by_query_pk(COLLABORATIONS, COLLABORATION_NAME)
    @validate_serializer_data(CollaborationUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT collaborations/<pk>: the blogger changes message and price."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        kwargs["serializer"].save()
        return self.detail_response(request, collaboration.id)

    @extend_schema(
        request=CollaborationUpdateSerializer,
        responses=CollaborationDetailSerializer,
    )
    def partial_update(
        self,
        request: DRFRequest,
        *args: Any,
        **kwargs: Any,
    ) -> DRFResponse:
        """PATCH collaborations/<pk>: the same as PUT, fields are optional."""
        return self.update(request, *args, **kwargs)

    @extend_schema(responses={204: None})
    @find_queryset_object_by_query_pk(COLLABORATIONS, COLLABORATION_NAME)
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE collaborations/<pk>: soft delete by the blogger or an admin."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        is_pending: bool = collaboration.status == CollaborationStatus.SENT
        if not request.user.is_staff and not is_pending:
            return DRFResponse(
                data={
                    "detail": _(
                        "You can delete only an application with status 'sent'."
                    )
                },
                status=HTTP_403_FORBIDDEN,
            )
        collaboration.delete()
        clear_history(collaboration.id)
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    # ---------------- Change of status ----------------

    @extend_schema(
        request=CollaborationDecisionSerializer,
        responses=CollaborationDetailSerializer,
    )
    @action(
        methods=("POST",),
        detail=True,
        url_path="accept",
        permission_classes=(IsCampaignOwnerOfCollaboration, CollaborationIsPending),
    )
    @rate_limit(scope="user", limit=20, period="minute")
    @find_queryset_object_by_query_pk(COLLABORATIONS, COLLABORATION_NAME)
    @validate_serializer_data(CollaborationDecisionSerializer)
    def accept(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST collaborations/<pk>/accept: the owner of the campaign accepts."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        with transaction.atomic():
            self.change_status(
                collaboration,
                CollaborationStatus.ACCEPTED,
                kwargs["validated_data"].get("comment", ""),
            )
            transaction.on_commit(lambda: create_contract_draft.delay(collaboration.id))
            transaction.on_commit(
                lambda: notify_blogger_status_changed.delay(collaboration.id)
            )
        return self.detail_response(request, collaboration.id)

    @extend_schema(
        request=CollaborationRejectSerializer,
        responses=CollaborationDetailSerializer,
    )
    @action(
        methods=("POST",),
        detail=True,
        url_path="reject",
        permission_classes=(IsCampaignOwnerOfCollaboration, CollaborationIsPending),
    )
    @rate_limit(scope="user", limit=20, period="minute")
    @find_queryset_object_by_query_pk(COLLABORATIONS, COLLABORATION_NAME)
    @validate_serializer_data(CollaborationRejectSerializer)
    def reject(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST collaborations/<pk>/reject: the owner rejects with a reason."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        with transaction.atomic():
            self.change_status(
                collaboration,
                CollaborationStatus.REJECTED,
                kwargs["validated_data"]["comment"],
            )
            transaction.on_commit(
                lambda: notify_blogger_status_changed.delay(collaboration.id)
            )
        return self.detail_response(request, collaboration.id)

    @extend_schema(
        request=CollaborationDecisionSerializer,
        responses=CollaborationDetailSerializer,
    )
    @action(
        methods=("POST",),
        detail=True,
        url_path="withdraw",
        permission_classes=(IsCollaborationBlogger, CollaborationIsPending),
    )
    @rate_limit(scope="user", limit=20, period="minute")
    @find_queryset_object_by_query_pk(COLLABORATIONS, COLLABORATION_NAME)
    @validate_serializer_data(CollaborationDecisionSerializer)
    def withdraw(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST collaborations/<pk>/withdraw: the blogger takes it back."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)
        with transaction.atomic():
            self.change_status(
                collaboration,
                CollaborationStatus.WITHDRAWN,
                kwargs["validated_data"].get("comment", ""),
            )
        return self.detail_response(request, collaboration.id)

    # ---------------- Lists for one side ----------------

    @extend_schema(
        parameters=[CollaborationFilterSerializer],
        responses=CollaborationListSerializer(many=True),
    )
    @action(
        methods=("GET",),
        detail=False,
        url_path="my",
        permission_classes=(IsBlogger,),
    )
    @validate_serializer_data(CollaborationFilterSerializer)
    def my(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET collaborations/my: applications of the current blogger."""
        queryset: QuerySet = apply_filters(
            COLLABORATIONS.filter(blogger=request.user),
            kwargs["validated_data"],
        )
        return self.list_response(request, queryset)

    @extend_schema(
        parameters=[CollaborationFilterSerializer],
        responses=CollaborationListSerializer(many=True),
    )
    @action(
        methods=("GET",),
        detail=False,
        url_path="incoming",
        permission_classes=(IsBusiness,),
    )
    @validate_serializer_data(CollaborationFilterSerializer)
    def incoming(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET collaborations/incoming: applications to all my campaigns."""
        queryset: QuerySet = apply_filters(
            COLLABORATIONS.filter(campaign__business=request.user),
            kwargs["validated_data"],
        )
        reset_incoming(request.user.id)
        return self.list_response(request, queryset)

    @extend_schema(
        responses=inline_serializer(
            name="IncomingCount",
            fields={"count": IntegerField()},
        ),
    )
    @action(
        methods=("GET",),
        detail=False,
        url_path="incoming-count",
        permission_classes=(IsBusiness,),
    )
    @rate_limit(scope="user_or_ip", limit=30, period="minute")
    def incoming_count(
        self,
        request: DRFRequest,
        *args: Any,
        **kwargs: Any,
    ) -> DRFResponse:
        """GET collaborations/incoming-count: new applications, from Redis."""
        return DRFResponse(data={"count": get_incoming_count(request.user.id)})

    @extend_schema(responses=StatusHistorySerializer(many=True))
    @action(
        methods=("GET",),
        detail=True,
        url_path="history",
        permission_classes=(IsCollaborationParticipant,),
    )
    @rate_limit(scope="ip", limit=60, period="minute")
    @find_queryset_object_by_query_pk(COLLABORATIONS, COLLABORATION_NAME)
    def history(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET collaborations/<pk>/history: status history, cached in Redis."""
        collaboration: Collaboration = kwargs["object"]
        self.check_object_permissions(request, collaboration)

        key: str = history_key(collaboration.id)
        data: Any = cache.get(key)
        if data is None:
            rows: QuerySet = ALIVE_HISTORY.filter(collaboration=collaboration)
            data = StatusHistorySerializer(rows, many=True).data
            cache.set(key, data, HISTORY_TIMEOUT)
        return DRFResponse(data=data)


class StatusHistoryViewSet(DRFResponseMixin, ViewSet):
    """CRUD of the status history: participants read, only an admin writes."""

    queryset = HISTORY
    permission_classes = (IsAdminOrParticipantReadOnly,)
    pagination_class = CustomPageNumberPagination

    @extend_schema(
        operation_id="collaborations_status_history_list",
        parameters=[StatusHistoryFilterSerializer],
        responses=StatusHistorySerializer(many=True),
    )
    @validate_serializer_data(StatusHistoryFilterSerializer)
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET status-history: rows of my collaborations, ?collaboration=."""
        queryset: QuerySet = HISTORY.all()
        user: Any = request.user
        if not user.is_staff:
            queryset = queryset.filter(
                Q(collaboration__blogger=user)
                | Q(collaboration__campaign__business=user)
            )
        filters: dict[str, Any] = kwargs["validated_data"]
        if filters.get("collaboration"):
            queryset = queryset.filter(collaboration_id=filters["collaboration"])
        if filters.get("new_status"):
            queryset = queryset.filter(new_status=filters["new_status"])
        return self.get_drf_response(
            request=request,
            data=queryset,
            serializer_class=StatusHistorySerializer,
            many=True,
            paginator=self.pagination_class(),
        )

    @extend_schema(responses=StatusHistorySerializer)
    @find_queryset_object_by_query_pk(HISTORY, HISTORY_NAME)
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET status-history/<pk>."""
        row: CollaborationStatusHistory = kwargs["object"]
        self.check_object_permissions(request, row)
        return self.get_drf_response(
            request=request,
            data=row,
            serializer_class=StatusHistorySerializer,
        )

    @extend_schema(
        request=StatusHistorySerializer,
        responses={201: StatusHistorySerializer},
    )
    @validate_serializer_data(StatusHistorySerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST status-history: an admin adds a row by hand."""
        row: CollaborationStatusHistory = kwargs["serializer"].save()
        clear_history(row.collaboration_id)
        return self.get_drf_response(
            request=request,
            data=row,
            serializer_class=StatusHistorySerializer,
            status_code=HTTP_201_CREATED,
        )

    @extend_schema(request=StatusHistorySerializer, responses=StatusHistorySerializer)
    @find_queryset_object_by_query_pk(HISTORY, HISTORY_NAME)
    @validate_serializer_data(StatusHistorySerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT status-history/<pk>: an admin fixes a row."""
        self.check_object_permissions(request, kwargs["object"])
        row: CollaborationStatusHistory = kwargs["serializer"].save()
        clear_history(row.collaboration_id)
        return self.get_drf_response(
            request=request,
            data=row,
            serializer_class=StatusHistorySerializer,
        )

    @extend_schema(request=StatusHistorySerializer, responses=StatusHistorySerializer)
    def partial_update(
        self,
        request: DRFRequest,
        *args: Any,
        **kwargs: Any,
    ) -> DRFResponse:
        """PATCH status-history/<pk>."""
        return self.update(request, *args, **kwargs)

    @extend_schema(responses={204: None})
    @find_queryset_object_by_query_pk(HISTORY, HISTORY_NAME)
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE status-history/<pk>: soft delete by an admin."""
        row: CollaborationStatusHistory = kwargs["object"]
        self.check_object_permissions(request, row)
        row.delete()
        clear_history(row.collaboration_id)
        return DRFResponse(status=HTTP_204_NO_CONTENT)
