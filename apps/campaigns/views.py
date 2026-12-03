"""API of the campaigns app."""

from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q, QuerySet
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.status import (
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_409_CONFLICT,
)
from rest_framework.viewsets import ViewSet

from apps.abstracts.decorators import (
    find_queryset_object_by_query_pk,
    validate_serializer_data,
)
from apps.abstracts.mixins import DRFResponseMixin
from apps.campaigns.models import Campaign, CampaignStatus
from apps.campaigns.permissions import (
    CampaignIsEditable,
    CanViewCampaign,
    IsCampaignOwner,
)
from apps.campaigns.serializers import (
    CampaignDetailSerializer,
    CampaignListSerializer,
    CampaignWriteSerializer,
)
from apps.users.permissions import IsBusiness

DEFAULT_ORDERING = "-created_at"
ALLOWED_ORDERING = (
    "created_at",
    "-created_at",
    "budget",
    "-budget",
    "end_date",
    "-end_date",
)
MAX_PAGE_SIZE = 100
EMPTY = ""


class CampaignViewSet(DRFResponseMixin, ViewSet):
    """Campaigns: the business owns them, everybody reads the active ones."""

    permission_classes = (AllowAny,)
    permissions_by_action: dict[str, tuple[type[BasePermission], ...]] = {
        "list": (AllowAny,),
        "retrieve": (AllowAny, CanViewCampaign),
        "create": (IsBusiness,),
        "partial_update": (IsBusiness, IsCampaignOwner, CampaignIsEditable),
        "destroy": (IsBusiness, IsCampaignOwner, CampaignIsEditable),
        "my": (IsBusiness,),
        "activate": (IsBusiness, IsCampaignOwner, CampaignIsEditable),
        "close": (IsBusiness, IsCampaignOwner),
    }

    def get_permissions(self) -> list[BasePermission]:
        """Every action has its own set of rules."""
        classes = self.permissions_by_action.get(self.action, self.permission_classes)
        return [permission() for permission in classes]

    def get_paginator(self) -> PageNumberPagination:
        """A paginator where the client may ask for another page size."""
        paginator = PageNumberPagination()
        paginator.page_size_query_param = "page_size"
        paginator.max_page_size = MAX_PAGE_SIZE
        return paginator

    def get_base_queryset(self) -> QuerySet:
        """Every living campaign with its business and niche already joined."""
        return Campaign.objects.alive().select_related("business", "niche")

    def get_visible_campaigns(self, request: DRFRequest) -> QuerySet:
        """A business also sees its own drafts, everybody else does not."""
        queryset: QuerySet = self.get_base_queryset()
        user: Any = request.user
        if user.is_authenticated and user.is_business:
            return queryset.filter(
                Q(status=CampaignStatus.ACTIVE) | Q(business=user)
            )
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

    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """The campaign list."""
        queryset: QuerySet = self.apply_filters(
            self.get_visible_campaigns(request),
            request,
        )
        return self.get_drf_response(
            request=request,
            data=queryset,
            serializer_class=CampaignListSerializer,
            many=True,
            paginator=self.get_paginator(),
        )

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

    @validate_serializer_data(serializer_class=CampaignWriteSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Create a campaign. The owner comes from the token, not from the body."""
        campaign: Campaign = kwargs["serializer"].save(business=request.user)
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

    @action(
        methods=("POST",), detail=True, url_path="activate", url_name="activate"
    )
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
        return self.get_drf_response(
            request=request,
            data=campaign,
            serializer_class=CampaignDetailSerializer,
        )
