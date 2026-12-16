from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.test import APIClient

from apps.campaigns.models import Campaign, CampaignPlatform
from apps.collaborations.models import Collaboration, CollaborationStatus
from apps.contracts.cache import summary_key
from apps.contracts.models import (
    ContentType,
    Contract,
    ContractItem,
    ContractStatus,
)
from apps.deliverables.models import Deliverable
from apps.users.models import CustomUser, Niche, UserRole

BASE = "/api/contracts/v1/contracts"
LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
FAST_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
DEFAULT_ITEMS = ((ContentType.POST, 2, Decimal("1000.00")),)


@override_settings(CACHES=LOCMEM, PASSWORD_HASHERS=FAST_HASHERS)
class ContractsBaseTestCase(TestCase):
    """Foundation: clean cache, mocked Celery, factories, small helpers."""

    def setUp(self) -> None:
        cache.clear()
        for task in ("recalculate_contract_total", "notify_contract_status_changed"):
            patcher: Any = patch(f"apps.contracts.views.{task}")
            setattr(self, f"mock_{task}", patcher.start())
            self.addCleanup(patcher.stop)
        self.counter: int = 0
        self.niche: Niche = Niche.objects.create(name="Beauty", slug="beauty")
        self.business: CustomUser = self.make_user(UserRole.BUSINESS)
        self.blogger: CustomUser = self.make_user(UserRole.BLOGGER)
        self.stranger: CustomUser = self.make_user(UserRole.BLOGGER)
        self.api: APIClient = APIClient()

    # Test data factories

    def make_user(self, role: str) -> CustomUser:
        self.counter += 1
        return CustomUser.objects.create_user(
            email=f"{role}{self.counter}@test.kz",
            full_name=f"{role} {self.counter}",
            password="Pass12345!",
            role=role,
            is_email_verified=True,
        )

    def make_campaign(self, business: CustomUser | None = None) -> Campaign:
        self.counter += 1
        today = timezone.localdate()
        return Campaign.objects.create(
            business=business or self.business,
            niche=self.niche,
            title=f"Campaign {self.counter}",
            platform=CampaignPlatform.values[0],
            budget=Decimal("500000.00"),
            start_date=today,
            end_date=today + timedelta(days=30),
        )

    def make_collaboration(
        self,
        status: str = CollaborationStatus.ACCEPTED,
        business: CustomUser | None = None,
        blogger: CustomUser | None = None,
    ) -> Collaboration:
        return Collaboration.objects.create(
            campaign=self.make_campaign(business),
            blogger=blogger or self.blogger,
            offered_price=Decimal("1000.00"),
            status=status,
        )

    def make_contract(
        self,
        status: str = ContractStatus.DRAFT,
        items: tuple = DEFAULT_ITEMS,
        business: CustomUser | None = None,
        blogger: CustomUser | None = None,
    ) -> Contract:
        contract: Contract = Contract.objects.create(
            collaboration=self.make_collaboration(business=business, blogger=blogger),
            deadline=timezone.localdate() + timedelta(days=10),
            total_amount=sum((q * p for _, q, p in items), Decimal("0.00")),
            status=status,
        )
        for content_type, quantity, price in items:
            ContractItem.objects.create(
                contract=contract,
                content_type=content_type,
                quantity=quantity,
                price=price,
            )
        return contract

    def approve_post(self, contract: Contract) -> Deliverable:
        return Deliverable.objects.create(
            contract=contract,
            post_url="https://example.com/post/1",
            published_at=timezone.now(),
            status=Deliverable.Status.APPROVED,
        )

    # Helper methods

    def login(self, user: CustomUser | None) -> None:
        self.api.force_authenticate(user=user)

    def get(self, url: str) -> Response:
        return self.api.get(url)

    def send(self, method: str, url: str, data: dict | None = None) -> Response:
        return getattr(self.api, method)(url, data or {}, format="json")

    def future(self, days: int = 20) -> str:
        return (timezone.localdate() + timedelta(days=days)).isoformat()


# Contract list and "my contracts"


class ContractListTests(ContractsBaseTestCase):
    def test_list_success(self) -> None:
        self.make_contract()
        self.login(self.business)
        response = self.get(BASE)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["items_count"], 1)
        self.assertEqual(response.data["results"][0]["items_sum"], "2000.00")

    def test_list_without_token_401(self) -> None:
        self.assertEqual(self.get(BASE).status_code, 401)

    def test_list_wrong_ordering_400(self) -> None:
        self.login(self.business)
        self.assertEqual(self.get(f"{BASE}?ordering=bogus").status_code, 400)

    def test_list_wrong_period_400(self) -> None:
        self.login(self.business)
        url = f"{BASE}?deadline_from=2026-12-31&deadline_to=2026-01-01"
        self.assertEqual(self.get(url).status_code, 400)


class ContractMyTests(ContractsBaseTestCase):
    def test_my_success_only_own(self) -> None:
        own = self.make_contract()
        self.make_contract(blogger=self.stranger)
        self.login(self.blogger)
        response = self.get(f"{BASE}/my")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([c["id"] for c in response.data["results"]], [own.id])

    def test_my_without_token_401(self) -> None:
        self.assertEqual(self.get(f"{BASE}/my").status_code, 401)

    def test_my_wrong_status_400(self) -> None:
        self.login(self.blogger)
        self.assertEqual(self.get(f"{BASE}/my?status=bogus").status_code, 400)

    def test_my_wrong_ordering_400(self) -> None:
        self.login(self.blogger)
        self.assertEqual(self.get(f"{BASE}/my?ordering=bogus").status_code, 400)


# Contract create, read, update and delete


class ContractCreateTests(ContractsBaseTestCase):
    def payload(self, collaboration: Collaboration) -> dict:
        return {"collaboration": collaboration.id, "deadline": self.future()}

    def test_create_success(self) -> None:
        collaboration = self.make_collaboration()
        self.login(self.business)
        response = self.send("post", BASE, self.payload(collaboration))
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["status"], ContractStatus.DRAFT)
        self.assertTrue(Contract.objects.filter(collaboration=collaboration).exists())

    def test_create_without_token_401(self) -> None:
        collaboration = self.make_collaboration()
        response = self.send("post", BASE, self.payload(collaboration))
        self.assertEqual(response.status_code, 401)

    def test_create_by_blogger_403(self) -> None:
        collaboration = self.make_collaboration()
        self.login(self.blogger)
        response = self.send("post", BASE, self.payload(collaboration))
        self.assertEqual(response.status_code, 403)

    def test_create_not_accepted_collaboration_400(self) -> None:
        collaboration = self.make_collaboration(status=CollaborationStatus.SENT)
        self.login(self.business)
        response = self.send("post", BASE, self.payload(collaboration))
        self.assertEqual(response.status_code, 400)


class ContractRetrieveTests(ContractsBaseTestCase):
    def test_retrieve_success(self) -> None:
        contract = self.make_contract()
        self.login(self.blogger)
        response = self.get(f"{BASE}/{contract.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["items"]), 1)

    def test_retrieve_without_token_401(self) -> None:
        contract = self.make_contract()
        self.assertEqual(self.get(f"{BASE}/{contract.id}").status_code, 401)

    def test_retrieve_stranger_403(self) -> None:
        contract = self.make_contract()
        self.login(self.stranger)
        self.assertEqual(self.get(f"{BASE}/{contract.id}").status_code, 403)

    def test_retrieve_not_found_404(self) -> None:
        self.login(self.business)
        self.assertEqual(self.get(f"{BASE}/999999").status_code, 404)


class ContractUpdateTests(ContractsBaseTestCase):
    def test_update_success(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        new_deadline = self.future(30)
        response = self.send("put", f"{BASE}/{contract.id}", {"deadline": new_deadline})
        self.assertEqual(response.status_code, 200)
        contract.refresh_from_db()
        self.assertEqual(contract.deadline.isoformat(), new_deadline)

    def test_partial_update_success(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        response = self.send(
            "patch", f"{BASE}/{contract.id}", {"deadline": self.future()}
        )
        self.assertEqual(response.status_code, 200)

    def test_update_by_blogger_403(self) -> None:
        contract = self.make_contract()
        self.login(self.blogger)
        response = self.send(
            "put", f"{BASE}/{contract.id}", {"deadline": self.future()}
        )
        self.assertEqual(response.status_code, 403)

    def test_update_not_draft_403(self) -> None:
        contract = self.make_contract(status=ContractStatus.AGREED)
        self.login(self.business)
        response = self.send(
            "put", f"{BASE}/{contract.id}", {"deadline": self.future()}
        )
        self.assertEqual(response.status_code, 403)

    def test_update_past_deadline_400(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        response = self.send("put", f"{BASE}/{contract.id}", {"deadline": "2020-01-01"})
        self.assertEqual(response.status_code, 400)


class ContractDestroyTests(ContractsBaseTestCase):
    def test_destroy_success_is_soft(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        response = self.api.delete(f"{BASE}/{contract.id}")
        self.assertEqual(response.status_code, 204)
        contract.refresh_from_db()
        self.assertIsNotNone(contract.deleted_at)

    def test_destroy_by_blogger_403(self) -> None:
        contract = self.make_contract()
        self.login(self.blogger)
        self.assertEqual(self.api.delete(f"{BASE}/{contract.id}").status_code, 403)

    def test_destroy_not_draft_403(self) -> None:
        contract = self.make_contract(status=ContractStatus.AGREED)
        self.login(self.business)
        self.assertEqual(self.api.delete(f"{BASE}/{contract.id}").status_code, 403)

    def test_destroy_not_found_404(self) -> None:
        self.login(self.business)
        self.assertEqual(self.api.delete(f"{BASE}/999999").status_code, 404)


# Contract status transitions


class ContractAgreeTests(ContractsBaseTestCase):
    def test_agree_success(self) -> None:
        contract = self.make_contract()
        self.login(self.blogger)
        response = self.send("post", f"{BASE}/{contract.id}/agree")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], ContractStatus.AGREED)

    def test_agree_by_business_403(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        self.assertEqual(
            self.send("post", f"{BASE}/{contract.id}/agree").status_code, 403
        )

    def test_agree_wrong_status_400(self) -> None:
        contract = self.make_contract(status=ContractStatus.AGREED)
        self.login(self.blogger)
        self.assertEqual(
            self.send("post", f"{BASE}/{contract.id}/agree").status_code, 400
        )

    def test_agree_not_found_404(self) -> None:
        self.login(self.blogger)
        self.assertEqual(self.send("post", f"{BASE}/999999/agree").status_code, 404)


class ContractStartTests(ContractsBaseTestCase):
    def test_start_success(self) -> None:
        contract = self.make_contract(status=ContractStatus.AGREED)
        self.login(self.business)
        response = self.send("post", f"{BASE}/{contract.id}/start")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], ContractStatus.IN_PROGRESS)

    def test_start_by_blogger_403(self) -> None:
        contract = self.make_contract(status=ContractStatus.AGREED)
        self.login(self.blogger)
        self.assertEqual(
            self.send("post", f"{BASE}/{contract.id}/start").status_code, 403
        )

    def test_start_from_draft_400(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        self.assertEqual(
            self.send("post", f"{BASE}/{contract.id}/start").status_code, 400
        )

    def test_start_not_found_404(self) -> None:
        self.login(self.business)
        self.assertEqual(self.send("post", f"{BASE}/999999/start").status_code, 404)

    def test_complete_by_blogger_403(self) -> None:
        contract = self.make_contract(status=ContractStatus.IN_PROGRESS)
        self.login(self.blogger)
        self.assertEqual(
            self.send("post", f"{BASE}/{contract.id}/complete").status_code, 403
        )

    def test_complete_posts_not_approved_400(self) -> None:
        contract = self.make_contract(status=ContractStatus.IN_PROGRESS)
        self.login(self.business)
        self.assertEqual(
            self.send("post", f"{BASE}/{contract.id}/complete").status_code, 400
        )


class ContractCompleteTests(ContractsBaseTestCase):
    def test_complete_success(self) -> None:
        contract = self.make_contract(
            status=ContractStatus.IN_PROGRESS,
            items=((ContentType.POST, 1, Decimal("1000.00")),),
        )
        self.approve_post(contract)
        self.login(self.business)
        response = self.send("post", f"{BASE}/{contract.id}/complete")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], ContractStatus.COMPLETED)

    def test_complete_wrong_status_400(self) -> None:
        contract = self.make_contract(status=ContractStatus.AGREED)
        self.login(self.business)
        self.assertEqual(
            self.send("post", f"{BASE}/{contract.id}/complete").status_code, 400
        )


class ContractCancelTests(ContractsBaseTestCase):
    def test_cancel_success(self) -> None:
        contract = self.make_contract()
        self.login(self.blogger)
        response = self.send(
            "post", f"{BASE}/{contract.id}/cancel", {"reason": "No time"}
        )
        self.assertEqual(response.status_code, 200)
        contract.refresh_from_db()
        self.assertEqual(contract.status, ContractStatus.CANCELLED)
        self.assertEqual(contract.cancel_reason, "No time")
        self.assertEqual(contract.cancelled_by_id, self.blogger.id)

    def test_cancel_stranger_403(self) -> None:
        contract = self.make_contract()
        self.login(self.stranger)
        response = self.send("post", f"{BASE}/{contract.id}/cancel", {"reason": "x"})
        self.assertEqual(response.status_code, 403)

    def test_cancel_without_reason_400(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        self.assertEqual(
            self.send("post", f"{BASE}/{contract.id}/cancel").status_code, 400
        )

    def test_cancel_completed_400(self) -> None:
        contract = self.make_contract(status=ContractStatus.COMPLETED)
        self.login(self.business)
        response = self.send("post", f"{BASE}/{contract.id}/cancel", {"reason": "x"})
        self.assertEqual(response.status_code, 400)


class ContractSummaryTests(ContractsBaseTestCase):
    def test_summary_success_and_cached(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        response = self.get(f"{BASE}/{contract.id}/summary")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["items_total"], "2000.00")
        self.assertEqual(response.data["posts_required"], 2)
        self.assertIsNotNone(cache.get(summary_key(contract.id)))

    def test_summary_without_token_401(self) -> None:
        contract = self.make_contract()
        self.assertEqual(self.get(f"{BASE}/{contract.id}/summary").status_code, 401)

    def test_summary_stranger_403(self) -> None:
        contract = self.make_contract()
        self.login(self.stranger)
        self.assertEqual(self.get(f"{BASE}/{contract.id}/summary").status_code, 403)

    def test_summary_not_found_404(self) -> None:
        self.login(self.business)
        self.assertEqual(self.get(f"{BASE}/999999/summary").status_code, 404)


# Contract items


class ContractItemReadTests(ContractsBaseTestCase):
    def test_items_list_success(self) -> None:
        contract = self.make_contract()
        self.login(self.blogger)
        response = self.get(f"{BASE}/{contract.id}/items")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)

    def test_items_list_without_token_401(self) -> None:
        contract = self.make_contract()
        self.assertEqual(self.get(f"{BASE}/{contract.id}/items").status_code, 401)

    def test_items_list_stranger_403(self) -> None:
        contract = self.make_contract()
        self.login(self.stranger)
        self.assertEqual(self.get(f"{BASE}/{contract.id}/items").status_code, 403)

    def test_items_list_contract_not_found_404(self) -> None:
        self.login(self.business)
        self.assertEqual(self.get(f"{BASE}/999999/items").status_code, 404)

    def test_item_retrieve_success(self) -> None:
        contract = self.make_contract()
        item = contract.items.first()
        self.login(self.business)
        response = self.get(f"{BASE}/{contract.id}/items/{item.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["subtotal"], "2000.00")

    def test_item_retrieve_without_token_401(self) -> None:
        contract = self.make_contract()
        item = contract.items.first()
        self.assertEqual(
            self.get(f"{BASE}/{contract.id}/items/{item.id}").status_code, 401
        )


class ContractItemCreateTests(ContractsBaseTestCase):
    def test_item_create_success(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        data = {"content_type": ContentType.STORY, "quantity": 3, "price": "500.00"}
        with self.captureOnCommitCallbacks(execute=True):
            response = self.send("post", f"{BASE}/{contract.id}/items", data)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(contract.alive_items().count(), 2)
        self.mock_recalculate_contract_total.delay.assert_called_once_with(contract.id)

    def test_item_create_duplicate_type_400(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        data = {"content_type": ContentType.POST, "quantity": 1, "price": "500.00"}
        self.assertEqual(
            self.send("post", f"{BASE}/{contract.id}/items", data).status_code, 400
        )

    def test_item_create_zero_quantity_400(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        data = {"content_type": ContentType.STORY, "quantity": 0, "price": "500.00"}
        self.assertEqual(
            self.send("post", f"{BASE}/{contract.id}/items", data).status_code, 400
        )

    def test_item_create_by_blogger_403(self) -> None:
        contract = self.make_contract()
        self.login(self.blogger)
        data = {"content_type": ContentType.STORY, "quantity": 1, "price": "500.00"}
        self.assertEqual(
            self.send("post", f"{BASE}/{contract.id}/items", data).status_code, 403
        )


class ContractItemChangeTests(ContractsBaseTestCase):
    def test_item_update_success(self) -> None:
        contract = self.make_contract()
        item = contract.items.first()
        self.login(self.business)
        data = {"content_type": ContentType.POST, "quantity": 5, "price": "700.00"}
        response = self.send("put", f"{BASE}/{contract.id}/items/{item.id}", data)
        self.assertEqual(response.status_code, 200)
        item.refresh_from_db()
        self.assertEqual(item.quantity, 5)

    def test_item_update_negative_price_400(self) -> None:
        contract = self.make_contract()
        item = contract.items.first()
        self.login(self.business)
        data = {"content_type": ContentType.POST, "quantity": 1, "price": "-1.00"}
        response = self.send("put", f"{BASE}/{contract.id}/items/{item.id}", data)
        self.assertEqual(response.status_code, 400)

    def test_item_update_not_draft_403(self) -> None:
        contract = self.make_contract(status=ContractStatus.AGREED)
        item = contract.items.first()
        self.login(self.business)
        data = {"content_type": ContentType.POST, "quantity": 1, "price": "100.00"}
        response = self.send("put", f"{BASE}/{contract.id}/items/{item.id}", data)
        self.assertEqual(response.status_code, 403)

    def test_item_update_not_found_404(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        data = {"content_type": ContentType.POST, "quantity": 1, "price": "100.00"}
        response = self.send("put", f"{BASE}/{contract.id}/items/999999", data)
        self.assertEqual(response.status_code, 404)

    def test_item_destroy_success_is_soft(self) -> None:
        contract = self.make_contract()
        item = contract.items.first()
        self.login(self.business)
        response = self.api.delete(f"{BASE}/{contract.id}/items/{item.id}")
        self.assertEqual(response.status_code, 204)
        item.refresh_from_db()
        self.assertIsNotNone(item.deleted_at)

    def test_item_destroy_by_blogger_403(self) -> None:
        contract = self.make_contract()
        item = contract.items.first()
        self.login(self.blogger)
        self.assertEqual(
            self.api.delete(f"{BASE}/{contract.id}/items/{item.id}").status_code, 403
        )

    def test_item_destroy_not_draft_403(self) -> None:
        contract = self.make_contract(status=ContractStatus.AGREED)
        item = contract.items.first()
        self.login(self.business)
        self.assertEqual(
            self.api.delete(f"{BASE}/{contract.id}/items/{item.id}").status_code, 403
        )

    def test_item_destroy_not_found_404(self) -> None:
        contract = self.make_contract()
        self.login(self.business)
        self.assertEqual(
            self.api.delete(f"{BASE}/{contract.id}/items/999999").status_code, 404
        )
