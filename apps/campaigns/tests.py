"""Tests of the campaigns API: one success and three errors per endpoint."""

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_403_FORBIDDEN,
    HTTP_404_NOT_FOUND,
    HTTP_405_METHOD_NOT_ALLOWED,
    HTTP_409_CONFLICT,
    HTTP_429_TOO_MANY_REQUESTS,
)
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from apps.campaigns.models import Campaign, CampaignPlatform, CampaignStatus
from apps.users.models import (
    BloggerProfile,
    CustomUser,
    Niche,
    SocialAccount,
    SocialPlatform,
    UserRole,
)

PASSWORD = "StrongPass123!"


class CampaignBaseTestCase(APITestCase):
    """Users, a niche and helpers that every campaigns test needs."""

    @classmethod
    def setUpTestData(cls) -> None:
        """Create the users and the niche once for the whole test class."""
        cls.niche = Niche.objects.create(name="Beauty", slug="beauty")
        cls.other_niche = Niche.objects.create(name="Food", slug="food")

        cls.owner = CustomUser.objects.create_user(
            email="owner@example.com",
            full_name="Owner Business",
            password=PASSWORD,
            role=UserRole.BUSINESS,
            is_email_verified=True,
        )
        cls.stranger = CustomUser.objects.create_user(
            email="stranger@example.com",
            full_name="Stranger Business",
            password=PASSWORD,
            role=UserRole.BUSINESS,
            is_email_verified=True,
        )
        cls.blogger = CustomUser.objects.create_user(
            email="blogger@example.com",
            full_name="Blogger User",
            password=PASSWORD,
            role=UserRole.BLOGGER,
            is_email_verified=True,
        )

    def setUp(self) -> None:
        """Every test starts with an empty cache and without a token."""
        cache.clear()
        self.client.credentials()

    def tearDown(self) -> None:
        """Leave no rate limit counters for the next test."""
        cache.clear()

    def login(self, user: CustomUser) -> None:
        """Send the Authorization header of this user with every request."""
        access = RefreshToken.for_user(user).access_token
        self.client.credentials(HTTP_AUTHORIZATION=f"JWT {access}")

    def make_campaign(self, **fields: Any) -> Campaign:
        """Create a campaign with sane defaults."""
        today = timezone.now().date()
        data: dict[str, Any] = {
            "business": self.owner,
            "niche": self.niche,
            "title": f"Campaign {Campaign.objects.count() + 1}",
            "platform": CampaignPlatform.INSTAGRAM,
            "budget": Decimal("500000.00"),
            "start_date": today,
            "end_date": today + timedelta(days=30),
            "status": CampaignStatus.ACTIVE,
        }
        data.update(fields)
        return Campaign.objects.create(**data)

    def write_payload(self, **fields: Any) -> dict[str, Any]:
        """A valid body for POST and PATCH."""
        today = timezone.now().date()
        payload: dict[str, Any] = {
            "title": "New year sale",
            "description": "Short reels about the winter sale.",
            "niche": self.niche.pk,
            "platform": CampaignPlatform.INSTAGRAM,
            "budget": "750000.00",
            "start_date": today.isoformat(),
            "end_date": (today + timedelta(days=20)).isoformat(),
        }
        payload.update(fields)
        return payload


class CampaignListTests(CampaignBaseTestCase):
    """GET /api/campaigns/v1/campaigns"""

    def test_list_returns_only_active_campaigns_for_a_guest(self) -> None:
        """A guest sees the active campaigns and not the drafts."""
        active = self.make_campaign(title="Active one")
        self.make_campaign(title="Draft one", status=CampaignStatus.DRAFT)

        response = self.client.get(reverse("campaign-list"))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], active.pk)

    def test_list_with_a_page_over_the_last_one_returns_404(self) -> None:
        """An empty page is not a valid page."""
        self.make_campaign()

        response = self.client.get(reverse("campaign-list"), {"page": 999})

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_list_with_a_not_numeric_page_returns_404(self) -> None:
        """The page number must be a number."""
        response = self.client.get(reverse("campaign-list"), {"page": "abc"})

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_put_on_the_list_url_returns_405(self) -> None:
        """The collection URL has no PUT."""
        self.login(self.owner)

        response = self.client.put(reverse("campaign-list"), self.write_payload())

        self.assertEqual(response.status_code, HTTP_405_METHOD_NOT_ALLOWED)


class CampaignRetrieveTests(CampaignBaseTestCase):
    """GET /api/campaigns/v1/campaigns/{id}"""

    def test_retrieve_an_active_campaign_returns_200(self) -> None:
        """Everybody may open an active campaign."""
        campaign = self.make_campaign(title="Open to all")

        response = self.client.get(reverse("campaign-detail", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["title"], "Open to all")
        self.assertEqual(response.data["niche_name"], self.niche.name)

    def test_retrieve_with_a_not_numeric_id_returns_400(self) -> None:
        """The decorator checks the id before the database."""
        response = self.client.get("/api/campaigns/v1/campaigns/abc")

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)

    def test_retrieve_an_unknown_id_returns_404(self) -> None:
        """There is no campaign with this id."""
        response = self.client.get(reverse("campaign-detail", args=[999999]))

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_a_stranger_cannot_open_a_draft_of_another_business(self) -> None:
        """A draft belongs to its owner only."""
        campaign = self.make_campaign(status=CampaignStatus.DRAFT)
        self.login(self.stranger)

        response = self.client.get(reverse("campaign-detail", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)


class CampaignCreateTests(CampaignBaseTestCase):
    """POST /api/campaigns/v1/campaigns"""

    def test_a_business_creates_a_campaign_and_gets_201(self) -> None:
        """The owner comes from the token, not from the body."""
        self.login(self.owner)

        response = self.client.post(reverse("campaign-list"), self.write_payload())

        self.assertEqual(response.status_code, HTTP_201_CREATED)
        self.assertEqual(response.data["status"], CampaignStatus.DRAFT)
        campaign = Campaign.objects.get(pk=response.data["id"])
        self.assertEqual(campaign.business_id, self.owner.pk)

    def test_create_without_a_token_returns_401(self) -> None:
        """A guest may not create a campaign."""
        response = self.client.post(reverse("campaign-list"), self.write_payload())

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_blogger_cannot_create_a_campaign(self) -> None:
        """Only a business account works with campaigns."""
        self.login(self.blogger)

        response = self.client.post(reverse("campaign-list"), self.write_payload())

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_create_with_an_end_date_before_the_start_date_returns_400(self) -> None:
        """The serializer compares the two dates."""
        self.login(self.owner)
        today = timezone.now().date()
        payload = self.write_payload(
            start_date=today.isoformat(),
            end_date=(today - timedelta(days=1)).isoformat(),
        )

        response = self.client.post(reverse("campaign-list"), payload)

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("end_date", response.data)

    def test_create_with_a_zero_budget_returns_400(self) -> None:
        """The budget must be greater than zero."""
        self.login(self.owner)

        response = self.client.post(
            reverse("campaign-list"),
            self.write_payload(budget="0.00"),
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("budget", response.data)

    def test_the_eleventh_create_in_a_minute_returns_429(self) -> None:
        """The rate limit of create is ten requests per minute."""
        self.login(self.owner)
        for number in range(10):
            self.client.post(
                reverse("campaign-list"),
                self.write_payload(title=f"Campaign {number}"),
            )

        response = self.client.post(
            reverse("campaign-list"),
            self.write_payload(title="One too many"),
        )

        self.assertEqual(response.status_code, HTTP_429_TOO_MANY_REQUESTS)
        self.assertIn("retry_after", response.data)


class CampaignUpdateTests(CampaignBaseTestCase):
    """PATCH /api/campaigns/v1/campaigns/{id}"""

    def test_the_owner_changes_the_title_and_gets_200(self) -> None:
        """A draft of the owner can be changed."""
        campaign = self.make_campaign(status=CampaignStatus.DRAFT)
        self.login(self.owner)

        response = self.client.patch(
            reverse("campaign-detail", args=[campaign.pk]),
            {"title": "Changed title"},
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        campaign.refresh_from_db()
        self.assertEqual(campaign.title, "Changed title")

    def test_a_stranger_cannot_change_a_campaign(self) -> None:
        """Only the owner changes the campaign."""
        campaign = self.make_campaign(status=CampaignStatus.DRAFT)
        self.login(self.stranger)

        response = self.client.patch(
            reverse("campaign-detail", args=[campaign.pk]),
            {"title": "Hacked"},
        )

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_a_closed_campaign_cannot_be_changed(self) -> None:
        """CampaignIsEditable blocks a closed campaign."""
        campaign = self.make_campaign(status=CampaignStatus.CLOSED)
        self.login(self.owner)

        response = self.client.patch(
            reverse("campaign-detail", args=[campaign.pk]),
            {"title": "Too late"},
        )

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_update_with_a_negative_budget_returns_400(self) -> None:
        """The serializer checks the budget on PATCH too."""
        campaign = self.make_campaign(status=CampaignStatus.DRAFT)
        self.login(self.owner)

        response = self.client.patch(
            reverse("campaign-detail", args=[campaign.pk]),
            {"budget": "-10.00"},
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("budget", response.data)


class CampaignDestroyTests(CampaignBaseTestCase):
    """DELETE /api/campaigns/v1/campaigns/{id}"""

    def test_the_owner_deletes_a_campaign_and_the_row_stays(self) -> None:
        """Soft delete: deleted_at is filled and the row is still there."""
        campaign = self.make_campaign(status=CampaignStatus.DRAFT)
        self.login(self.owner)

        response = self.client.delete(reverse("campaign-detail", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_204_NO_CONTENT)
        campaign.refresh_from_db()
        self.assertIsNotNone(campaign.deleted_at)

    def test_delete_without_a_token_returns_401(self) -> None:
        """A guest may not delete a campaign."""
        campaign = self.make_campaign(status=CampaignStatus.DRAFT)

        response = self.client.delete(reverse("campaign-detail", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_stranger_cannot_delete_a_campaign(self) -> None:
        """Only the owner deletes the campaign."""
        campaign = self.make_campaign(status=CampaignStatus.DRAFT)
        self.login(self.stranger)

        response = self.client.delete(reverse("campaign-detail", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_delete_an_unknown_id_returns_404(self) -> None:
        """There is nothing to delete."""
        self.login(self.owner)

        response = self.client.delete(reverse("campaign-detail", args=[999999]))

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


class CampaignMyTests(CampaignBaseTestCase):
    """GET /api/campaigns/v1/campaigns/my"""

    def test_my_returns_the_campaigns_of_this_business_only(self) -> None:
        """Drafts and closed campaigns of the owner are in the list."""
        self.make_campaign(title="Mine draft", status=CampaignStatus.DRAFT)
        self.make_campaign(title="Someone else", business=self.stranger)
        self.login(self.owner)

        response = self.client.get(reverse("campaign-my"))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["title"], "Mine draft")

    def test_my_without_a_token_returns_401(self) -> None:
        """A guest has no campaigns."""
        response = self.client.get(reverse("campaign-my"))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_blogger_cannot_open_my(self) -> None:
        """A blogger is not a business."""
        self.login(self.blogger)

        response = self.client.get(reverse("campaign-my"))

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_post_on_my_returns_405(self) -> None:
        """This action answers GET only."""
        self.login(self.owner)

        response = self.client.post(reverse("campaign-my"), {})

        self.assertEqual(response.status_code, HTTP_405_METHOD_NOT_ALLOWED)


@patch("apps.campaigns.views.notify_niche_bloggers.delay")
class CampaignActivateTests(CampaignBaseTestCase):
    """POST /api/campaigns/v1/campaigns/{id}/activate"""

    def test_the_owner_activates_a_draft_and_the_task_is_sent(
        self, delay_mock: Any
    ) -> None:
        """A draft becomes active and the Celery task goes to the queue."""
        campaign = self.make_campaign(status=CampaignStatus.DRAFT)
        self.login(self.owner)

        response = self.client.post(reverse("campaign-activate", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_200_OK)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.ACTIVE)
        delay_mock.assert_called_once_with(campaign.pk)

    def test_an_active_campaign_cannot_be_activated_again(
        self, delay_mock: Any
    ) -> None:
        """Only a draft campaign can be activated."""
        campaign = self.make_campaign(status=CampaignStatus.ACTIVE)
        self.login(self.owner)

        response = self.client.post(reverse("campaign-activate", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_409_CONFLICT)
        delay_mock.assert_not_called()

    def test_a_draft_with_a_past_end_date_cannot_be_activated(
        self, delay_mock: Any
    ) -> None:
        """A campaign that is already over stays a draft."""
        today = timezone.now().date()
        campaign = self.make_campaign(
            status=CampaignStatus.DRAFT,
            start_date=today - timedelta(days=30),
            end_date=today - timedelta(days=1),
        )
        self.login(self.owner)

        response = self.client.post(reverse("campaign-activate", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_409_CONFLICT)

    def test_a_stranger_cannot_activate_a_campaign(self, delay_mock: Any) -> None:
        """Only the owner activates the campaign."""
        campaign = self.make_campaign(status=CampaignStatus.DRAFT)
        self.login(self.stranger)

        response = self.client.post(reverse("campaign-activate", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)


class CampaignCloseTests(CampaignBaseTestCase):
    """POST /api/campaigns/v1/campaigns/{id}/close"""

    def test_the_owner_closes_an_active_campaign(self) -> None:
        """An active campaign becomes closed."""
        campaign = self.make_campaign(status=CampaignStatus.ACTIVE)
        self.login(self.owner)

        response = self.client.post(reverse("campaign-close", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_200_OK)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.CLOSED)

    def test_a_closed_campaign_cannot_be_closed_twice(self) -> None:
        """The model raises an error and the view answers 409."""
        campaign = self.make_campaign(status=CampaignStatus.CLOSED)
        self.login(self.owner)

        response = self.client.post(reverse("campaign-close", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_409_CONFLICT)

    def test_close_without_a_token_returns_401(self) -> None:
        """A guest may not close a campaign."""
        campaign = self.make_campaign()

        response = self.client.post(reverse("campaign-close", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_stranger_cannot_close_a_campaign(self) -> None:
        """Only the owner closes the campaign."""
        campaign = self.make_campaign()
        self.login(self.stranger)

        response = self.client.post(reverse("campaign-close", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)


class CampaignStatsTests(CampaignBaseTestCase):
    """GET /api/campaigns/v1/campaigns/{id}/stats"""

    def test_the_owner_sees_the_stats_of_the_campaign(self) -> None:
        """Without applications every counter is zero."""
        campaign = self.make_campaign()
        self.login(self.owner)

        response = self.client.get(reverse("campaign-stats", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["total"], 0)
        self.assertEqual(response.data["sent"], 0)
        self.assertIn("average_offer", response.data)

    def test_stats_without_a_token_returns_401(self) -> None:
        """A guest sees no statistics."""
        campaign = self.make_campaign()

        response = self.client.get(reverse("campaign-stats", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_stranger_cannot_see_the_stats(self) -> None:
        """The statistics belong to the owner."""
        campaign = self.make_campaign()
        self.login(self.stranger)

        response = self.client.get(reverse("campaign-stats", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_stats_of_an_unknown_campaign_returns_404(self) -> None:
        """There is no campaign with this id."""
        self.login(self.owner)

        response = self.client.get(reverse("campaign-stats", args=[999999]))

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


class CampaignRecommendedBloggersTests(CampaignBaseTestCase):
    """GET /api/campaigns/v1/campaigns/{id}/recommended-bloggers"""

    def setUp(self) -> None:
        """One blogger of the right niche with a price inside the budget."""
        super().setUp()
        self.profile = BloggerProfile.objects.create(
            user=self.blogger,
            nickname="beauty_star",
            price_per_post=Decimal("100000.00"),
        )
        self.profile.niches.add(self.niche)
        SocialAccount.objects.create(
            blogger=self.profile,
            platform=SocialPlatform.INSTAGRAM,
            username="beauty_star",
            followers_count=50000,
        )

    def test_the_owner_gets_the_bloggers_of_the_niche(self) -> None:
        """A blogger of this niche inside the budget is recommended."""
        campaign = self.make_campaign()
        self.login(self.owner)

        response = self.client.get(
            reverse("campaign-recommended-bloggers", args=[campaign.pk])
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["followers"], 50000)

    def test_a_blogger_of_another_niche_is_not_recommended(self) -> None:
        """The niche of the campaign decides."""
        campaign = self.make_campaign(niche=self.other_niche)
        self.login(self.owner)

        response = self.client.get(
            reverse("campaign-recommended-bloggers", args=[campaign.pk])
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(len(response.data), 0)

    def test_a_stranger_gets_403(self) -> None:
        """Only the owner asks for the recommendations."""
        campaign = self.make_campaign()
        self.login(self.stranger)

        response = self.client.get(
            reverse("campaign-recommended-bloggers", args=[campaign.pk])
        )

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_recommended_bloggers_of_an_unknown_campaign_returns_404(self) -> None:
        """There is no campaign with this id."""
        self.login(self.owner)

        response = self.client.get(
            reverse("campaign-recommended-bloggers", args=[999999])
        )

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


class CampaignAnalyticsTests(CampaignBaseTestCase):
    """GET /api/campaigns/v1/campaigns/{id}/analytics"""

    def test_the_owner_sees_the_analytics_of_the_campaign(self) -> None:
        """Without posts every number is zero and top_posts is empty."""
        campaign = self.make_campaign()
        self.login(self.owner)

        response = self.client.get(reverse("campaign-analytics", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["posts"], 0)
        self.assertEqual(response.data["views"], 0)
        self.assertEqual(response.data["top_posts"], [])

    def test_analytics_without_a_token_returns_401(self) -> None:
        """A guest sees no analytics."""
        campaign = self.make_campaign()

        response = self.client.get(reverse("campaign-analytics", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_stranger_cannot_see_the_analytics(self) -> None:
        """The analytics belong to the owner."""
        campaign = self.make_campaign()
        self.login(self.stranger)

        response = self.client.get(reverse("campaign-analytics", args=[campaign.pk]))

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_analytics_with_a_not_numeric_id_returns_400(self) -> None:
        """The decorator checks the id before the database."""
        self.login(self.owner)

        response = self.client.get("/api/campaigns/v1/campaigns/abc/analytics")

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
