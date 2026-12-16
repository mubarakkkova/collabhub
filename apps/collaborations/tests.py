"""Tests of the collaborations app: permissions, statuses, filters, cache, tasks."""

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.response import Response as DRFResponse
from rest_framework.test import APITestCase

from apps.campaigns.models import Campaign, CampaignPlatform, CampaignStatus
from apps.collaborations.cache import get_incoming_count
from apps.collaborations.models import (
    Collaboration,
    CollaborationStatus,
    CollaborationStatusHistory,
)
from apps.collaborations.tasks import (
    create_contract_draft,
    expire_stale_collaborations,
    notify_blogger_status_changed,
)
from apps.users.models import Niche, UserRole

BASE_URL = "/api/collaborations/v1/collaborations"
HISTORY_URL = "/api/collaborations/v1/status-history"
TEST_CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": "redis://localhost:6379/15",
    }
}
PASSWORD = "TestPass123!"
FAST_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@override_settings(CACHES=TEST_CACHES, PASSWORD_HASHERS=FAST_HASHERS)
class CollaborationTestCase(APITestCase):
    """Common data: two businesses, two bloggers, an admin and campaigns."""

    def setUp(self) -> None:
        """Clean the test Redis database and create the data for every test."""
        cache.clear()
        user_model: Any = get_user_model()
        self.business = user_model.objects.create_user(
            email="business@test.local",
            full_name="Business One",
            password=PASSWORD,
            role=UserRole.BUSINESS,
        )
        self.other_business = user_model.objects.create_user(
            email="business2@test.local",
            full_name="Business Two",
            password=PASSWORD,
            role=UserRole.BUSINESS,
        )
        self.blogger = user_model.objects.create_user(
            email="blogger@test.local",
            full_name="Blogger One",
            password=PASSWORD,
            role=UserRole.BLOGGER,
        )
        self.other_blogger = user_model.objects.create_user(
            email="blogger2@test.local",
            full_name="Blogger Two",
            password=PASSWORD,
            role=UserRole.BLOGGER,
        )
        self.admin = user_model.objects.create_superuser(
            email="admin@test.local",
            full_name="Admin",
            password=PASSWORD,
        )
        self.niche = Niche.objects.create(name="Beauty", slug="beauty")
        self.campaign = self.make_campaign("Spring sale", CampaignStatus.ACTIVE)
        self.collaboration = Collaboration.objects.create(
            campaign=self.campaign,
            blogger=self.blogger,
            message="Hello",
            offered_price=Decimal("50000"),
        )

    def make_campaign(self, title: str, status: str) -> Campaign:
        """A campaign of the first business that lasts one month."""
        today = timezone.localdate()
        return Campaign.objects.create(
            business=self.business,
            niche=self.niche,
            title=title,
            platform=CampaignPlatform.INSTAGRAM,
            budget=Decimal("1000000"),
            start_date=today,
            end_date=today + timedelta(days=30),
            status=status,
        )

    def url(self, pk: int, action: str = "") -> str:
        """URL of one collaboration or of its action."""
        return f"{BASE_URL}/{pk}/{action}" if action else f"{BASE_URL}/{pk}"

    def as_user(self, user: Any) -> None:
        """Log in without a real token."""
        self.client.force_authenticate(user=user)

    def set_status(self, status: str) -> None:
        """Change the status of the main collaboration (and write history)."""
        self.collaboration.status = status
        self.collaboration.save()

    def history_row(self) -> CollaborationStatusHistory:
        """The first history row of the main collaboration."""
        return self.collaboration.status_history.order_by("id").first()


# ---------------- /collaborations ----------------


class ListTests(CollaborationTestCase):
    """GET collaborations."""

    def test_success_paginated_with_annotation(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(BASE_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertIn("total_pages", response.data)
        self.assertEqual(response.data["results"][0]["status_changes"], 1)

    def test_guest_401(self) -> None:
        self.assertEqual(self.client.get(BASE_URL).status_code, 401)

    def test_wrong_status_400(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(BASE_URL, {"status": "abc"})
        self.assertEqual(response.status_code, 400)

    def test_min_price_bigger_than_max_400(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(
            BASE_URL, {"min_price": "10", "max_price": "5"}
        )
        self.assertEqual(response.status_code, 400)

    def test_filters_and_ordering(self) -> None:
        campaign: Campaign = self.make_campaign("Winter", CampaignStatus.ACTIVE)
        Collaboration.objects.create(
            campaign=campaign, blogger=self.blogger, offered_price=Decimal("90000")
        )
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(
            BASE_URL, {"min_price": "60000", "ordering": "-offered_price"}
        )
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["offered_price"], "90000.00")

    def test_stranger_sees_nothing(self) -> None:
        self.as_user(self.other_blogger)
        self.assertEqual(self.client.get(BASE_URL).data["count"], 0)

    def test_no_n_plus_one(self) -> None:
        for title in ("A", "B", "C"):
            campaign: Campaign = self.make_campaign(title, CampaignStatus.ACTIVE)
            Collaboration.objects.create(
                campaign=campaign, blogger=self.blogger, offered_price=Decimal("1")
            )
        self.as_user(self.blogger)
        with self.assertNumQueries(2):
            response: DRFResponse = self.client.get(BASE_URL)
        self.assertEqual(response.data["count"], 4)


class CreateTests(CollaborationTestCase):
    """POST collaborations."""

    def test_success(self) -> None:
        campaign: Campaign = self.make_campaign("Summer", CampaignStatus.ACTIVE)
        self.as_user(self.blogger)
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            response: DRFResponse = self.client.post(
                BASE_URL,
                {"campaign": campaign.id, "offered_price": "70000"},
                format="json",
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["status"], CollaborationStatus.SENT)
        self.assertEqual(response.data["campaign"]["id"], campaign.id)
        self.assertEqual(len(response.data["history"]), 1)
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(get_incoming_count(self.business.id), 1)

    def test_business_403(self) -> None:
        self.as_user(self.business)
        response: DRFResponse = self.client.post(
            BASE_URL, {"campaign": self.campaign.id, "offered_price": "100"}
        )
        self.assertEqual(response.status_code, 403)

    def test_not_active_campaign_400(self) -> None:
        draft: Campaign = self.make_campaign("Draft", CampaignStatus.DRAFT)
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(
            BASE_URL, {"campaign": draft.id, "offered_price": "100"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("campaign", response.data)

    def test_second_application_400(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(
            BASE_URL, {"campaign": self.campaign.id, "offered_price": "100"}
        )
        self.assertEqual(response.status_code, 400)

    def test_negative_price_400(self) -> None:
        campaign: Campaign = self.make_campaign("Autumn", CampaignStatus.ACTIVE)
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(
            BASE_URL, {"campaign": campaign.id, "offered_price": "-1"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("offered_price", response.data)

    def test_guest_401(self) -> None:
        self.assertEqual(self.client.post(BASE_URL, {}).status_code, 401)

    def test_rate_limit_429(self) -> None:
        self.as_user(self.other_blogger)
        for _ in range(10):
            self.client.post(BASE_URL, {})
        response: DRFResponse = self.client.post(BASE_URL, {})
        self.assertEqual(response.status_code, 429)
        self.assertIn("Retry-After", response.headers)


class RetrieveTests(CollaborationTestCase):
    """GET collaborations/<pk>."""

    def test_success_with_nested_fields(self) -> None:
        self.as_user(self.business)
        response: DRFResponse = self.client.get(self.url(self.collaboration.id))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["campaign"]["title"], "Spring sale")
        self.assertEqual(response.data["history"][0]["new_status"], "sent")

    def test_stranger_403(self) -> None:
        self.as_user(self.other_business)
        response: DRFResponse = self.client.get(self.url(self.collaboration.id))
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.blogger)
        self.assertEqual(self.client.get(self.url(99999)).status_code, 404)

    def test_not_a_number_400(self) -> None:
        self.as_user(self.blogger)
        self.assertEqual(self.client.get(f"{BASE_URL}/abc").status_code, 400)

    def test_two_queries(self) -> None:
        self.as_user(self.blogger)
        with self.assertNumQueries(2):
            self.client.get(self.url(self.collaboration.id))


class UpdateTests(CollaborationTestCase):
    """PUT collaborations/<pk>."""

    def test_success(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.put(
            self.url(self.collaboration.id),
            {"message": "New", "offered_price": "60000"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["message"], "New")

    def test_missing_field_400(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.put(
            self.url(self.collaboration.id), {"message": "Hi"}
        )
        self.assertEqual(response.status_code, 400)

    def test_other_blogger_403(self) -> None:
        self.as_user(self.other_blogger)
        response: DRFResponse = self.client.put(
            self.url(self.collaboration.id), {"message": "x", "offered_price": "1"}
        )
        self.assertEqual(response.status_code, 403)

    def test_not_pending_403(self) -> None:
        self.set_status(CollaborationStatus.ACCEPTED)
        self.as_user(self.blogger)
        response: DRFResponse = self.client.put(
            self.url(self.collaboration.id), {"message": "x", "offered_price": "1"}
        )
        self.assertEqual(response.status_code, 403)


class PartialUpdateTests(CollaborationTestCase):
    """PATCH collaborations/<pk>."""

    def test_success(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.patch(
            self.url(self.collaboration.id), {"offered_price": "55000"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["offered_price"], "55000.00")

    def test_negative_price_400(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.patch(
            self.url(self.collaboration.id), {"offered_price": "-5"}
        )
        self.assertEqual(response.status_code, 400)

    def test_business_403(self) -> None:
        self.as_user(self.business)
        response: DRFResponse = self.client.patch(
            self.url(self.collaboration.id), {"message": "x"}
        )
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.patch(self.url(99999), {"message": "x"})
        self.assertEqual(response.status_code, 404)


class DestroyTests(CollaborationTestCase):
    """DELETE collaborations/<pk>."""

    def test_success_soft_delete(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.delete(self.url(self.collaboration.id))
        self.assertEqual(response.status_code, 204)
        self.collaboration.refresh_from_db()
        self.assertIsNotNone(self.collaboration.deleted_at)
        self.assertEqual(
            self.client.get(self.url(self.collaboration.id)).status_code, 404
        )

    def test_other_blogger_403(self) -> None:
        self.as_user(self.other_blogger)
        response: DRFResponse = self.client.delete(self.url(self.collaboration.id))
        self.assertEqual(response.status_code, 403)

    def test_not_pending_403(self) -> None:
        self.set_status(CollaborationStatus.ACCEPTED)
        self.as_user(self.blogger)
        response: DRFResponse = self.client.delete(self.url(self.collaboration.id))
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.blogger)
        self.assertEqual(self.client.delete(self.url(99999)).status_code, 404)

    def test_admin_deletes_any(self) -> None:
        self.set_status(CollaborationStatus.ACCEPTED)
        self.as_user(self.admin)
        response: DRFResponse = self.client.delete(self.url(self.collaboration.id))
        self.assertEqual(response.status_code, 204)


# ---------------- Change of status ----------------


class AcceptTests(CollaborationTestCase):
    """POST collaborations/<pk>/accept."""

    def test_success(self) -> None:
        self.as_user(self.business)
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            response: DRFResponse = self.client.post(
                self.url(self.collaboration.id, "accept")
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], CollaborationStatus.ACCEPTED)
        self.assertEqual(len(response.data["history"]), 2)
        self.assertEqual(len(callbacks), 2)

    def test_blogger_403(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(
            self.url(self.collaboration.id, "accept")
        )
        self.assertEqual(response.status_code, 403)

    def test_other_business_403(self) -> None:
        self.as_user(self.other_business)
        response: DRFResponse = self.client.post(
            self.url(self.collaboration.id, "accept")
        )
        self.assertEqual(response.status_code, 403)

    def test_twice_403(self) -> None:
        self.as_user(self.business)
        self.client.post(self.url(self.collaboration.id, "accept"))
        response: DRFResponse = self.client.post(
            self.url(self.collaboration.id, "accept")
        )
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.business)
        self.assertEqual(self.client.post(self.url(99999, "accept")).status_code, 404)


class RejectTests(CollaborationTestCase):
    """POST collaborations/<pk>/reject."""

    def test_success(self) -> None:
        self.as_user(self.business)
        response: DRFResponse = self.client.post(
            self.url(self.collaboration.id, "reject"), {"comment": "Too expensive"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], CollaborationStatus.REJECTED)
        self.assertEqual(response.data["history"][-1]["comment"], "Too expensive")

    def test_without_comment_400(self) -> None:
        self.as_user(self.business)
        response: DRFResponse = self.client.post(
            self.url(self.collaboration.id, "reject")
        )
        self.assertEqual(response.status_code, 400)

    def test_blogger_403(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(
            self.url(self.collaboration.id, "reject"), {"comment": "x"}
        )
        self.assertEqual(response.status_code, 403)

    def test_already_accepted_403(self) -> None:
        self.set_status(CollaborationStatus.ACCEPTED)
        self.as_user(self.business)
        response: DRFResponse = self.client.post(
            self.url(self.collaboration.id, "reject"), {"comment": "x"}
        )
        self.assertEqual(response.status_code, 403)


class WithdrawTests(CollaborationTestCase):
    """POST collaborations/<pk>/withdraw."""

    def test_success(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(
            self.url(self.collaboration.id, "withdraw")
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], CollaborationStatus.WITHDRAWN)

    def test_business_403(self) -> None:
        self.as_user(self.business)
        response: DRFResponse = self.client.post(
            self.url(self.collaboration.id, "withdraw")
        )
        self.assertEqual(response.status_code, 403)

    def test_other_blogger_403(self) -> None:
        self.as_user(self.other_blogger)
        response: DRFResponse = self.client.post(
            self.url(self.collaboration.id, "withdraw")
        )
        self.assertEqual(response.status_code, 403)

    def test_already_rejected_403(self) -> None:
        self.set_status(CollaborationStatus.REJECTED)
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(
            self.url(self.collaboration.id, "withdraw")
        )
        self.assertEqual(response.status_code, 403)


# ---------------- Lists for one side ----------------


class MyTests(CollaborationTestCase):
    """GET collaborations/my."""

    def test_success(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(f"{BASE_URL}/my")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)

    def test_business_403(self) -> None:
        self.as_user(self.business)
        self.assertEqual(self.client.get(f"{BASE_URL}/my").status_code, 403)

    def test_guest_401(self) -> None:
        self.assertEqual(self.client.get(f"{BASE_URL}/my").status_code, 401)

    def test_wrong_ordering_400(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(f"{BASE_URL}/my", {"ordering": "x"})
        self.assertEqual(response.status_code, 400)


class IncomingTests(CollaborationTestCase):
    """GET collaborations/incoming."""

    def test_success_resets_counter(self) -> None:
        cache.set(f"collaborations:incoming_count:{self.business.id}", 3)
        self.as_user(self.business)
        response: DRFResponse = self.client.get(f"{BASE_URL}/incoming")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(get_incoming_count(self.business.id), 0)

    def test_blogger_403(self) -> None:
        self.as_user(self.blogger)
        self.assertEqual(self.client.get(f"{BASE_URL}/incoming").status_code, 403)

    def test_guest_401(self) -> None:
        self.assertEqual(self.client.get(f"{BASE_URL}/incoming").status_code, 401)

    def test_wrong_campaign_400(self) -> None:
        self.as_user(self.business)
        response: DRFResponse = self.client.get(
            f"{BASE_URL}/incoming", {"campaign": "0"}
        )
        self.assertEqual(response.status_code, 400)


class IncomingCountTests(CollaborationTestCase):
    """GET collaborations/incoming-count."""

    def test_success_from_redis(self) -> None:
        cache.set(f"collaborations:incoming_count:{self.business.id}", 3)
        self.as_user(self.business)
        with self.assertNumQueries(0):
            response: DRFResponse = self.client.get(f"{BASE_URL}/incoming-count")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 3)

    def test_blogger_403(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(f"{BASE_URL}/incoming-count")
        self.assertEqual(response.status_code, 403)

    def test_guest_401(self) -> None:
        response: DRFResponse = self.client.get(f"{BASE_URL}/incoming-count")
        self.assertEqual(response.status_code, 401)

    def test_rate_limit_429(self) -> None:
        self.as_user(self.business)
        for _ in range(30):
            self.client.get(f"{BASE_URL}/incoming-count")
        response: DRFResponse = self.client.get(f"{BASE_URL}/incoming-count")
        self.assertEqual(response.status_code, 429)


class HistoryTests(CollaborationTestCase):
    """GET collaborations/<pk>/history."""

    def test_success_cached_and_cleared(self) -> None:
        self.as_user(self.blogger)
        url: str = self.url(self.collaboration.id, "history")
        response: DRFResponse = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        with self.assertNumQueries(1):
            self.client.get(url)
        self.as_user(self.business)
        self.client.post(self.url(self.collaboration.id, "accept"))
        self.assertEqual(len(self.client.get(url).data), 2)

    def test_stranger_403(self) -> None:
        self.as_user(self.other_blogger)
        response: DRFResponse = self.client.get(
            self.url(self.collaboration.id, "history")
        )
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.blogger)
        self.assertEqual(self.client.get(self.url(99999, "history")).status_code, 404)

    def test_guest_401(self) -> None:
        response: DRFResponse = self.client.get(
            self.url(self.collaboration.id, "history")
        )
        self.assertEqual(response.status_code, 401)


# ---------------- /status-history ----------------


class HistoryListTests(CollaborationTestCase):
    """GET status-history."""

    def test_success(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(
            HISTORY_URL, {"collaboration": self.collaboration.id}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)

    def test_guest_401(self) -> None:
        self.assertEqual(self.client.get(HISTORY_URL).status_code, 401)

    def test_wrong_collaboration_400(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(HISTORY_URL, {"collaboration": "x"})
        self.assertEqual(response.status_code, 400)

    def test_wrong_status_400(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(HISTORY_URL, {"new_status": "x"})
        self.assertEqual(response.status_code, 400)

    def test_stranger_sees_nothing(self) -> None:
        self.as_user(self.other_blogger)
        self.assertEqual(self.client.get(HISTORY_URL).data["count"], 0)


class HistoryRetrieveTests(CollaborationTestCase):
    """GET status-history/<pk>."""

    def test_success(self) -> None:
        self.as_user(self.business)
        response: DRFResponse = self.client.get(
            f"{HISTORY_URL}/{self.history_row().id}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["new_status"], CollaborationStatus.SENT)

    def test_stranger_403(self) -> None:
        self.as_user(self.other_blogger)
        response: DRFResponse = self.client.get(
            f"{HISTORY_URL}/{self.history_row().id}"
        )
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.blogger)
        self.assertEqual(self.client.get(f"{HISTORY_URL}/99999").status_code, 404)

    def test_guest_401(self) -> None:
        response: DRFResponse = self.client.get(
            f"{HISTORY_URL}/{self.history_row().id}"
        )
        self.assertEqual(response.status_code, 401)


class HistoryCreateTests(CollaborationTestCase):
    """POST status-history (admin only)."""

    def data(self) -> dict[str, Any]:
        """A correct row."""
        return {
            "collaboration": self.collaboration.id,
            "old_status": "sent",
            "new_status": "accepted",
            "comment": "fixed by admin",
        }

    def test_success(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.post(HISTORY_URL, self.data())
        self.assertEqual(response.status_code, 201)

    def test_participant_403(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(HISTORY_URL, self.data())
        self.assertEqual(response.status_code, 403)

    def test_wrong_status_400(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.post(
            HISTORY_URL, {**self.data(), "new_status": "x"}
        )
        self.assertEqual(response.status_code, 400)

    def test_guest_401(self) -> None:
        self.assertEqual(self.client.post(HISTORY_URL, self.data()).status_code, 401)


class HistoryUpdateTests(CollaborationTestCase):
    """PUT and PATCH status-history/<pk> (admin only)."""

    def test_put_success(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.put(
            f"{HISTORY_URL}/{self.history_row().id}",
            {
                "collaboration": self.collaboration.id,
                "old_status": "",
                "new_status": "sent",
                "comment": "checked",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["comment"], "checked")

    def test_patch_success(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.patch(
            f"{HISTORY_URL}/{self.history_row().id}", {"comment": "ok"}
        )
        self.assertEqual(response.status_code, 200)

    def test_participant_403(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.patch(
            f"{HISTORY_URL}/{self.history_row().id}", {"comment": "x"}
        )
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.patch(
            f"{HISTORY_URL}/99999", {"comment": "x"}
        )
        self.assertEqual(response.status_code, 404)

    def test_wrong_status_400(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.patch(
            f"{HISTORY_URL}/{self.history_row().id}", {"new_status": "x"}
        )
        self.assertEqual(response.status_code, 400)

    def test_put_missing_field_400(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.put(
            f"{HISTORY_URL}/{self.history_row().id}", {"comment": "x"}
        )
        self.assertEqual(response.status_code, 400)


class HistoryDestroyTests(CollaborationTestCase):
    """DELETE status-history/<pk> (admin only)."""

    def test_success_soft_delete(self) -> None:
        row: CollaborationStatusHistory = self.history_row()
        self.as_user(self.admin)
        response: DRFResponse = self.client.delete(f"{HISTORY_URL}/{row.id}")
        self.assertEqual(response.status_code, 204)
        row.refresh_from_db()
        self.assertIsNotNone(row.deleted_at)

    def test_participant_403(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.delete(
            f"{HISTORY_URL}/{self.history_row().id}"
        )
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.admin)
        self.assertEqual(self.client.delete(f"{HISTORY_URL}/99999").status_code, 404)

    def test_guest_401(self) -> None:
        response: DRFResponse = self.client.delete(
            f"{HISTORY_URL}/{self.history_row().id}"
        )
        self.assertEqual(response.status_code, 401)


# ---------------- Celery tasks and seed ----------------


class TaskTests(CollaborationTestCase):
    """Celery tasks called as normal functions."""

    def test_status_email_to_blogger(self) -> None:
        self.set_status(CollaborationStatus.ACCEPTED)
        notify_blogger_status_changed(self.collaboration.id)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Spring sale", mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, [self.blogger.email])

    def test_contract_draft_is_created_once(self) -> None:
        self.set_status(CollaborationStatus.ACCEPTED)
        first: int | None = create_contract_draft(self.collaboration.id)
        second: int | None = create_contract_draft(self.collaboration.id)
        self.assertIsNotNone(first)
        self.assertEqual(first, second)

    def test_no_contract_for_sent(self) -> None:
        self.assertIsNone(create_contract_draft(self.collaboration.id))

    def test_expire_stale(self) -> None:
        old: Any = timezone.now() - timedelta(days=8)
        Collaboration.objects.filter(pk=self.collaboration.pk).update(created_at=old)
        self.assertEqual(expire_stale_collaborations(), 1)
        self.collaboration.refresh_from_db()
        self.assertEqual(self.collaboration.status, CollaborationStatus.EXPIRED)
        self.assertEqual(self.collaboration.status_history.count(), 2)


class SeedTests(CollaborationTestCase):
    """The management command fills both models."""

    def test_seed_fills_both_models(self) -> None:
        call_command("seed_collaborations", 1, verbosity=0)
        new: Collaboration = Collaboration.objects.get(blogger=self.other_blogger)
        self.assertEqual(new.status, CollaborationStatus.ACCEPTED)
        statuses: list[str] = list(
            new.status_history.order_by("id").values_list("new_status", flat=True)
        )
        self.assertEqual(statuses, ["sent", "accepted"])

    def test_zero_count_is_error(self) -> None:
        with self.assertRaises(CommandError):
            call_command("seed_collaborations", 0, verbosity=0)
