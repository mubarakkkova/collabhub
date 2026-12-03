"""Seriaizers of the campaigns app."""
from typing import Any

from django.utils.translation import gettext_lazy as _
from rest_framework.serializers import (
    CharField,
    DecimalField,
    IntegerField,
    ModelSerializer,
    Serializer,
    ValidationError,
)

from apps.campaigns.models import Campaign
from apps.users.models import Niche

END_BEFORE_START = _('The end date cannot be before than the start date.')

class NicheShortSerializer(ModelSerializer):
    """Short form of a niche."""

    class Meta:
        """Meta class for NicheShortSerializer."""

        model = Niche
        fields = ('id', 'name', 'slug')


class BusinessShortSerializer(Serializer):
    """Short form of the business that owns the campaign."""

    id = IntegerField(read_only=True)
    full_name = CharField(read_only=True)


class CampaignListSerializer(ModelSerializer):
    """One row of the campaign list."""

    niche = NicheShortSerializer(read_only=True)
    business = BusinessShortSerializer(read_only=True)

    class Meta:
        """Meta class for CampaignListSerializer."""

        model = Campaign
        fields = (
            'id',
            'title',
            'business',
            'niche',
            'platform',
            'budget',
            'start_date',
            'end_date',
            'status',
            'created_at',
        )


class CampaignDetailSerializer(CampaignListSerializer):
    """One campaign with its text and fields."""

    days_left = IntegerField(read_only=True)

    class Meta(CampaignListSerializer.Meta):
        """Meta class for CampaignDetailSerializer."""

        fields = (
            *CampaignListSerializer.Meta.fields,
            'description',
            'days_left',
            'updated_at',
        )


class CampaignWriteSerializer(ModelSerializer):
    """Input of create and update."""

    class Meta:
        """Meta class for CampaignWriteSerializer."""

        model = Campaign
        fields = (
            'title',
            'description',
            'niche',
            'platform',
            'budget',
            'start_date',
            'end_date',
        )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Catch the wrong order of the dates."""
        start_date = attrs.get('start_date') or getattr(
            self.instance, 'start_date', None
        )
        end_date = attrs.get('end_date') or getattr(self.instance, 'end_date', None)

        if start_date and end_date and end_date < start_date:
            raise ValidationError({'end_date': [END_BEFORE_START]})

        return attrs
