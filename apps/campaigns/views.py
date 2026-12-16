"""API of the campaigns app."""

from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Avg, Count, OuterRef, Q, QuerySet, Subquery, Sum
from django.db.models.functions import Coalesce
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    extend_schema_view,
)
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_409_CONFLICT,
)
from rest_framework.viewsets import ViewSet

from apps.abstracts.decorators import (
    find_queryset_object_by_query_pk,
    validate_serializer_data,
)
from apps.abstracts.events import publish_event
from apps.abstracts.mixins import DRFResponseMixin
from apps.abstracts.pagination import CustomPageNumberPagination
from apps.abstracts.ratelimit import rate_limit
from apps.campaigns.models import Campaign, CampaignPlatform, CampaignStatus
from apps.campaigns.permissions import (
    CampaignIsEditable,
    CanViewCampaign,
    IsCampaignOwner,
    IsVerifiedBusiness,
)
from apps.campaigns.serializers import (
    CampaignAnalyticsSerializer,
    CampaignDetailSerializer,
    CampaignListSerializer,
    CampaignStatsSerializer,
    CampaignWriteSerializer,
    RecommendedBloggerSerializer,
)
from apps.campaigns.services import (
    CACHE_TIMEOUT,
    build_active_list_key,
    build_stats_key,
    invalidate_campaign_cache,
)
from apps.campaigns.tasks import notify_niche_bloggers
from apps.collaborations.models import CollaborationStatus
from apps.contracts.models import Contract
from apps.deliverables.models import Deliverable, Review
from apps.users.models import BloggerProfile, SocialAccount

DEFAULT_ORDERING = "-created_at"
ALLOWED_ORDERING = (
    "created_at",
    "-created_at",
    "budget",
    "-budget",
    "end_date",
    "-end_date",
)
TOP_POSTS_LIMIT = 3
RECOMMENDED_LIMIT = 20
CPM_BASE = 1000
PERCENT = 100
EMPTY = ""


CAMPAIGN_ID = OpenApiParameter(
    name="id",
    type=int,
    location=OpenApiParameter.PATH,
    description="Primary key of the campaign.",
)
LIST_FILTERS = (
    OpenApiParameter(
        name="niche",
        type=str,
        description="Niche id or slug, for example 3 or beauty.",
    ),
    OpenApiParameter(
        name="platform",
        type=str,
        enum=CampaignPlatform.values,
        description="Social platform of the campaign.",
    ),
    OpenApiParameter(
        name="status",
        type=str,
        enum=CampaignStatus.values,
        description="Draft campaigns are visible to their owner only.",
    ),
    OpenApiParameter(
        name="ordering",
        type=str,
        enum=list(ALLOWED_ORDERING),
        description="Sorting. Anything else falls back to -created_at.",
    ),
    OpenApiParameter(name="page", type=int, description="Page number."),
    OpenApiParameter(
        name="page_size",
        type=int,
        description="Objects per page, at most 100.",
    ),
)
NOT_FOUND = OpenApiResponse(description="No campaign with this id.")
BAD_ID = OpenApiResponse(description="The id in the URL is not a number.")
FORBIDDEN = OpenApiResponse(description="You are not the owner of this campaign.")
CONFLICT = OpenApiResponse(description="The status of the campaign forbids this.")
TOO_MANY = OpenApiResponse(description="Rate limit: too many requests.")


@extend_schema(tags=["campaigns"])
@extend_schema_view(
    list=extend_schema(
        summary="List campaigns",
        description=(
            "Active campaigns for everybody. A business also sees its own "
            "drafts. The answer for guests and bloggers comes from Redis."
        ),
        parameters=list(LIST_FILTERS),
        responses={
            200: CampaignListSerializer(many=True),
            404: OpenApiResponse(description="This page does not exist."),
            429: TOO_MANY,
        },
    ),
    retrieve=extend_schema(
        summary="One campaign",
        description="A draft campaign can be opened by its owner only.",
        parameters=[CAMPAIGN_ID],
        responses={
            200: CampaignDetailSerializer,
            400: BAD_ID,
            403: OpenApiResponse(description="This campaign is not published yet."),
            404: NOT_FOUND,
        },
    ),
    create=extend_schema(
        summary="Create a campaign",
        description="The owner is taken from the token. A new campaign is a draft.",
        request=CampaignWriteSerializer,
        responses={
            201: CampaignDetailSerializer,
            400: OpenApiResponse(description="The body did not pass validation."),
            401: OpenApiResponse(description="No token."),
            403: OpenApiResponse(description="Only a business account."),
            429: TOO_MANY,
        },
        examples=[
            OpenApiExample(
                "New campaign",
                value={
                    "title": "New year sale",
                    "description": "Short reels about the winter sale.",
                    "niche": 1,
                    "platform": "instagram",
                    "budget": "750000.00",
                    "start_date": "2026-12-20",
                    "end_date": "2027-01-10",
                },
                request_only=True,
            ),
        ],
    ),
    partial_update=extend_schema(
        summary="Change a campaign",
        description="Only the owner, and only while the campaign is not closed.",
        parameters=[CAMPAIGN_ID],
        request=CampaignWriteSerializer,
        responses={
            200: CampaignDetailSerializer,
            400: OpenApiResponse(description="The body did not pass validation."),
            403: FORBIDDEN,
            404: NOT_FOUND,
        },
    ),
    destroy=extend_schema(
        summary="Delete a campaign",
        description="Soft delete: the row stays in the table with deleted_at filled.",
        parameters=[CAMPAIGN_ID],
        responses={
            204: OpenApiResponse(description="Deleted."),
            403: FORBIDDEN,
            404: NOT_FOUND,
        },
    ),
    my=extend_schema(
        summary="My campaigns",
        description="Every campaign of this business, drafts and closed included.",
        parameters=list(LIST_FILTERS),
        responses={
            200: CampaignListSerializer(many=True),
            401: OpenApiResponse(description="No token."),
            403: OpenApiResponse(description="Only a business account."),
        },
    ),
    activate=extend_schema(
        summary="Activate a campaign",
        description=(
            "A draft becomes active and the bloggers of the niche get an email "
            "from a Celery task."
        ),
        parameters=[CAMPAIGN_ID],
        request=None,
        responses={
            200: CampaignDetailSerializer,
            403: FORBIDDEN,
            404: NOT_FOUND,
            409: CONFLICT,
        },
    ),
    close=extend_schema(
        summary="Close a campaign",
        description="A closed campaign can only be read.",
        parameters=[CAMPAIGN_ID],
        request=None,
        responses={
            200: CampaignDetailSerializer,
            403: FORBIDDEN,
            404: NOT_FOUND,
            409: CONFLICT,
        },
    ),
    stats=extend_schema(
        summary="Applications of a campaign",
        description="How many bloggers applied and what they ask on average.",
        parameters=[CAMPAIGN_ID],
        responses={
            200: CampaignStatsSerializer,
            403: FORBIDDEN,
            404: NOT_FOUND,
        },
    ),
    recommended_bloggers=extend_schema(
        summary="Recommended bloggers",
        description=(
            "Bloggers of this niche who fit the budget and did not apply yet, "
            "with their followers on the platform of the campaign."
        ),
        parameters=[CAMPAIGN_ID],
        responses={
            200: RecommendedBloggerSerializer(many=True),
            403: FORBIDDEN,
            404: NOT_FOUND,
            429: TOO_MANY,
        },
    ),
    analytics=extend_schema(
        summary="Analytics of a campaign",
        description="Posts, money, engagement rate, CPM and the three top posts.",
        parameters=[CAMPAIGN_ID],
        responses={
            200: CampaignAnalyticsSerializer,
            400: BAD_ID,
            403: FORBIDDEN,
            404: NOT_FOUND,
            429: TOO_MANY,
        },
    ),
)
class CampaignViewSet(DRFResponseMixin, ViewSet):
    """Campaigns: the business owns them, everybody reads the active ones."""

    permission_classes = (AllowAny,)
    permissions_by_action: dict[str, tuple[type[BasePermission], ...]] = {
        "list": (AllowAny,),
        "retrieve": (AllowAny, CanViewCampaign),
        "create": (IsVerifiedBusiness,),
        "partial_update": (IsVerifiedBusiness, IsCampaignOwner, CampaignIsEditable),
        "destroy": (IsVerifiedBusiness, IsCampaignOwner, CampaignIsEditable),
        "my": (IsVerifiedBusiness,),
        "activate": (IsVerifiedBusiness, IsCampaignOwner, CampaignIsEditable),
        "close": (IsVerifiedBusiness, IsCampaignOwner),
        "stats": (IsVerifiedBusiness, IsCampaignOwner),
        "recommended_bloggers": (IsVerifiedBusiness, IsCampaignOwner),
        "analytics": (IsVerifiedBusiness, IsCampaignOwner),
    }

    def get_permissions(self) -> list[BasePermission]:
        """Every action has its own set of rules."""
        classes = self.permissions_by_action.get(self.action, self.permission_classes)
        return [permission() for permission in classes]

    def get_paginator(self) -> CustomPageNumberPagination:
        """The paginator of the whole project."""
        return CustomPageNumberPagination()

    def get_base_queryset(self) -> QuerySet:
        """Every living campaign with its business and niche already joined."""
        return Campaign.objects.alive().select_related("business", "niche")

    def get_visible_campaigns(self, request: DRFRequest) -> QuerySet:
        """A business also sees its own drafts, everybody else does not."""
        queryset: QuerySet = self.get_base_queryset()
        user: Any = request.user
        if user.is_authenticated and user.is_business:
            return queryset.filter(Q(status=CampaignStatus.ACTIVE) | Q(business=user))
        return queryset.filter(status=CampaignStatus.ACTIVE)

    def apply_filters(self, queryset: QuerySet, request: DRFRequest) -> QuerySet:
        """Filters of the query string: niche, platform, status, ordering."""
        niche: str = request.query_params.get("niche", EMPTY)
        if niche:
            if niche.isdigit():
                queryset = queryset.filter(niche_id=int(niche))
            else:
                queryset = queryset.filter(niche__slug=niche)

        platform: str = request.query_params.get("platform", EMPTY)
        if platform:
            queryset = queryset.filter(platform=platform)

        status_value: str = request.query_params.get("status", EMPTY)
        if status_value:
            queryset = queryset.filter(status=status_value)

        ordering: str = request.query_params.get("ordering", DEFAULT_ORDERING)
        if ordering not in ALLOWED_ORDERING:
            ordering = DEFAULT_ORDERING
        return queryset.order_by(ordering)

    @rate_limit(scope="user_or_ip", limit=60, period="minute")
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """The campaign list. For guests and bloggers it comes from Redis."""
        user: Any = request.user
        is_owner_view: bool = user.is_authenticated and user.is_business
        cache_key: str = build_active_list_key(
            page=request.query_params.get("page", "1"),
            niche=request.query_params.get("niche", EMPTY),
            platform=request.query_params.get("platform", EMPTY),
            ordering=request.query_params.get("ordering", DEFAULT_ORDERING),
        )
        if not is_owner_view:
            cached: Any = cache.get(cache_key)
            if cached is not None:
                return DRFResponse(data=cached, status=HTTP_200_OK)

        queryset: QuerySet = self.apply_filters(
            self.get_visible_campaigns(request),
            request,
        )
        response: DRFResponse = self.get_drf_response(
            request=request,
            data=queryset,
            serializer_class=CampaignListSerializer,
            many=True,
            paginator=self.get_paginator(),
        )
        if not is_owner_view:
            cache.set(cache_key, response.data, CACHE_TIMEOUT)
        return response

    @find_queryset_object_by_query_pk(
        queryset=Campaign.objects.alive(),
        entity_name="Campaign",
    )
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """One campaign. A stranger may not open somebody else's draft."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)
        return self.get_drf_response(
            request=request,
            data=campaign,
            serializer_class=CampaignDetailSerializer,
        )

    @rate_limit(scope="user", limit=10, period="minute")
    @validate_serializer_data(serializer_class=CampaignWriteSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Create a campaign. The owner comes from the token, not from the body."""
        campaign: Campaign = kwargs["serializer"].save(business=request.user)
        invalidate_campaign_cache()
        return self.get_drf_response(
            request=request,
            data=campaign,
            serializer_class=CampaignDetailSerializer,
            status_code=HTTP_201_CREATED,
        )

    @find_queryset_object_by_query_pk(
        queryset=Campaign.objects.alive(),
        entity_name="Campaign",
    )
    def partial_update(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """Check who asks first, validate the body second."""
        self.check_object_permissions(request, kwargs["object"])
        return self._save_campaign(request, *args, **kwargs)

    @validate_serializer_data(serializer_class=CampaignWriteSerializer)
    def _save_campaign(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """Write the validated body into the campaign found before."""
        campaign: Campaign = kwargs["serializer"].save()
        invalidate_campaign_cache(campaign.pk)
        return self.get_drf_response(
            request=request,
            data=campaign,
            serializer_class=CampaignDetailSerializer,
        )

    @find_queryset_object_by_query_pk(
        queryset=Campaign.objects.alive(),
        entity_name="Campaign",
    )
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Soft delete: the row stays in the table with deleted_at filled."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)
        campaign.delete()
        invalidate_campaign_cache(campaign.pk)
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    @action(methods=("GET",), detail=False, url_path="my", url_name="my")
    def my(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Every campaign of this business, drafts and closed ones included."""
        queryset: QuerySet = self.apply_filters(
            self.get_base_queryset().filter(business=request.user),
            request,
        )
        return self.get_drf_response(
            request=request,
            data=queryset,
            serializer_class=CampaignListSerializer,
            many=True,
            paginator=self.get_paginator(),
        )

    @action(methods=("POST",), detail=True, url_path="activate", url_name="activate")
    @find_queryset_object_by_query_pk(
        queryset=Campaign.objects.alive(),
        entity_name="Campaign",
    )
    def activate(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Publish a draft campaign."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)
        try:
            campaign.activate()
        except DjangoValidationError as error:
            return DRFResponse(
                data={"detail": error.messages[0]},
                status=HTTP_409_CONFLICT,
            )
        invalidate_campaign_cache(campaign.pk)
        notify_niche_bloggers.delay(campaign.pk)
        publish_event(
            "campaign.activated",
            campaign_id=campaign.pk,
            title=campaign.title,
            niche_id=campaign.niche_id,
            platform=campaign.platform,
        )
        return self.get_drf_response(
            request=request,
            data=campaign,
            serializer_class=CampaignDetailSerializer,
        )

    @action(methods=("POST",), detail=True, url_path="close", url_name="close")
    @find_queryset_object_by_query_pk(
        queryset=Campaign.objects.alive(),
        entity_name="Campaign",
    )
    def close(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Stop the campaign. After that it can only be read."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)
        try:
            campaign.close()
        except DjangoValidationError as error:
            return DRFResponse(
                data={"detail": error.messages[0]},
                status=HTTP_409_CONFLICT,
            )
        invalidate_campaign_cache(campaign.pk)
        publish_event(
            "campaign.closed",
            campaign_id=campaign.pk,
            title=campaign.title,
        )
        return self.get_drf_response(
            request=request,
            data=campaign,
            serializer_class=CampaignDetailSerializer,
        )

    @action(methods=("GET",), detail=True, url_path="stats", url_name="stats")
    @find_queryset_object_by_query_pk(
        queryset=Campaign.objects.alive(),
        entity_name="Campaign",
    )
    def stats(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """How many bloggers applied and what they ask on average."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)

        cache_key: str = build_stats_key(campaign.pk)
        cached: Any = cache.get(cache_key)
        if cached is not None:
            return DRFResponse(data=cached, status=HTTP_200_OK)

        applications: QuerySet = campaign.collaborations.filter(deleted_at__isnull=True)
        rows = applications.values("status").annotate(count=Count("id"))
        counts: dict[str, int] = {row["status"]: row["count"] for row in rows}
        summary = applications.aggregate(average_offer=Avg("offered_price"))
        data: dict[str, Any] = {
            status_value: counts.get(status_value, 0)
            for status_value in CollaborationStatus.values
        }
        data["total"] = sum(counts.values())
        data["average_offer"] = summary["average_offer"] or Decimal("0.00")

        response: DRFResponse = self.get_drf_response(
            request=request,
            data=data,
            serializer_class=CampaignStatsSerializer,
        )
        cache.set(cache_key, response.data, CACHE_TIMEOUT)
        return response

    @action(
        methods=("GET",),
        detail=True,
        url_path="recommended-bloggers",
        url_name="recommended-bloggers",
    )
    @rate_limit(scope="user", limit=20, period="minute")
    @find_queryset_object_by_query_pk(
        queryset=Campaign.objects.alive(),
        entity_name="Campaign",
    )
    def recommended_bloggers(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """Bloggers of this niche who fit the budget and did not apply yet."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)

        followers = Coalesce(
            Subquery(
                SocialAccount.objects.filter(
                    blogger_id=OuterRef("pk"),
                    platform=campaign.platform,
                    deleted_at__isnull=True,
                ).values("followers_count")[:1]
            ),
            0,
        )
        average_rating = Subquery(
            Review.objects.filter(
                target_id=OuterRef("user_id"),
                deleted_at__isnull=True,
            )
            .values("target_id")
            .annotate(value=Avg("rating"))
            .values("value")[:1]
        )

        bloggers: QuerySet = (
            BloggerProfile.objects.alive()
            .filter(
                niches=campaign.niche,
                price_per_post__lte=campaign.budget,
                user__is_active=True,
            )
            .exclude(user__collaborations__campaign=campaign)
            .annotate(followers=followers, average_rating=average_rating)
            .order_by("-followers", "price_per_post")[:RECOMMENDED_LIMIT]
        )
        return self.get_drf_response(
            request=request,
            data=bloggers,
            serializer_class=RecommendedBloggerSerializer,
            many=True,
        )

    @action(methods=("GET",), detail=True, url_path="analytics", url_name="analytics")
    @rate_limit(scope="user", limit=20, period="minute")
    @find_queryset_object_by_query_pk(
        queryset=Campaign.objects.alive(),
        entity_name="Campaign",
    )
    def analytics(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Posts, money and engagement of the whole campaign."""
        campaign: Campaign = kwargs["object"]
        self.check_object_permissions(request, campaign)

        posts: QuerySet = Deliverable.objects.alive().filter(
            contract__collaboration__campaign=campaign
        )
        totals = posts.aggregate(
            posts=Count("id"),
            views=Sum("views"),
            likes=Sum("likes"),
            comments=Sum("comments"),
        )
        money = (
            Contract.objects.alive()
            .filter(collaboration__campaign=campaign)
            .aggregate(spent=Sum("total_amount"))
        )

        views: int = totals["views"] or 0
        likes: int = totals["likes"] or 0
        comments: int = totals["comments"] or 0
        spent: Decimal = money["spent"] or Decimal("0.00")

        data: dict[str, Any] = {
            "posts": totals["posts"],
            "views": views,
            "likes": likes,
            "comments": comments,
            "spent": spent,
            "engagement_rate": (
                Decimal(likes + comments) * PERCENT / views if views else Decimal("0")
            ),
            "cpm": spent * CPM_BASE / views if views else Decimal("0"),
            "top_posts": posts.order_by("-views")[:TOP_POSTS_LIMIT],
        }
        return self.get_drf_response(
            request=request,
            data=data,
            serializer_class=CampaignAnalyticsSerializer,
        )
