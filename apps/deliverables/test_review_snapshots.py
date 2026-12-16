"""Tests of reviews and snapshots (task C3): 1 success + 3 errors per endpoint."""

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.response import Response as DRFResponse
from rest_framework.test import APITestCase

from apps.campaigns.models import Campaign, CampaignPlatform, CampaignStatus
from apps.collaborations.models import Collaboration, CollaborationStatus
from apps.contracts.models import Contract, ContractStatus
from apps.deliverables.models import Deliverable, DeliverableStatsSnapshot, Review
from apps.users.models import Niche, UserRole

REVIEWS_URL = "/api/deliverables/v1/reviews"
SNAPSHOTS_URL = "/api/deliverables/v1/snapshots"
TEST_CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": "redis://localhost:6379/15",
    }
}
FAST_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
PASSWORD = "TestPass123!"


@override_settings(CACHES=TEST_CACHES, PASSWORD_HASHERS=FAST_HASHERS)
class ReviewSnapshotTestCase(APITestCase):
    """A completed contract between a business and a blogger, with one post."""

    def setUp(self) -> None:
        """Clean the test Redis database and create the data for every test."""
        cache.clear()
        user_model: Any = get_user_model()
        self.business = user_model.objects.create_user(
            email="business@test.local",
            full_name="Business",
            password=PASSWORD,
            role=UserRole.BUSINESS,
        )
        self.blogger = user_model.objects.create_user(
            email="blogger@test.local",
            full_name="Blogger",
            password=PASSWORD,
            role=UserRole.BLOGGER,
        )
        self.stranger = user_model.objects.create_user(
            email="stranger@test.local",
            full_name="Stranger",
            password=PASSWORD,
            role=UserRole.BLOGGER,
        )
        self.admin = user_model.objects.create_superuser(
            email="admin@test.local",
            full_name="Admin",
            password=PASSWORD,
        )
        today: date = timezone.localdate()
        campaign: Campaign = Campaign.objects.create(
            business=self.business,
            niche=Niche.objects.create(name="Food", slug="food"),
            title="Burger week",
            platform=CampaignPlatform.INSTAGRAM,
            budget=Decimal("500000"),
            start_date=today,
            end_date=today + timedelta(days=30),
            status=CampaignStatus.ACTIVE,
        )
        collaboration: Collaboration = Collaboration.objects.create(
            campaign=campaign,
            blogger=self.blogger,
            offered_price=Decimal("100000"),
            status=CollaborationStatus.ACCEPTED,
        )
        self.contract: Contract = Contract.objects.create(
            collaboration=collaboration,
            total_amount=Decimal("100000"),
            deadline=today + timedelta(days=30),
            status=ContractStatus.COMPLETED,
        )
        self.deliverable: Deliverable = Deliverable.objects.create(
            contract=self.contract,
            post_url="https://instagram.com/p/test",
            published_at=timezone.now(),
        )
        self.snapshot: DeliverableStatsSnapshot = (
            DeliverableStatsSnapshot.objects.create(
                deliverable=self.deliverable, date=today, views=100, likes=10
            )
        )

    def as_user(self, user: Any) -> None:
        """Log in without a real token."""
        self.client.force_authenticate(user=user)

    def make_review(self) -> Review:
        """The business reviews the blogger."""
        return Review.objects.create(
            contract=self.contract,
            author=self.business,
            target=self.blogger,
            rating=5,
            comment="Great",
        )


# ---------------- /reviews ----------------


class ReviewListTests(ReviewSnapshotTestCase):
    """GET reviews."""

    def test_success(self) -> None:
        self.make_review()
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(REVIEWS_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)

    def test_guest_401(self) -> None:
        self.assertEqual(self.client.get(REVIEWS_URL).status_code, 401)

    def test_stranger_sees_nothing(self) -> None:
        self.make_review()
        self.as_user(self.stranger)
        self.assertEqual(self.client.get(REVIEWS_URL).data["count"], 0)

    def test_deleted_review_is_hidden(self) -> None:
        self.make_review().delete()
        self.as_user(self.blogger)
        self.assertEqual(self.client.get(REVIEWS_URL).data["count"], 0)


class ReviewCreateTests(ReviewSnapshotTestCase):
    """POST reviews."""

    def test_success(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(
            REVIEWS_URL, {"contract": self.contract.id, "rating": 4, "comment": "OK"}
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["author"], self.blogger.id)
        self.assertEqual(response.data["target"], self.business.id)

    def test_contract_not_completed_400(self) -> None:
        Contract.objects.filter(pk=self.contract.pk).update(
            status=ContractStatus.IN_PROGRESS
        )
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(
            REVIEWS_URL, {"contract": self.contract.id, "rating": 4}
        )
        self.assertEqual(response.status_code, 400)

    def test_not_my_contract_400(self) -> None:
        self.as_user(self.stranger)
        response: DRFResponse = self.client.post(
            REVIEWS_URL, {"contract": self.contract.id, "rating": 4}
        )
        self.assertEqual(response.status_code, 400)

    def test_rating_out_of_range_400(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(
            REVIEWS_URL, {"contract": self.contract.id, "rating": 6}
        )
        self.assertEqual(response.status_code, 400)

    def test_second_review_400(self) -> None:
        self.make_review()
        self.as_user(self.business)
        response: DRFResponse = self.client.post(
            REVIEWS_URL, {"contract": self.contract.id, "rating": 3}
        )
        self.assertEqual(response.status_code, 400)

    def test_guest_401(self) -> None:
        self.assertEqual(self.client.post(REVIEWS_URL, {}).status_code, 401)


class ReviewRetrieveTests(ReviewSnapshotTestCase):
    """GET reviews/<pk>."""

    def test_success(self) -> None:
        review: Review = self.make_review()
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(f"{REVIEWS_URL}/{review.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["rating"], 5)

    def test_stranger_403(self) -> None:
        review: Review = self.make_review()
        self.as_user(self.stranger)
        response: DRFResponse = self.client.get(f"{REVIEWS_URL}/{review.id}")
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.blogger)
        self.assertEqual(self.client.get(f"{REVIEWS_URL}/99999").status_code, 404)

    def test_not_a_number_400(self) -> None:
        self.as_user(self.blogger)
        self.assertEqual(self.client.get(f"{REVIEWS_URL}/abc").status_code, 400)


class ReviewUpdateTests(ReviewSnapshotTestCase):
    """PUT and PATCH reviews/<pk>."""

    def test_put_success(self) -> None:
        review: Review = self.make_review()
        self.as_user(self.business)
        response: DRFResponse = self.client.put(
            f"{REVIEWS_URL}/{review.id}", {"rating": 3, "comment": "Changed"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["rating"], 3)

    def test_patch_success(self) -> None:
        review: Review = self.make_review()
        self.as_user(self.business)
        response: DRFResponse = self.client.patch(
            f"{REVIEWS_URL}/{review.id}", {"comment": "Only text"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["comment"], "Only text")

    def test_not_author_403(self) -> None:
        review: Review = self.make_review()
        self.as_user(self.blogger)
        response: DRFResponse = self.client.patch(
            f"{REVIEWS_URL}/{review.id}", {"rating": 1}
        )
        self.assertEqual(response.status_code, 403)

    def test_wrong_rating_400(self) -> None:
        review: Review = self.make_review()
        self.as_user(self.business)
        response: DRFResponse = self.client.patch(
            f"{REVIEWS_URL}/{review.id}", {"rating": 0}
        )
        self.assertEqual(response.status_code, 400)

    def test_put_missing_field_400(self) -> None:
        review: Review = self.make_review()
        self.as_user(self.business)
        response: DRFResponse = self.client.put(
            f"{REVIEWS_URL}/{review.id}", {"comment": "no rating"}
        )
        self.assertEqual(response.status_code, 400)

    def test_unknown_404(self) -> None:
        self.as_user(self.business)
        response: DRFResponse = self.client.patch(f"{REVIEWS_URL}/99999", {"rating": 1})
        self.assertEqual(response.status_code, 404)


class ReviewDestroyTests(ReviewSnapshotTestCase):
    """DELETE reviews/<pk>."""

    def test_success_soft_delete(self) -> None:
        review: Review = self.make_review()
        self.as_user(self.business)
        response: DRFResponse = self.client.delete(f"{REVIEWS_URL}/{review.id}")
        self.assertEqual(response.status_code, 204)
        review.refresh_from_db()
        self.assertIsNotNone(review.deleted_at)

    def test_not_author_403(self) -> None:
        review: Review = self.make_review()
        self.as_user(self.blogger)
        response: DRFResponse = self.client.delete(f"{REVIEWS_URL}/{review.id}")
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.business)
        self.assertEqual(self.client.delete(f"{REVIEWS_URL}/99999").status_code, 404)

    def test_guest_401(self) -> None:
        review: Review = self.make_review()
        response: DRFResponse = self.client.delete(f"{REVIEWS_URL}/{review.id}")
        self.assertEqual(response.status_code, 401)


# ---------------- /snapshots ----------------


class SnapshotListTests(ReviewSnapshotTestCase):
    """GET snapshots."""

    def test_success(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(
            SNAPSHOTS_URL, {"deliverable": self.deliverable.id}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)

    def test_guest_401(self) -> None:
        self.assertEqual(self.client.get(SNAPSHOTS_URL).status_code, 401)

    def test_stranger_sees_nothing(self) -> None:
        self.as_user(self.stranger)
        self.assertEqual(self.client.get(SNAPSHOTS_URL).data["count"], 0)

    def test_other_deliverable_filter_is_empty(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.get(SNAPSHOTS_URL, {"deliverable": 99999})
        self.assertEqual(response.data["count"], 0)


class SnapshotCreateTests(ReviewSnapshotTestCase):
    """POST snapshots (admin only)."""

    def data(self) -> dict[str, Any]:
        """A snapshot for tomorrow."""
        tomorrow: date = timezone.localdate() + timedelta(days=1)
        return {
            "deliverable": self.deliverable.id,
            "date": tomorrow.isoformat(),
            "views": 150,
            "likes": 15,
            "comments": 2,
        }

    def test_success(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.post(SNAPSHOTS_URL, self.data())
        self.assertEqual(response.status_code, 201)

    def test_participant_403(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.post(SNAPSHOTS_URL, self.data())
        self.assertEqual(response.status_code, 403)

    def test_same_day_400(self) -> None:
        self.as_user(self.admin)
        data: dict[str, Any] = {**self.data(), "date": self.snapshot.date.isoformat()}
        response: DRFResponse = self.client.post(SNAPSHOTS_URL, data)
        self.assertEqual(response.status_code, 400)

    def test_negative_views_400(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.post(
            SNAPSHOTS_URL, {**self.data(), "views": -1}
        )
        self.assertEqual(response.status_code, 400)

    def test_guest_401(self) -> None:
        self.assertEqual(self.client.post(SNAPSHOTS_URL, self.data()).status_code, 401)


class SnapshotRetrieveTests(ReviewSnapshotTestCase):
    """GET snapshots/<pk>."""

    def test_success(self) -> None:
        self.as_user(self.business)
        response: DRFResponse = self.client.get(f"{SNAPSHOTS_URL}/{self.snapshot.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["views"], 100)

    def test_stranger_403(self) -> None:
        self.as_user(self.stranger)
        response: DRFResponse = self.client.get(f"{SNAPSHOTS_URL}/{self.snapshot.id}")
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.blogger)
        self.assertEqual(self.client.get(f"{SNAPSHOTS_URL}/99999").status_code, 404)

    def test_guest_401(self) -> None:
        response: DRFResponse = self.client.get(f"{SNAPSHOTS_URL}/{self.snapshot.id}")
        self.assertEqual(response.status_code, 401)


class SnapshotUpdateTests(ReviewSnapshotTestCase):
    """PUT and PATCH snapshots/<pk> (admin only)."""

    def test_put_success(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.put(
            f"{SNAPSHOTS_URL}/{self.snapshot.id}",
            {
                "deliverable": self.deliverable.id,
                "date": self.snapshot.date.isoformat(),
                "views": 500,
                "likes": 50,
                "comments": 5,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["views"], 500)

    def test_patch_success(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.patch(
            f"{SNAPSHOTS_URL}/{self.snapshot.id}", {"likes": 20}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["likes"], 20)

    def test_participant_403(self) -> None:
        self.as_user(self.blogger)
        response: DRFResponse = self.client.patch(
            f"{SNAPSHOTS_URL}/{self.snapshot.id}", {"likes": 20}
        )
        self.assertEqual(response.status_code, 403)

    def test_negative_likes_400(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.patch(
            f"{SNAPSHOTS_URL}/{self.snapshot.id}", {"likes": -5}
        )
        self.assertEqual(response.status_code, 400)

    def test_unknown_404(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.patch(
            f"{SNAPSHOTS_URL}/99999", {"likes": 1}
        )
        self.assertEqual(response.status_code, 404)


class SnapshotDestroyTests(ReviewSnapshotTestCase):
    """DELETE snapshots/<pk> (admin only)."""

    def test_success_soft_delete(self) -> None:
        self.as_user(self.admin)
        response: DRFResponse = self.client.delete(
            f"{SNAPSHOTS_URL}/{self.snapshot.id}"
        )
        self.assertEqual(response.status_code, 204)
        self.snapshot.refresh_from_db()
        self.assertIsNotNone(self.snapshot.deleted_at)

    def test_participant_403(self) -> None:
        self.as_user(self.business)
        response: DRFResponse = self.client.delete(
            f"{SNAPSHOTS_URL}/{self.snapshot.id}"
        )
        self.assertEqual(response.status_code, 403)

    def test_unknown_404(self) -> None:
        self.as_user(self.admin)
        self.assertEqual(self.client.delete(f"{SNAPSHOTS_URL}/99999").status_code, 404)

    def test_guest_401(self) -> None:
        response: DRFResponse = self.client.delete(
            f"{SNAPSHOTS_URL}/{self.snapshot.id}"
        )
        self.assertEqual(response.status_code, 401)
