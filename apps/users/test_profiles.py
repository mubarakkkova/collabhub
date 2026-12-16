"""Tests of niches, business profiles and social accounts.

Dastan writes apps/users/tests.py (auth and blogger profiles), this file keeps
the rest, so the two of us never touch the same file. Django finds both:
it collects every test*.py of the app.
"""

from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.urls import reverse
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_403_FORBIDDEN,
    HTTP_404_NOT_FOUND,
)
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from apps.users.models import (
    BloggerProfile,
    BusinessProfile,
    CustomUser,
    Niche,
    SocialAccount,
    SocialPlatform,
    UserRole,
)

PASSWORD = "StrongPass123!"


class ProfilesBaseTestCase(APITestCase):
    """Users and helpers shared by every test of this file."""

    @classmethod
    def setUpTestData(cls) -> None:
        """Create the users and one niche once for the whole test class."""
        cls.niche = Niche.objects.create(
            name="Beauty",
            slug="beauty",
            name_ru="Красота",
            name_kk="Сұлулық",
        )

        cls.admin = CustomUser.objects.create_superuser(
            email="admin@example.com",
            full_name="Admin User",
            password=PASSWORD,
        )
        cls.business = CustomUser.objects.create_user(
            email="business@example.com",
            full_name="Business User",
            password=PASSWORD,
            role=UserRole.BUSINESS,
            is_email_verified=True,
        )
        cls.other_business = CustomUser.objects.create_user(
            email="other-business@example.com",
            full_name="Other Business",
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
        cls.other_blogger = CustomUser.objects.create_user(
            email="other-blogger@example.com",
            full_name="Other Blogger",
            password=PASSWORD,
            role=UserRole.BLOGGER,
            is_email_verified=True,
        )

    def setUp(self) -> None:
        """Every test starts with an empty cache and without a token."""
        cache.clear()
        self.client.credentials()

    def tearDown(self) -> None:
        """Leave no cached niches for the next test."""
        cache.clear()

    def login(self, user: CustomUser) -> None:
        """Send the Authorization header of this user with every request."""
        access = RefreshToken.for_user(user).access_token
        self.client.credentials(HTTP_AUTHORIZATION=f"JWT {access}")

    def make_business_profile(self, user: CustomUser | None = None) -> BusinessProfile:
        """A business profile for this user."""
        owner: CustomUser = user or self.business
        return BusinessProfile.objects.create(
            user=owner,
            company_name=f"Company of {owner.full_name}",
            city="Almaty",
        )

    def make_blogger_profile(self, user: CustomUser | None = None) -> BloggerProfile:
        """A blogger profile for this user."""
        owner: CustomUser = user or self.blogger
        profile = BloggerProfile.objects.create(
            user=owner,
            nickname=f"nick_{owner.pk}",
            price_per_post=Decimal("90000.00"),
        )
        profile.niches.add(self.niche)
        return profile

    def make_social_account(self, **fields: Any) -> SocialAccount:
        """A social account with sane defaults."""
        data: dict[str, Any] = {
            "platform": SocialPlatform.INSTAGRAM,
            "username": "star",
            "profile_url": "https://instagram.com/star",
            "followers_count": 12000,
        }
        data.update(fields)
        if "blogger" not in data:
            data["blogger"] = self.make_blogger_profile()
        return SocialAccount.objects.create(**data)


# ---------- Niches ----------


class NicheListTests(ProfilesBaseTestCase):
    """GET /api/users/v1/niches"""

    def test_a_logged_in_user_gets_the_list_of_niches(self) -> None:
        """Everybody who is logged in may read the niches."""
        self.login(self.business)

        response = self.client.get(reverse("niche-list"))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["slug"], "beauty")

    def test_list_without_a_token_returns_401(self) -> None:
        """A guest does not read the niches."""
        response = self.client.get(reverse("niche-list"))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_list_with_a_broken_token_returns_401(self) -> None:
        """A token that is not ours is not a token."""
        self.client.credentials(HTTP_AUTHORIZATION="JWT not-a-real-token")

        response = self.client.get(reverse("niche-list"))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_deleted_niche_is_not_in_the_list(self) -> None:
        """alive() keeps soft deleted rows out of the answer."""
        self.niche.delete()
        self.login(self.business)

        response = self.client.get(reverse("niche-list"))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(len(response.data), 0)


class NicheCreateTests(ProfilesBaseTestCase):
    """POST /api/users/v1/niches"""

    def payload(self, **fields: Any) -> dict[str, Any]:
        """A valid body for a new niche."""
        data: dict[str, Any] = {
            "name": "Food",
            "name_ru": "Еда",
            "name_kk": "Тағам",
            "slug": "food",
            "description": "Food bloggers",
        }
        data.update(fields)
        return data

    def test_the_admin_creates_a_niche(self) -> None:
        """Only the admin adds a niche."""
        self.login(self.admin)

        response = self.client.post(reverse("niche-list"), self.payload())

        self.assertEqual(response.status_code, HTTP_201_CREATED)
        self.assertTrue(Niche.objects.alive().filter(slug="food").exists())

    def test_a_usual_user_cannot_create_a_niche(self) -> None:
        """IsAdminOrReadOnly lets a business read only."""
        self.login(self.business)

        response = self.client.post(reverse("niche-list"), self.payload())

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_create_without_a_token_returns_401(self) -> None:
        """A guest creates nothing."""
        response = self.client.post(reverse("niche-list"), self.payload())

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_second_niche_with_the_same_name_returns_400(self) -> None:
        """Two not deleted niches cannot share a name."""
        self.login(self.admin)

        response = self.client.post(
            reverse("niche-list"),
            self.payload(name="Beauty", slug="beauty-2"),
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("name", response.data)

    def test_create_without_a_name_returns_400(self) -> None:
        """The name is required."""
        self.login(self.admin)
        payload = self.payload()
        payload.pop("name")

        response = self.client.post(reverse("niche-list"), payload)

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("name", response.data)


class NicheRetrieveTests(ProfilesBaseTestCase):
    """GET /api/users/v1/niches/{id}"""

    def test_a_logged_in_user_opens_one_niche(self) -> None:
        """The answer has the description too."""
        self.login(self.business)

        response = self.client.get(reverse("niche-detail", args=[self.niche.pk]))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["slug"], "beauty")
        self.assertIn("description", response.data)

    def test_retrieve_without_a_token_returns_401(self) -> None:
        """A guest opens nothing."""
        response = self.client.get(reverse("niche-detail", args=[self.niche.pk]))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_retrieve_an_unknown_id_returns_404(self) -> None:
        """There is no niche with this id."""
        self.login(self.business)

        response = self.client.get(reverse("niche-detail", args=[999999]))

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_retrieve_with_a_not_numeric_id_returns_400(self) -> None:
        """The decorator checks the id before the database."""
        self.login(self.business)

        response = self.client.get("/api/users/v1/niches/abc")

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)


class NicheUpdateTests(ProfilesBaseTestCase):
    """PUT and PATCH /api/users/v1/niches/{id}"""

    def test_the_admin_changes_a_niche(self) -> None:
        """PATCH changes one field and clears the cached list."""
        self.login(self.admin)

        response = self.client.patch(
            reverse("niche-detail", args=[self.niche.pk]),
            {"name_ru": "Бьюти"},
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.niche.refresh_from_db()
        self.assertEqual(self.niche.name_ru, "Бьюти")

    def test_a_usual_user_cannot_change_a_niche(self) -> None:
        """A business may only read the niches."""
        self.login(self.business)

        response = self.client.patch(
            reverse("niche-detail", args=[self.niche.pk]),
            {"name_ru": "Бьюти"},
        )

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_update_with_a_taken_slug_returns_400(self) -> None:
        """Two not deleted niches cannot share a slug."""
        Niche.objects.create(name="Food", slug="food")
        self.login(self.admin)

        response = self.client.patch(
            reverse("niche-detail", args=[self.niche.pk]),
            {"slug": "food"},
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("slug", response.data)

    def test_update_an_unknown_id_returns_404(self) -> None:
        """There is nothing to change."""
        self.login(self.admin)

        response = self.client.patch(
            reverse("niche-detail", args=[999999]),
            {"name_ru": "Бьюти"},
        )

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


class NicheDestroyTests(ProfilesBaseTestCase):
    """DELETE /api/users/v1/niches/{id}"""

    def test_the_admin_deletes_a_niche_and_the_row_stays(self) -> None:
        """Soft delete fills deleted_at."""
        self.login(self.admin)

        response = self.client.delete(reverse("niche-detail", args=[self.niche.pk]))

        self.assertEqual(response.status_code, HTTP_204_NO_CONTENT)
        self.niche.refresh_from_db()
        self.assertIsNotNone(self.niche.deleted_at)

    def test_a_usual_user_cannot_delete_a_niche(self) -> None:
        """A business may only read the niches."""
        self.login(self.business)

        response = self.client.delete(reverse("niche-detail", args=[self.niche.pk]))

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_delete_without_a_token_returns_401(self) -> None:
        """A guest deletes nothing."""
        response = self.client.delete(reverse("niche-detail", args=[self.niche.pk]))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_delete_an_unknown_id_returns_404(self) -> None:
        """There is nothing to delete."""
        self.login(self.admin)

        response = self.client.delete(reverse("niche-detail", args=[999999]))

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


# ---------- Business profiles ----------


class BusinessProfileListTests(ProfilesBaseTestCase):
    """GET /api/users/v1/business-profiles"""

    def test_a_logged_in_user_gets_the_page_of_profiles(self) -> None:
        """The answer is paginated."""
        self.make_business_profile()
        self.login(self.blogger)

        response = self.client.get(reverse("business-profile-list"))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertIn("results", response.data)

    def test_list_without_a_token_returns_401(self) -> None:
        """A guest reads nothing."""
        response = self.client.get(reverse("business-profile-list"))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_deleted_profile_is_not_in_the_list(self) -> None:
        """alive() keeps soft deleted rows out of the answer."""
        profile = self.make_business_profile()
        profile.delete()
        self.login(self.blogger)

        response = self.client.get(reverse("business-profile-list"))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["count"], 0)

    def test_a_page_over_the_last_one_returns_404(self) -> None:
        """An empty page is not a valid page."""
        self.make_business_profile()
        self.login(self.blogger)

        response = self.client.get(reverse("business-profile-list"), {"page": 999})

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


class BusinessProfileCreateTests(ProfilesBaseTestCase):
    """POST /api/users/v1/business-profiles"""

    def payload(self, **fields: Any) -> dict[str, Any]:
        """A valid body for a new business profile."""
        data: dict[str, Any] = {
            "company_name": "Aru Cosmetics",
            "description": "We sell cosmetics in Almaty.",
            "website": "https://aru.kz",
            "city": "Almaty",
        }
        data.update(fields)
        return data

    def test_a_business_creates_its_profile(self) -> None:
        """The user comes from the token, not from the body."""
        self.login(self.business)

        response = self.client.post(reverse("business-profile-list"), self.payload())

        self.assertEqual(response.status_code, HTTP_201_CREATED)
        profile = BusinessProfile.objects.get(pk=response.data["id"])
        self.assertEqual(profile.user_id, self.business.pk)

    def test_a_blogger_cannot_create_a_business_profile(self) -> None:
        """IsBusiness stops a blogger."""
        self.login(self.blogger)

        response = self.client.post(reverse("business-profile-list"), self.payload())

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_create_without_a_token_returns_401(self) -> None:
        """A guest creates nothing."""
        response = self.client.post(reverse("business-profile-list"), self.payload())

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_second_profile_for_one_user_returns_400(self) -> None:
        """One user has one business profile."""
        self.make_business_profile()
        self.login(self.business)

        response = self.client.post(reverse("business-profile-list"), self.payload())

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)

    def test_create_without_a_company_name_returns_400(self) -> None:
        """The company name is required."""
        self.login(self.business)
        payload = self.payload()
        payload.pop("company_name")

        response = self.client.post(reverse("business-profile-list"), payload)

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("company_name", response.data)


class BusinessProfileRetrieveTests(ProfilesBaseTestCase):
    """GET /api/users/v1/business-profiles/{id}"""

    def test_a_logged_in_user_opens_one_profile(self) -> None:
        """The detail answer carries the name of the user."""
        profile = self.make_business_profile()
        self.login(self.blogger)

        response = self.client.get(
            reverse("business-profile-detail", args=[profile.pk])
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["user_full_name"], self.business.full_name)

    def test_retrieve_without_a_token_returns_401(self) -> None:
        """A guest opens nothing."""
        profile = self.make_business_profile()

        response = self.client.get(
            reverse("business-profile-detail", args=[profile.pk])
        )

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_retrieve_an_unknown_id_returns_404(self) -> None:
        """There is no profile with this id."""
        self.login(self.business)

        response = self.client.get(reverse("business-profile-detail", args=[999999]))

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_retrieve_with_a_not_numeric_id_returns_400(self) -> None:
        """The decorator checks the id before the database."""
        self.login(self.business)

        response = self.client.get("/api/users/v1/business-profiles/abc")

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)


class BusinessProfileUpdateTests(ProfilesBaseTestCase):
    """PATCH /api/users/v1/business-profiles/{id}"""

    def test_the_owner_changes_the_profile(self) -> None:
        """The owner may change the company name."""
        profile = self.make_business_profile()
        self.login(self.business)

        response = self.client.patch(
            reverse("business-profile-detail", args=[profile.pk]),
            {"company_name": "Aru Group"},
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        profile.refresh_from_db()
        self.assertEqual(profile.company_name, "Aru Group")

    def test_a_stranger_cannot_change_the_profile(self) -> None:
        """IsProfileOwner stops another business."""
        profile = self.make_business_profile()
        self.login(self.other_business)

        response = self.client.patch(
            reverse("business-profile-detail", args=[profile.pk]),
            {"company_name": "Hacked"},
        )

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_the_admin_may_change_any_profile(self) -> None:
        """IsProfileOwner or IsAdminUser: one of them is enough."""
        profile = self.make_business_profile()
        self.login(self.admin)

        response = self.client.patch(
            reverse("business-profile-detail", args=[profile.pk]),
            {"city": "Astana"},
        )

        self.assertEqual(response.status_code, HTTP_200_OK)

    def test_update_with_a_broken_website_returns_400(self) -> None:
        """URLField checks the address."""
        profile = self.make_business_profile()
        self.login(self.business)

        response = self.client.patch(
            reverse("business-profile-detail", args=[profile.pk]),
            {"website": "not-a-url"},
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("website", response.data)

    def test_update_an_unknown_id_returns_404(self) -> None:
        """There is nothing to change."""
        self.login(self.business)

        response = self.client.patch(
            reverse("business-profile-detail", args=[999999]),
            {"company_name": "Ghost"},
        )

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


class BusinessProfileDestroyTests(ProfilesBaseTestCase):
    """DELETE /api/users/v1/business-profiles/{id}"""

    def test_the_owner_deletes_the_profile_and_the_row_stays(self) -> None:
        """Soft delete fills deleted_at."""
        profile = self.make_business_profile()
        self.login(self.business)

        response = self.client.delete(
            reverse("business-profile-detail", args=[profile.pk])
        )

        self.assertEqual(response.status_code, HTTP_204_NO_CONTENT)
        profile.refresh_from_db()
        self.assertIsNotNone(profile.deleted_at)

    def test_a_stranger_cannot_delete_the_profile(self) -> None:
        """IsProfileOwner stops another business."""
        profile = self.make_business_profile()
        self.login(self.other_business)

        response = self.client.delete(
            reverse("business-profile-detail", args=[profile.pk])
        )

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_delete_without_a_token_returns_401(self) -> None:
        """A guest deletes nothing."""
        profile = self.make_business_profile()

        response = self.client.delete(
            reverse("business-profile-detail", args=[profile.pk])
        )

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_delete_an_unknown_id_returns_404(self) -> None:
        """There is nothing to delete."""
        self.login(self.business)

        response = self.client.delete(
            reverse("business-profile-detail", args=[999999])
        )

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


class BusinessProfileMeTests(ProfilesBaseTestCase):
    """GET /api/users/v1/business-profiles/me"""

    def test_the_owner_gets_their_own_profile(self) -> None:
        """me finds the profile by the token."""
        profile = self.make_business_profile()
        self.login(self.business)

        response = self.client.get(reverse("business-profile-me"))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["id"], profile.pk)

    def test_me_without_a_profile_returns_404(self) -> None:
        """This user has no business profile yet."""
        self.login(self.other_business)

        response = self.client.get(reverse("business-profile-me"))

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_me_without_a_token_returns_401(self) -> None:
        """A guest has no profile."""
        response = self.client.get(reverse("business-profile-me"))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_deleted_profile_is_not_found_by_me(self) -> None:
        """me looks among the alive profiles only."""
        profile = self.make_business_profile()
        profile.delete()
        self.login(self.business)

        response = self.client.get(reverse("business-profile-me"))

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


# ---------- Social accounts ----------


class SocialAccountListTests(ProfilesBaseTestCase):
    """GET /api/users/v1/social-accounts"""

    def test_a_logged_in_user_gets_the_page_of_accounts(self) -> None:
        """The answer is paginated."""
        self.make_social_account()
        self.login(self.business)

        response = self.client.get(reverse("social-account-list"))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["username"], "star")

    def test_list_without_a_token_returns_401(self) -> None:
        """A guest reads nothing."""
        response = self.client.get(reverse("social-account-list"))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_a_deleted_account_is_not_in_the_list(self) -> None:
        """alive() keeps soft deleted rows out of the answer."""
        account = self.make_social_account()
        account.delete()
        self.login(self.business)

        response = self.client.get(reverse("social-account-list"))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["count"], 0)

    def test_a_page_over_the_last_one_returns_404(self) -> None:
        """An empty page is not a valid page."""
        self.make_social_account()
        self.login(self.business)

        response = self.client.get(reverse("social-account-list"), {"page": 999})

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


class SocialAccountCreateTests(ProfilesBaseTestCase):
    """POST /api/users/v1/social-accounts"""

    def payload(self, **fields: Any) -> dict[str, Any]:
        """A valid body for a new social account."""
        data: dict[str, Any] = {
            "platform": SocialPlatform.TIKTOK,
            "username": "new_star",
            "profile_url": "https://tiktok.com/@new_star",
            "followers_count": 7000,
        }
        data.update(fields)
        return data

    def test_a_blogger_with_a_profile_creates_an_account(self) -> None:
        """The blogger profile comes from the token."""
        profile = self.make_blogger_profile()
        self.login(self.blogger)

        response = self.client.post(reverse("social-account-list"), self.payload())

        self.assertEqual(response.status_code, HTTP_201_CREATED)
        self.assertEqual(response.data["blogger"], profile.pk)
        self.assertFalse(response.data["is_verified"])

    def test_a_business_cannot_create_a_social_account(self) -> None:
        """IsBlogger stops a business."""
        self.login(self.business)

        response = self.client.post(reverse("social-account-list"), self.payload())

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_a_blogger_without_a_profile_returns_400(self) -> None:
        """The serializer asks for a blogger profile first."""
        self.login(self.blogger)

        response = self.client.post(reverse("social-account-list"), self.payload())

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)

    def test_a_second_account_on_one_platform_returns_400(self) -> None:
        """One blogger has one account per platform."""
        profile = self.make_blogger_profile()
        self.make_social_account(blogger=profile, platform=SocialPlatform.TIKTOK)
        self.login(self.blogger)

        response = self.client.post(reverse("social-account-list"), self.payload())

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("platform", response.data)

    def test_create_with_an_unknown_platform_returns_400(self) -> None:
        """The platform must be one of the choices."""
        self.make_blogger_profile()
        self.login(self.blogger)

        response = self.client.post(
            reverse("social-account-list"),
            self.payload(platform="myspace"),
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("platform", response.data)


class SocialAccountRetrieveTests(ProfilesBaseTestCase):
    """GET /api/users/v1/social-accounts/{id}"""

    def test_a_logged_in_user_opens_one_account(self) -> None:
        """The detail answer carries the profile url."""
        account = self.make_social_account()
        self.login(self.business)

        response = self.client.get(reverse("social-account-detail", args=[account.pk]))

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["profile_url"], account.profile_url)

    def test_retrieve_without_a_token_returns_401(self) -> None:
        """A guest opens nothing."""
        account = self.make_social_account()

        response = self.client.get(reverse("social-account-detail", args=[account.pk]))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_retrieve_an_unknown_id_returns_404(self) -> None:
        """There is no account with this id."""
        self.login(self.business)

        response = self.client.get(reverse("social-account-detail", args=[999999]))

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_retrieve_with_a_not_numeric_id_returns_400(self) -> None:
        """The decorator checks the id before the database."""
        self.login(self.business)

        response = self.client.get("/api/users/v1/social-accounts/abc")

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)


class SocialAccountUpdateTests(ProfilesBaseTestCase):
    """PATCH /api/users/v1/social-accounts/{id}"""

    def test_the_owner_changes_the_followers_count(self) -> None:
        """The blogger may change their own account."""
        account = self.make_social_account()
        self.login(self.blogger)

        response = self.client.patch(
            reverse("social-account-detail", args=[account.pk]),
            {"followers_count": 30000},
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        account.refresh_from_db()
        self.assertEqual(account.followers_count, 30000)

    def test_another_blogger_cannot_change_the_account(self) -> None:
        """IsProfileOwner looks at blogger.user_id."""
        account = self.make_social_account()
        self.login(self.other_blogger)

        response = self.client.patch(
            reverse("social-account-detail", args=[account.pk]),
            {"followers_count": 1},
        )

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_a_negative_followers_count_returns_400(self) -> None:
        """The field is a positive integer."""
        account = self.make_social_account()
        self.login(self.blogger)

        response = self.client.patch(
            reverse("social-account-detail", args=[account.pk]),
            {"followers_count": -5},
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("followers_count", response.data)

    def test_update_an_unknown_id_returns_404(self) -> None:
        """There is nothing to change."""
        self.login(self.blogger)

        response = self.client.patch(
            reverse("social-account-detail", args=[999999]),
            {"followers_count": 10},
        )

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


class SocialAccountDestroyTests(ProfilesBaseTestCase):
    """DELETE /api/users/v1/social-accounts/{id}"""

    def test_the_owner_deletes_the_account_and_the_row_stays(self) -> None:
        """Soft delete fills deleted_at."""
        account = self.make_social_account()
        self.login(self.blogger)

        response = self.client.delete(
            reverse("social-account-detail", args=[account.pk])
        )

        self.assertEqual(response.status_code, HTTP_204_NO_CONTENT)
        account.refresh_from_db()
        self.assertIsNotNone(account.deleted_at)

    def test_another_blogger_cannot_delete_the_account(self) -> None:
        """IsProfileOwner stops a stranger."""
        account = self.make_social_account()
        self.login(self.other_blogger)

        response = self.client.delete(
            reverse("social-account-detail", args=[account.pk])
        )

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_delete_without_a_token_returns_401(self) -> None:
        """A guest deletes nothing."""
        account = self.make_social_account()

        response = self.client.delete(
            reverse("social-account-detail", args=[account.pk])
        )

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_delete_an_unknown_id_returns_404(self) -> None:
        """There is nothing to delete."""
        self.login(self.blogger)

        response = self.client.delete(
            reverse("social-account-detail", args=[999999])
        )

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


class SocialAccountVerifyTests(ProfilesBaseTestCase):
    """POST /api/users/v1/social-accounts/{id}/verify"""

    def test_the_admin_verifies_an_account(self) -> None:
        """is_verified becomes True."""
        account = self.make_social_account()
        self.login(self.admin)

        response = self.client.post(reverse("social-account-verify", args=[account.pk]))

        self.assertEqual(response.status_code, HTTP_200_OK)
        account.refresh_from_db()
        self.assertTrue(account.is_verified)

    def test_the_owner_cannot_verify_their_own_account(self) -> None:
        """Only the admin verifies an account."""
        account = self.make_social_account()
        self.login(self.blogger)

        response = self.client.post(reverse("social-account-verify", args=[account.pk]))

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_verify_without_a_token_returns_401(self) -> None:
        """A guest verifies nothing."""
        account = self.make_social_account()

        response = self.client.post(reverse("social-account-verify", args=[account.pk]))

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_verify_an_unknown_id_returns_404(self) -> None:
        """There is no account with this id."""
        self.login(self.admin)

        response = self.client.post(reverse("social-account-verify", args=[999999]))

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)
