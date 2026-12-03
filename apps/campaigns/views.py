"""API of the campaigns app."""

from typing import Any

from django.db.models import Q, QuerySet
from rest_framework.permissions import AllowAny
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.status import HTTP_201_CREATED, HTTP_204_NO_CONTENT
from rest_framework.viewsets import ViewSet

from apps.abstracts.decorators import (
    find_queryset_object_by_query_pk,
    validate_serializer_data,
)
from apps.abstracts.mixins import DRFResponseMixin
from apps.campaigns.models import Campaign, CampaignStatus
from apps.campaigns.serializers import (
    CampaignDetailSerializer,
    CampaignListSerializer,
    CampaignWriteSerializer,
)


class CampaignViewSet(DRFResponseMixin, ViewSet):
    """Campaigns: the business owns them, everybody reads the active ones."""

    permission_classes = (AllowAny,)

    def get_base_queryset(self) -> QuerySet:
        """Every living campaign with its business and niche already joined."""
        return Campaign.objects.alive()

    def get_visible_campaigns(self, request: DRFRequest) -> QuerySet:
        """A business also sees its own drafts, everybody else does not."""
        queryset: QuerySet = self.get_base_queryset()
        user: Any = request.user
        if user.is_authenticated and user.is_business:
            return queryset.filter(
                Q(status=CampaignStatus.ACTIVE) | Q(business=user)
            )
        return queryset.filter(status=CampaignStatus.ACTIVE)

    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """The campaign list."""
        return self.get_drf_response(
            request=request,
            data=self.get_visible_campaigns(request),
            serializer_class=CampaignListSerializer,
            many=True,
        )

    @find_queryset_object_by_query_pk(
        queryset=Campaign.objects.alive(),
        entity_name="Campaign",
    )
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """One campaign."""
        campaign: Campaign = kwargs["object"]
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
        campaign.delete()
        return DRFResponse(status=HTTP_204_NO_CONTENT)