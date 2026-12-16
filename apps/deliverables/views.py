"""ViewSets of the deliverables app: CRUD of posts, reviews and snapshots."""

from typing import Any

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F, Q, QuerySet, Window
from django.db.models.functions import Lag
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAdminUser, IsAuthenticated
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.status import (
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
)
from rest_framework.viewsets import ViewSet

from apps.abstracts.decorators import (
    find_queryset_object_by_query_pk,
    validate_serializer_data,
)
from apps.abstracts.mixins import DRFResponseMixin
from apps.abstracts.pagination import CustomPageNumberPagination
from apps.abstracts.ratelimit import rate_limit
from apps.contracts.models import Contract, ContractStatus
from apps.deliverables.cache import (
    clear_blogger_analytics,
    clear_post_analytics,
    get_blogger_analytics,
    get_contract_analytics,
)
from apps.deliverables.models import Deliverable, DeliverableStatsSnapshot, Review
from apps.deliverables.permissions import (
    IsContractParticipant,
    IsDeliverableBlogger,
    IsDeliverableBusiness,
    IsReviewAuthor,
)
from apps.deliverables.serializers import (
    BloggerAnalyticsSerializer,
    ContractAnalyticsSerializer,
    DeliverableApproveSerializer,
    DeliverableCreateSerializer,
    DeliverableDetailSerializer,
    DeliverableGrowthSerializer,
    DeliverableListSerializer,
    DeliverableRequestChangeSerializer,
    DeliverableUpdateSerializer,
    ReviewCreateSerializer,
    ReviewListSerializer,
    ReviewUpdateSerializer,
    SnapshotSerializer,
)
from apps.deliverables.tasks import (
    notify_blogger_post_checked,
    notify_business_post_submitted,
)
from apps.users.models import UserRole

# Swagger: answers and parameters that repeat in many endpoints
RESPONSE_204 = OpenApiResponse(description="Deleted.")
RESPONSE_400 = OpenApiResponse(description="Invalid data or the ID is not a number.")
RESPONSE_401 = OpenApiResponse(description="No token or the token is not valid.")
RESPONSE_403 = OpenApiResponse(description="You don't have permission for this.")
RESPONSE_404 = OpenApiResponse(description="Not found.")
RESPONSE_429 = OpenApiResponse(description="Too many requests. Try again later.")
PAGE_PARAMETER = OpenApiParameter(name="page", type=int, description="Page number.")
STATUS_PARAMETER = OpenApiParameter(
    name="status",
    type=str,
    enum=Deliverable.Status.values,
    description="Show only posts with this status.",
)
DELIVERABLE_PARAMETER = OpenApiParameter(
    name="deliverable",
    type=int,
    description="Show only snapshots of this post.",
)


def contract_participant(user: Any, contract_path: str) -> Q:
    """Condition: the user is the blogger or the business of the contract.

    contract_path is the way from the model to the contract:
    "contract" for Deliverable, "deliverable__contract" for snapshots.
    """
    return Q(**{f"{contract_path}__collaboration__blogger": user}) | Q(
        **{f"{contract_path}__collaboration__campaign__business": user}
    )


class DeliverableViewSet(DRFResponseMixin, ViewSet):
    """Posts of bloggers under contracts."""

    queryset = Deliverable.objects.alive().select_related(
        "contract__collaboration__campaign"
    )

    def get_permissions(self) -> list[BasePermission]:
        """Blogger changes posts, business checks them, participants read."""
        if self.action in ("create", "update", "partial_update", "destroy"):
            return [IsAuthenticated(), IsDeliverableBlogger()]
        if self.action in ("approve", "request_changes"):
            return [IsAuthenticated(), IsDeliverableBusiness()]
        return [IsAuthenticated(), IsContractParticipant()]

    @extend_schema(
        parameters=[STATUS_PARAMETER, PAGE_PARAMETER],
        responses={200: DeliverableListSerializer(many=True), 401: RESPONSE_401},
    )
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /deliverables: posts of the contracts where I take part."""
        deliverables: QuerySet[Deliverable] = self.queryset.all()
        if not request.user.is_staff:
            deliverables = deliverables.filter(
                contract_participant(request.user, "contract")
            )
        status: str | None = request.query_params.get("status")
        if status:
            deliverables = deliverables.filter(status=status)
        return self.get_drf_response(
            request=request,
            data=deliverables,
            serializer_class=DeliverableListSerializer,
            many=True,
            paginator=CustomPageNumberPagination(),
        )

    @extend_schema(
        request=DeliverableCreateSerializer,
        responses={
            201: DeliverableDetailSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            429: RESPONSE_429,
        },
    )
    @rate_limit(scope="user", limit=10, period="minute")
    @validate_serializer_data(serializer_class=DeliverableCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST /deliverables: the blogger submits a post."""
        deliverable: Deliverable = kwargs["serializer"].save()
        clear_post_analytics(deliverable)
        transaction.on_commit(
            lambda: notify_business_post_submitted.delay(deliverable.id)
        )
        return self.get_drf_response(
            request=request,
            data=deliverable,
            serializer_class=DeliverableDetailSerializer,
            status_code=HTTP_201_CREATED,
        )

    @extend_schema(
        responses={
            200: DeliverableDetailSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Deliverable")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /deliverables/<pk>: one post."""
        self.check_object_permissions(request, kwargs["object"])
        return self.get_drf_response(
            request=request,
            data=kwargs["object"],
            serializer_class=DeliverableDetailSerializer,
        )

    @extend_schema(
        request=DeliverableUpdateSerializer,
        responses={
            200: DeliverableDetailSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Deliverable")
    @validate_serializer_data(serializer_class=DeliverableUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT and PATCH /deliverables/<pk>: the blogger changes the post."""
        self.check_object_permissions(request, kwargs["object"])
        deliverable: Deliverable = kwargs["object"]
        # the blogger fixed the post -> the business must check it again
        if deliverable.status == Deliverable.Status.NEEDS_CHANGES:
            kwargs["serializer"].save(status=Deliverable.Status.SUBMITTED)
            transaction.on_commit(
                lambda: notify_business_post_submitted.delay(deliverable.id)
            )
        else:
            kwargs["serializer"].save()
        clear_post_analytics(deliverable)
        return self.get_drf_response(
            request=request,
            data=deliverable,
            serializer_class=DeliverableDetailSerializer,
        )

    partial_update = update

    @extend_schema(
        responses={
            204: RESPONSE_204,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Deliverable")
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE /deliverables/<pk>: soft delete of a post."""
        self.check_object_permissions(request, kwargs["object"])
        deliverable: Deliverable = kwargs["object"]
        if deliverable.status == Deliverable.Status.APPROVED:
            return DRFResponse(
                data={"detail": _("An approved post cannot be deleted.")},
                status=HTTP_400_BAD_REQUEST,
            )
        if deliverable.contract.status != ContractStatus.IN_PROGRESS:
            return DRFResponse(
                data={
                    "detail": _(
                        "Posts can be changed only while the contract is in progress."
                    )
                },
                status=HTTP_400_BAD_REQUEST,
            )
        kwargs["object"].delete()
        clear_post_analytics(kwargs["object"])
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    @extend_schema(
        request=DeliverableApproveSerializer,
        responses={
            200: DeliverableDetailSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
            429: RESPONSE_429,
        },
    )
    @action(methods=("POST",), detail=True, url_path="approve", url_name="approve")
    @rate_limit(scope="user", limit=30, period="minute")
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Deliverable")
    @validate_serializer_data(serializer_class=DeliverableApproveSerializer)
    def approve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST /deliverables/<pk>/approve: the business accepts the post."""
        self.check_object_permissions(request, kwargs["object"])
        deliverable: Deliverable = kwargs["object"]
        deliverable.status = Deliverable.Status.APPROVED
        deliverable.business_comment = kwargs["validated_data"]["comment"]
        deliverable.save(update_fields=["status", "business_comment", "updated_at"])
        clear_post_analytics(deliverable)
        transaction.on_commit(lambda: notify_blogger_post_checked.delay(deliverable.id))
        return self.get_drf_response(
            request=request,
            data=deliverable,
            serializer_class=DeliverableDetailSerializer,
        )

    @extend_schema(
        request=DeliverableRequestChangeSerializer,
        responses={
            200: DeliverableDetailSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
            429: RESPONSE_429,
        },
    )
    @action(
        methods=("POST",),
        detail=True,
        url_path="request-changes",
        url_name="request-changes",
    )
    @rate_limit(scope="user", limit=30, period="minute")
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Deliverable")
    @validate_serializer_data(serializer_class=DeliverableRequestChangeSerializer)
    def request_changes(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """POST /deliverables/<pk>/request-changes: send the post back."""
        self.check_object_permissions(request, kwargs["object"])
        deliverable: Deliverable = kwargs["object"]
        deliverable.status = Deliverable.Status.NEEDS_CHANGES
        deliverable.business_comment = kwargs["validated_data"]["comment"]
        deliverable.save(update_fields=["status", "business_comment", "updated_at"])
        clear_post_analytics(deliverable)
        transaction.on_commit(lambda: notify_blogger_post_checked.delay(deliverable.id))
        return self.get_drf_response(
            request=request,
            data=deliverable,
            serializer_class=DeliverableDetailSerializer,
        )

    @extend_schema(
        responses={
            200: DeliverableGrowthSerializer(many=True),
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
            429: RESPONSE_429,
        },
    )
    @action(methods=("GET",), detail=True, url_path="growth", url_name="growth")
    @rate_limit(scope="user", limit=30, period="minute")
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Deliverable")
    def growth(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /deliverables/<pk>/growth: numbers of the post by day."""
        self.check_object_permissions(request, kwargs["object"])
        deliverable: Deliverable = kwargs["object"]
        by_day: QuerySet[DeliverableStatsSnapshot] = (
            deliverable.snapshots.filter(deleted_at__isnull=True)
            .annotate(
                # today minus the day before (LAG in SQL)
                views_gain=F("views")
                - Window(expression=Lag("views"), order_by=F("date").asc()),
                likes_gain=F("likes")
                - Window(expression=Lag("likes"), order_by=F("date").asc()),
            )
            .order_by("date")
        )
        return self.get_drf_response(
            request=request,
            data=by_day,
            serializer_class=DeliverableGrowthSerializer,
            many=True,
        )


class ReviewViewSet(DRFResponseMixin, ViewSet):
    """Reviews after a completed contract."""

    queryset = Review.objects.alive().select_related(
        "contract__collaboration__campaign"
    )

    def get_permissions(self) -> list[BasePermission]:
        """The author changes a review, both sides of the contract read it."""
        if self.action in ("update", "partial_update", "destroy"):
            return [IsAuthenticated(), IsReviewAuthor()]
        return [IsAuthenticated(), IsContractParticipant()]

    @extend_schema(
        parameters=[PAGE_PARAMETER],
        responses={200: ReviewListSerializer(many=True), 401: RESPONSE_401},
    )
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /reviews: reviews written by me or about me."""
        user: Any = request.user
        reviews: QuerySet[Review] = self.queryset.all()
        if not user.is_staff:
            reviews = reviews.filter(Q(author=user) | Q(target=user))
        return self.get_drf_response(
            request=request,
            data=reviews,
            serializer_class=ReviewListSerializer,
            many=True,
            paginator=CustomPageNumberPagination(),
        )

    @extend_schema(
        request=ReviewCreateSerializer,
        responses={
            201: ReviewListSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            429: RESPONSE_429,
        },
    )
    @rate_limit(scope="user", limit=5, period="minute")
    @validate_serializer_data(serializer_class=ReviewCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST /reviews: author and target are set by the serializer."""
        review: Review = kwargs["serializer"].save()
        clear_blogger_analytics(review.target_id)
        return self.get_drf_response(
            request=request,
            data=review,
            serializer_class=ReviewListSerializer,
            status_code=HTTP_201_CREATED,
        )

    @extend_schema(
        responses={
            200: ReviewListSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Review")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /reviews/<pk>: one review."""
        self.check_object_permissions(request, kwargs["object"])
        return self.get_drf_response(
            request=request,
            data=kwargs["object"],
            serializer_class=ReviewListSerializer,
        )

    @extend_schema(
        request=ReviewUpdateSerializer,
        responses={
            200: ReviewListSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Review")
    @validate_serializer_data(serializer_class=ReviewUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT and PATCH /reviews/<pk>: the author changes the review."""
        self.check_object_permissions(request, kwargs["object"])
        review: Review = kwargs["serializer"].save()
        clear_blogger_analytics(review.target_id)
        return self.get_drf_response(
            request=request,
            data=review,
            serializer_class=ReviewListSerializer,
        )

    partial_update = update

    @extend_schema(
        responses={
            204: RESPONSE_204,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Review")
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE /reviews/<pk>: soft delete of a review."""
        self.check_object_permissions(request, kwargs["object"])
        kwargs["object"].delete()
        clear_blogger_analytics(kwargs["object"].target_id)
        return DRFResponse(status=HTTP_204_NO_CONTENT)


class SnapshotViewSet(DRFResponseMixin, ViewSet):
    """Daily statistics of posts: participants read, only the admin changes."""

    queryset = DeliverableStatsSnapshot.objects.alive().select_related(
        "deliverable__contract__collaboration__campaign"
    )

    def get_permissions(self) -> list[BasePermission]:
        """Read: any logged-in user. Create, change, delete: only the admin."""
        if self.action in ("list", "retrieve"):
            return [IsAuthenticated(), IsContractParticipant()]
        return [IsAdminUser()]

    @extend_schema(
        parameters=[DELIVERABLE_PARAMETER, PAGE_PARAMETER],
        responses={200: SnapshotSerializer(many=True), 401: RESPONSE_401},
    )
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /snapshots?deliverable=<id>: snapshots of my posts."""
        snapshots: QuerySet[DeliverableStatsSnapshot] = self.queryset.all()
        if not request.user.is_staff:
            snapshots = snapshots.filter(
                contract_participant(request.user, "deliverable__contract")
            )
        deliverable_id: str | None = request.query_params.get("deliverable")
        if deliverable_id and deliverable_id.isdigit():
            snapshots = snapshots.filter(deliverable_id=deliverable_id)
        return self.get_drf_response(
            request=request,
            data=snapshots,
            serializer_class=SnapshotSerializer,
            many=True,
            paginator=CustomPageNumberPagination(),
        )

    @extend_schema(
        request=SnapshotSerializer,
        responses={
            201: SnapshotSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
        },
    )
    @validate_serializer_data(serializer_class=SnapshotSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """POST /snapshots: only the admin (the nightly task creates them)."""
        snapshot: DeliverableStatsSnapshot = kwargs["serializer"].save()
        return self.get_drf_response(
            request=request,
            data=snapshot,
            serializer_class=SnapshotSerializer,
            status_code=HTTP_201_CREATED,
        )

    @extend_schema(
        responses={
            200: SnapshotSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Snapshot")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /snapshots/<pk>: one snapshot."""
        self.check_object_permissions(request, kwargs["object"])
        return self.get_drf_response(
            request=request,
            data=kwargs["object"],
            serializer_class=SnapshotSerializer,
        )

    @extend_schema(
        request=SnapshotSerializer,
        responses={
            200: SnapshotSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Snapshot")
    @validate_serializer_data(serializer_class=SnapshotSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """PUT and PATCH /snapshots/<pk>: only the admin."""
        self.check_object_permissions(request, kwargs["object"])
        snapshot: DeliverableStatsSnapshot = kwargs["serializer"].save()
        return self.get_drf_response(
            request=request,
            data=snapshot,
            serializer_class=SnapshotSerializer,
        )

    partial_update = update

    @extend_schema(
        responses={
            204: RESPONSE_204,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Snapshot")
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """DELETE /snapshots/<pk>: only the admin, soft delete."""
        self.check_object_permissions(request, kwargs["object"])
        kwargs["object"].delete()
        return DRFResponse(status=HTTP_204_NO_CONTENT)


class ContractAnalyticsViewSet(DRFResponseMixin, ViewSet):
    """Results of one contract for its participants."""

    queryset = Contract.objects.alive()
    permission_classes = (IsAuthenticated, IsContractParticipant)

    @extend_schema(
        responses={
            200: ContractAnalyticsSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            403: RESPONSE_403,
            404: RESPONSE_404,
            429: RESPONSE_429,
        },
    )
    @rate_limit(scope="user", limit=30, period="minute")
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Contract")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /analytics/contracts/<pk>: posts, views, ER and CPM."""
        self.check_object_permissions(request, kwargs["object"])
        return self.get_drf_response(
            request=request,
            data=get_contract_analytics(kwargs["object"]),
            serializer_class=ContractAnalyticsSerializer,
        )


class BloggerAnalyticsViewSet(DRFResponseMixin, ViewSet):
    """Results of one blogger: a business looks at them before a deal."""

    queryset = get_user_model().objects.filter(
        role=UserRole.BLOGGER, deleted_at__isnull=True
    )

    @extend_schema(
        responses={
            200: BloggerAnalyticsSerializer,
            400: RESPONSE_400,
            401: RESPONSE_401,
            404: RESPONSE_404,
            429: RESPONSE_429,
        },
    )
    @rate_limit(scope="user_or_ip", limit=30, period="minute")
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name="Blogger")
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """GET /analytics/bloggers/<pk>: rating, contracts, posts and ER."""
        return self.get_drf_response(
            request=request,
            data=get_blogger_analytics(kwargs["object"]),
            serializer_class=BloggerAnalyticsSerializer,
        )
