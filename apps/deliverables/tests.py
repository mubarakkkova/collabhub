"""Tests of the deliverables app: posts, growth and analytics.

Every endpoint has 1 success test and 3 error tests.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.campaigns.models import Campaign, CampaignStatus
from apps.collaborations.models import Collaboration, CollaborationStatus
from apps.contracts.models import Contract, ContractStatus
from apps.deliverables.models import Deliverable, DeliverableStatsSnapshot
from apps.users.models import CustomUser, Niche, UserRole

POSTS_URL = "/api/deliverables/v1/deliverables"
CONTRACT_ANALYTICS_URL = "/api/deliverables/v1/analytics/contracts"
BLOGGER_ANALYTICS_URL = "/api/deliverables/v1/analytics/bloggers"
PASSWORD = "Collab12345"
# while tests run, the cache lives in memory, so Redis stays untouched
TEST_CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


@override_settings(CACHES=TEST_CACHES)
class DeliverablesTestBase(APITestCase):
    """Users, a contract in progress and one submitted post for every test."""

    @classmethod
    def setUpTestData(cls) -> None:
        """Create the data once for all tests of the class."""
        cls.business = CustomUser.objects.create_user(
            email="business@test.kz",
            full_name="Test Business",
            password=PASSWORD,
            role=UserRole.BUSINESS,
        )
        cls.blogger = CustomUser.objects.create_user(
            email="blogger@test.kz",
            full_name="Test Blogger",
            password=PASSWORD,
            role=UserRole.BLOGGER,
        )
        cls.stranger = CustomUser.objects.create_user(
            email="stranger@test.kz",
            full_name="Other Blogger",
            password=PASSWORD,
            role=UserRole.BLOGGER,
        )
        niche = Niche.objects.create(name="Food", slug="food")
        campaign = Campaign.objects.create(
            business=cls.business,
            niche=niche,
            title="Summer promo",
            platform="instagram",
            budget=Decimal("100000.00"),
            start_date=date.today(),
            end_date=date.today() + timedelta(days=30),
            status=CampaignStatus.ACTIVE,
        )
        collaboration = Collaboration.objects.create(
            campaign=campaign,
            blogger=cls.blogger,
            offered_price=Decimal("50000.00"),
            status=CollaborationStatus.ACCEPTED,
        )
        cls.contract = Contract.objects.create(
            collaboration=collaboration,
            total_amount=Decimal("50000.00"),
            deadline=date.today() + timedelta(days=14),
            status=ContractStatus.IN_PROGRESS,
        )
        cls.post = Deliverable.objects.create(
            contract=cls.contract,
            post_url="https://instagram.com/p/first",
            published_at=timezone.now(),
            views=1000,
            likes=100,
            comments=10,
        )

    def setUp(self) -> None:
        """Empty cache before every test, so the rate limit starts from 0."""
        cache.clear()

    def login(self, user: CustomUser) -> None:
        """Send the next requests as this user."""
        self.client.force_authenticate(user=user)

    def post_url(self, post_id: int | str, action: str = "") -> str:
        """URL of one post, or of its action: approve, request-changes, growth."""
        if action:
            return f"{POSTS_URL}/{post_id}/{action}"
        return f"{POSTS_URL}/{post_id}"

    def set_post_status(self, status: str) -> None:
        """Put the post into another status before the request."""
        self.post.status = status
        self.post.save(update_fields=["status"])


class DeliverableListTests(DeliverablesTestBase):
    """GET /deliverables"""

    def test_list_success(self) -> None:
        self.login(self.blogger)
        response = self.client.get(POSTS_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertIn("total_pages", response.data)

    def test_list_without_token(self) -> None:
        response = self.client.get(POSTS_URL)
        self.assertEqual(response.status_code, 401)

    def test_list_wrong_token(self) -> None:
        self.client.credentials(HTTP_AUTHORIZATION="JWT wrong-token")
        response = self.client.get(POSTS_URL)
        self.assertEqual(response.status_code, 401)

    def test_list_stranger_sees_nothing(self) -> None:
        self.login(self.stranger)
        response = self.client.get(POSTS_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)


class DeliverableCreateTests(DeliverablesTestBase):
    """POST /deliverables"""

    def new_post(self, **changes: object) -> dict:
        """Body of a new post; changes replace the default values."""
        data = {
            "contract": self.contract.id,
            "post_url": "https://instagram.com/p/second",
            "published_at": timezone.now().isoformat(),
            "views": 500,
            "likes": 50,
            "comments": 5,
        }
        data.update(changes)
        return data

    def test_create_success(self) -> None:
        self.login(self.blogger)
        response = self.client.post(POSTS_URL, self.new_post(), format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["status"], Deliverable.Status.SUBMITTED)

    def test_create_by_business(self) -> None:
        self.login(self.business)
        response = self.client.post(POSTS_URL, self.new_post(), format="json")
        self.assertEqual(response.status_code, 403)

    def test_create_same_url_twice(self) -> None:
        self.login(self.blogger)
        data = self.new_post(post_url=self.post.post_url)
        response = self.client.post(POSTS_URL, data, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("post_url", response.data)

    def test_create_not_my_contract(self) -> None:
        self.login(self.stranger)
        response = self.client.post(POSTS_URL, self.new_post(), format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("contract", response.data)


class DeliverableRetrieveTests(DeliverablesTestBase):
    """GET /deliverables/<id>"""

    def test_retrieve_success(self) -> None:
        self.login(self.business)
        response = self.client.get(self.post_url(self.post.id))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["engagement"], 110)

    def test_retrieve_stranger(self) -> None:
        self.login(self.stranger)
        response = self.client.get(self.post_url(self.post.id))
        self.assertEqual(response.status_code, 403)

    def test_retrieve_not_found(self) -> None:
        self.login(self.blogger)
        response = self.client.get(self.post_url(99999))
        self.assertEqual(response.status_code, 404)

    def test_retrieve_id_not_number(self) -> None:
        self.login(self.blogger)
        response = self.client.get(self.post_url("abc"))
        self.assertEqual(response.status_code, 400)


class DeliverableUpdateTests(DeliverablesTestBase):
    """PUT /deliverables/<id>"""

    def full_post(self) -> dict:
        """All fields of the post for PUT."""
        return {
            "post_url": "https://instagram.com/p/fixed",
            "published_at": timezone.now().isoformat(),
            "views": 2000,
            "likes": 200,
            "comments": 20,
        }

    def test_put_success(self) -> None:
        self.login(self.blogger)
        url = self.post_url(self.post.id)
        response = self.client.put(url, self.full_post(), format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["views"], 2000)

    def test_put_by_business(self) -> None:
        self.login(self.business)
        url = self.post_url(self.post.id)
        response = self.client.put(url, self.full_post(), format="json")
        self.assertEqual(response.status_code, 403)

    def test_put_approved_post(self) -> None:
        self.set_post_status(Deliverable.Status.APPROVED)
        self.login(self.blogger)
        url = self.post_url(self.post.id)
        response = self.client.put(url, self.full_post(), format="json")
        self.assertEqual(response.status_code, 400)

    def test_put_without_fields(self) -> None:
        self.login(self.blogger)
        url = self.post_url(self.post.id)
        response = self.client.put(url, {}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("post_url", response.data)


class DeliverablePartialUpdateTests(DeliverablesTestBase):
    """PATCH /deliverables/<id>"""

    def test_patch_success(self) -> None:
        self.set_post_status(Deliverable.Status.NEEDS_CHANGES)
        self.login(self.blogger)
        url = self.post_url(self.post.id)
        response = self.client.patch(url, {"likes": 300}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["likes"], 300)
        # the fixed post goes back to the business for checking
        self.assertEqual(response.data["status"], Deliverable.Status.SUBMITTED)

    def test_patch_stranger(self) -> None:
        self.login(self.stranger)
        url = self.post_url(self.post.id)
        response = self.client.patch(url, {"likes": 300}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_patch_negative_views(self) -> None:
        self.login(self.blogger)
        url = self.post_url(self.post.id)
        response = self.client.patch(url, {"views": -5}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("views", response.data)

    def test_patch_without_token(self) -> None:
        url = self.post_url(self.post.id)
        response = self.client.patch(url, {"likes": 300}, format="json")
        self.assertEqual(response.status_code, 401)


class DeliverableDestroyTests(DeliverablesTestBase):
    """DELETE /deliverables/<id>"""

    def test_delete_success(self) -> None:
        self.login(self.blogger)
        response = self.client.delete(self.post_url(self.post.id))
        self.assertEqual(response.status_code, 204)
        self.post.refresh_from_db()
        self.assertIsNotNone(self.post.deleted_at)

    def test_delete_approved_post(self) -> None:
        self.set_post_status(Deliverable.Status.APPROVED)
        self.login(self.blogger)
        response = self.client.delete(self.post_url(self.post.id))
        self.assertEqual(response.status_code, 400)

    def test_delete_by_business(self) -> None:
        self.login(self.business)
        response = self.client.delete(self.post_url(self.post.id))
        self.assertEqual(response.status_code, 403)

    def test_delete_not_found(self) -> None:
        self.login(self.blogger)
        response = self.client.delete(self.post_url(99999))
        self.assertEqual(response.status_code, 404)


class DeliverableApproveTests(DeliverablesTestBase):
    """POST /deliverables/<id>/approve"""

    def test_approve_success(self) -> None:
        self.login(self.business)
        url = self.post_url(self.post.id, "approve")
        response = self.client.post(url, {"comment": "Great"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], Deliverable.Status.APPROVED)

    def test_approve_by_blogger(self) -> None:
        self.login(self.blogger)
        url = self.post_url(self.post.id, "approve")
        response = self.client.post(url, {}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_approve_twice(self) -> None:
        self.set_post_status(Deliverable.Status.APPROVED)
        self.login(self.business)
        url = self.post_url(self.post.id, "approve")
        response = self.client.post(url, {}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_approve_not_found(self) -> None:
        self.login(self.business)
        url = self.post_url(99999, "approve")
        response = self.client.post(url, {}, format="json")
        self.assertEqual(response.status_code, 404)


class DeliverableRequestChangesTests(DeliverablesTestBase):
    """POST /deliverables/<id>/request-changes"""

    def test_request_changes_success(self) -> None:
        self.login(self.business)
        url = self.post_url(self.post.id, "request-changes")
        data = {"comment": "Add the link to our shop"}
        response = self.client.post(url, data, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], Deliverable.Status.NEEDS_CHANGES)

    def test_request_changes_without_comment(self) -> None:
        self.login(self.business)
        url = self.post_url(self.post.id, "request-changes")
        response = self.client.post(url, {}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("comment", response.data)

    def test_request_changes_by_blogger(self) -> None:
        self.login(self.blogger)
        url = self.post_url(self.post.id, "request-changes")
        response = self.client.post(url, {"comment": "Fix"}, format="json")
        self.assertEqual(response.status_code, 403)

    def test_request_changes_approved_post(self) -> None:
        self.set_post_status(Deliverable.Status.APPROVED)
        self.login(self.business)
        url = self.post_url(self.post.id, "request-changes")
        response = self.client.post(url, {"comment": "Fix"}, format="json")
        self.assertEqual(response.status_code, 400)


class DeliverableGrowthTests(DeliverablesTestBase):
    """GET /deliverables/<id>/growth"""

    def test_growth_success(self) -> None:
        yesterday = date.today() - timedelta(days=1)
        DeliverableStatsSnapshot.objects.create(
            deliverable=self.post, date=yesterday, views=400, likes=40
        )
        DeliverableStatsSnapshot.objects.create(
            deliverable=self.post, date=date.today(), views=1000, likes=100
        )
        self.login(self.blogger)
        response = self.client.get(self.post_url(self.post.id, "growth"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 2)
        # the first day has nothing to compare with, the second day grew by 600
        self.assertIsNone(response.data[0]["views_gain"])
        self.assertEqual(response.data[1]["views_gain"], 600)

    def test_growth_without_token(self) -> None:
        response = self.client.get(self.post_url(self.post.id, "growth"))
        self.assertEqual(response.status_code, 401)

    def test_growth_stranger(self) -> None:
        self.login(self.stranger)
        response = self.client.get(self.post_url(self.post.id, "growth"))
        self.assertEqual(response.status_code, 403)

    def test_growth_not_found(self) -> None:
        self.login(self.blogger)
        response = self.client.get(self.post_url(99999, "growth"))
        self.assertEqual(response.status_code, 404)


class ContractAnalyticsTests(DeliverablesTestBase):
    """GET /analytics/contracts/<id>"""

    def test_contract_analytics_success(self) -> None:
        self.login(self.business)
        response = self.client.get(f"{CONTRACT_ANALYTICS_URL}/{self.contract.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["posts_total"], 1)
        # (100 likes + 10 comments) / 1000 views = 11 %
        self.assertEqual(response.data["engagement_rate"], 11.0)

    def test_contract_analytics_stranger(self) -> None:
        self.login(self.stranger)
        response = self.client.get(f"{CONTRACT_ANALYTICS_URL}/{self.contract.id}")
        self.assertEqual(response.status_code, 403)

    def test_contract_analytics_not_found(self) -> None:
        self.login(self.business)
        response = self.client.get(f"{CONTRACT_ANALYTICS_URL}/99999")
        self.assertEqual(response.status_code, 404)

    def test_contract_analytics_without_token(self) -> None:
        response = self.client.get(f"{CONTRACT_ANALYTICS_URL}/{self.contract.id}")
        self.assertEqual(response.status_code, 401)


class BloggerAnalyticsTests(DeliverablesTestBase):
    """GET /analytics/bloggers/<id>"""

    def test_blogger_analytics_success(self) -> None:
        self.login(self.business)
        response = self.client.get(f"{BLOGGER_ANALYTICS_URL}/{self.blogger.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["posts_total"], 1)
        self.assertEqual(response.data["full_name"], "Test Blogger")

    def test_blogger_analytics_of_business(self) -> None:
        self.login(self.business)
        response = self.client.get(f"{BLOGGER_ANALYTICS_URL}/{self.business.id}")
        self.assertEqual(response.status_code, 404)

    def test_blogger_analytics_id_not_number(self) -> None:
        self.login(self.business)
        response = self.client.get(f"{BLOGGER_ANALYTICS_URL}/abc")
        self.assertEqual(response.status_code, 400)

    def test_blogger_analytics_without_token(self) -> None:
        response = self.client.get(f"{BLOGGER_ANALYTICS_URL}/{self.blogger.id}")
        self.assertEqual(response.status_code, 401)
