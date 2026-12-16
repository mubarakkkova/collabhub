"""Tests of the users app: auth and blogger profiles.

Every endpoint has 1 success test and 3 error tests.
Run: python manage.py test apps.users
"""

# Python modules
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.parse import urlparse

# Django modules
from django.conf import settings
from django.core.cache import cache
from django.test import override_settings

# Django REST Framework
from rest_framework.response import Response as DRFResponse
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_403_FORBIDDEN,
    HTTP_404_NOT_FOUND,
    HTTP_429_TOO_MANY_REQUESTS,
)
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

# Project modules
from apps.abstracts.middleware import USER_LANGUAGE_KEY
from apps.users.models import BloggerProfile, CustomUser, Niche, UserRole
from apps.users.otp import RESET, VERIFY, create_otp, get_otp

AUTH_URL = "/api/users/v1/auth"
BLOGGERS_URL = "/api/users/v1/blogger-profiles"
REFRESH_URL = "/api/token/refresh/"
PASSWORD = "Collab12345"
NEW_PASSWORD = "NewPass12345"

# Tests use their own Redis database (number 15), so they never touch real data.
TEST_REDIS_URL: str = urlparse(settings.REDIS_URL)._replace(path="/15").geturl()
TEST_CACHES: dict[str, Any] = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": TEST_REDIS_URL,
        "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient"},
    }
}


@override_settings(CACHES=TEST_CACHES)
class UsersAPITestCase(APITestCase):
    """Base class: clean Redis before every test and helpers for users."""

    def setUp(self) -> None:
        cache.clear()

    def create_user(
        self,
        email: str = "blogger@test.kz",
        role: str = UserRole.BLOGGER,
        is_active: bool = True,
    ) -> CustomUser:
        """A user that can log in (or not, if is_active=False)."""
        return CustomUser.objects.create_user(
            email=email,
            full_name="Test User",
            role=role,
            password=PASSWORD,
            is_active=is_active,
            is_email_verified=is_active,
        )


# ==================== AUTH ====================


class RegisterTests(UsersAPITestCase):
    """POST /auth/register"""

    def get_data(self, **changes: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "email": "new@test.kz",
            "full_name": "New User",
            "role": UserRole.BLOGGER,
            "password": PASSWORD,
            "preferred_language": "en",
        }
        data.update(changes)
        return data

    @patch("apps.users.views.send_verification_code.delay")
    def test_register_success(self, mock_delay: MagicMock) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/register", self.get_data(), format="json"
        )

        self.assertEqual(response.status_code, HTTP_201_CREATED)
        user: CustomUser = CustomUser.objects.get(email="new@test.kz")
        self.assertFalse(user.is_active)
        self.assertIsNotNone(get_otp(VERIFY, user.email))
        mock_delay.assert_called_once_with(user_id=user.id)

    @patch("apps.users.views.send_verification_code.delay")
    def test_register_email_taken(self, mock_delay: MagicMock) -> None:
        self.create_user(email="new@test.kz")

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/register", self.get_data(), format="json"
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)
        mock_delay.assert_not_called()

    @patch("apps.users.views.send_verification_code.delay")
    def test_register_weak_password(self, mock_delay: MagicMock) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/register", self.get_data(password="123"), format="json"
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.data)
        self.assertFalse(CustomUser.objects.filter(email="new@test.kz").exists())

    @patch("apps.users.views.send_verification_code.delay")
    def test_register_too_many_requests(self, mock_delay: MagicMock) -> None:
        for number in range(3):
            self.client.post(
                f"{AUTH_URL}/register",
                self.get_data(email=f"user{number}@test.kz"),
                format="json",
            )

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/register", self.get_data(), format="json"
        )

        self.assertEqual(response.status_code, HTTP_429_TOO_MANY_REQUESTS)


class VerifyEmailTests(UsersAPITestCase):
    """POST /auth/verify-email"""

    def setUp(self) -> None:
        super().setUp()
        self.user: CustomUser = self.create_user(email="new@test.kz", is_active=False)
        self.code: str = create_otp(VERIFY, self.user.email)

    def test_verify_email_success(self) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/verify-email",
            {"email": self.user.email, "code": self.code},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)
        self.assertTrue(self.user.is_email_verified)

    def test_verify_email_wrong_code(self) -> None:
        wrong_code: str = "000000" if self.code != "000000" else "111111"

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/verify-email",
            {"email": self.user.email, "code": wrong_code},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)

    def test_verify_email_code_expired(self) -> None:
        cache.clear()  # the code is gone from Redis, like after 10 minutes

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/verify-email",
            {"email": self.user.email, "code": self.code},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)

    def test_verify_email_short_code(self) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/verify-email",
            {"email": self.user.email, "code": "123"},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("code", response.data)


class ResendCodeTests(UsersAPITestCase):
    """POST /auth/resend-code"""

    @patch("apps.users.views.send_verification_code.delay")
    def test_resend_code_success(self, mock_delay: MagicMock) -> None:
        user: CustomUser = self.create_user(email="new@test.kz", is_active=False)

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/resend-code", {"email": user.email}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertIsNotNone(get_otp(VERIFY, user.email))
        mock_delay.assert_called_once_with(user_id=user.id)

    @patch("apps.users.views.send_verification_code.delay")
    def test_resend_code_already_verified(self, mock_delay: MagicMock) -> None:
        user: CustomUser = self.create_user(email="done@test.kz")

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/resend-code", {"email": user.email}, format="json"
        )

        # Same answer for any email, but no code is sent.
        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertIsNone(get_otp(VERIFY, user.email))
        mock_delay.assert_not_called()

    def test_resend_code_invalid_email(self) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/resend-code", {"email": "not-an-email"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)

    @patch("apps.users.views.send_verification_code.delay")
    def test_resend_code_too_many_requests(self, mock_delay: MagicMock) -> None:
        self.client.post(
            f"{AUTH_URL}/resend-code", {"email": "a@test.kz"}, format="json"
        )

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/resend-code", {"email": "a@test.kz"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_429_TOO_MANY_REQUESTS)


class LoginTests(UsersAPITestCase):
    """POST /auth/login"""

    def setUp(self) -> None:
        super().setUp()
        self.user: CustomUser = self.create_user()

    def test_login_success(self) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/login",
            {"email": self.user.email, "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["email"], self.user.email)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)

    def test_login_wrong_password(self) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/login",
            {"email": self.user.email, "password": "Wrong12345"},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertNotIn("access", response.data)

    def test_login_not_verified_user(self) -> None:
        user: CustomUser = self.create_user(email="new@test.kz", is_active=False)

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/login",
            {"email": user.email, "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)

    def test_login_too_many_requests(self) -> None:
        for _number in range(5):
            self.client.post(
                f"{AUTH_URL}/login",
                {"email": self.user.email, "password": "Wrong12345"},
                format="json",
            )

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/login",
            {"email": self.user.email, "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_429_TOO_MANY_REQUESTS)


class LogoutTests(UsersAPITestCase):
    """POST /auth/logout"""

    def setUp(self) -> None:
        super().setUp()
        self.user: CustomUser = self.create_user()
        self.refresh: RefreshToken = RefreshToken.for_user(self.user)

    def test_logout_success(self) -> None:
        self.client.force_authenticate(user=self.user)

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/logout", {"refresh": str(self.refresh)}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        # The refresh token is in the blacklist now: no new access token.
        self.client.force_authenticate(user=None)
        response = self.client.post(
            REFRESH_URL, {"refresh": str(self.refresh)}, format="json"
        )
        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_logout_without_token(self) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/logout", {"refresh": str(self.refresh)}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_logout_invalid_refresh(self) -> None:
        self.client.force_authenticate(user=self.user)

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/logout", {"refresh": "not-a-token"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("refresh", response.data)

    def test_logout_refresh_of_another_user(self) -> None:
        other: CustomUser = self.create_user(email="other@test.kz")
        self.client.force_authenticate(user=other)

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/logout", {"refresh": str(self.refresh)}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("refresh", response.data)


class RefreshTokenTests(UsersAPITestCase):
    """POST /api/token/refresh/"""

    def setUp(self) -> None:
        super().setUp()
        self.user: CustomUser = self.create_user()
        self.refresh: RefreshToken = RefreshToken.for_user(self.user)

    def test_refresh_success(self) -> None:
        response: DRFResponse = self.client.post(
            REFRESH_URL, {"refresh": str(self.refresh)}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertIn("access", response.data)

    def test_refresh_invalid_token(self) -> None:
        response: DRFResponse = self.client.post(
            REFRESH_URL, {"refresh": "not-a-token"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_refresh_without_token(self) -> None:
        response: DRFResponse = self.client.post(REFRESH_URL, {}, format="json")

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("refresh", response.data)

    def test_refresh_access_instead_of_refresh(self) -> None:
        response: DRFResponse = self.client.post(
            REFRESH_URL, {"refresh": str(self.refresh.access_token)}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)


class PasswordResetTests(UsersAPITestCase):
    """POST /auth/password-reset"""

    @patch("apps.users.views.send_password_reset_code.delay")
    def test_password_reset_success(self, mock_delay: MagicMock) -> None:
        user: CustomUser = self.create_user()

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/password-reset", {"email": user.email}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertIsNotNone(get_otp(RESET, user.email))
        mock_delay.assert_called_once_with(user_id=user.id)

    @patch("apps.users.views.send_password_reset_code.delay")
    def test_password_reset_unknown_email(self, mock_delay: MagicMock) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/password-reset", {"email": "nobody@test.kz"}, format="json"
        )

        # Same answer, so nobody can check which emails are registered.
        self.assertEqual(response.status_code, HTTP_200_OK)
        mock_delay.assert_not_called()

    def test_password_reset_invalid_email(self) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/password-reset", {"email": "not-an-email"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("email", response.data)

    @patch("apps.users.views.send_password_reset_code.delay")
    def test_password_reset_too_many_requests(self, mock_delay: MagicMock) -> None:
        self.client.post(
            f"{AUTH_URL}/password-reset", {"email": "a@test.kz"}, format="json"
        )

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/password-reset", {"email": "a@test.kz"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_429_TOO_MANY_REQUESTS)


class PasswordResetConfirmTests(UsersAPITestCase):
    """POST /auth/password-reset/confirm"""

    def setUp(self) -> None:
        super().setUp()
        self.user: CustomUser = self.create_user()
        self.code: str = create_otp(RESET, self.user.email)

    def get_data(self, **changes: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "email": self.user.email,
            "code": self.code,
            "new_password": NEW_PASSWORD,
        }
        data.update(changes)
        return data

    def test_password_reset_confirm_success(self) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/password-reset/confirm", self.get_data(), format="json"
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))

    def test_password_reset_confirm_wrong_code(self) -> None:
        wrong_code: str = "000000" if self.code != "000000" else "111111"

        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/password-reset/confirm",
            self.get_data(code=wrong_code),
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_password_reset_confirm_weak_password(self) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/password-reset/confirm",
            self.get_data(new_password="123"),
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("new_password", response.data)

    def test_password_reset_confirm_unknown_email(self) -> None:
        response: DRFResponse = self.client.post(
            f"{AUTH_URL}/password-reset/confirm",
            self.get_data(email="nobody@test.kz"),
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("code", response.data)


class MeTests(UsersAPITestCase):
    """GET and PATCH /auth/me"""

    def setUp(self) -> None:
        super().setUp()
        self.user: CustomUser = self.create_user()

    def test_me_success(self) -> None:
        self.client.force_authenticate(user=self.user)

        response: DRFResponse = self.client.get(f"{AUTH_URL}/me")

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["email"], self.user.email)

    def test_me_without_token(self) -> None:
        response: DRFResponse = self.client.get(f"{AUTH_URL}/me")

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_me_invalid_token(self) -> None:
        self.client.credentials(HTTP_AUTHORIZATION="JWT not-a-token")

        response: DRFResponse = self.client.get(f"{AUTH_URL}/me")

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_me_bearer_instead_of_jwt(self) -> None:
        access: str = str(RefreshToken.for_user(self.user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

        response: DRFResponse = self.client.get(f"{AUTH_URL}/me")

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)


class UpdateMeTests(UsersAPITestCase):
    """PATCH /auth/me"""

    def setUp(self) -> None:
        super().setUp()
        self.user: CustomUser = self.create_user()

    def test_update_me_success(self) -> None:
        self.client.force_authenticate(user=self.user)

        response: DRFResponse = self.client.patch(
            f"{AUTH_URL}/me", {"full_name": "New Name"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertEqual(self.user.full_name, "New Name")

    def test_update_me_without_token(self) -> None:
        response: DRFResponse = self.client.patch(
            f"{AUTH_URL}/me", {"full_name": "New Name"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_update_me_empty_name(self) -> None:
        self.client.force_authenticate(user=self.user)

        response: DRFResponse = self.client.patch(
            f"{AUTH_URL}/me", {"full_name": ""}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("full_name", response.data)

    def test_update_me_too_long_name(self) -> None:
        self.client.force_authenticate(user=self.user)

        response: DRFResponse = self.client.patch(
            f"{AUTH_URL}/me", {"full_name": "a" * 300}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("full_name", response.data)


class ChangeLanguageTests(UsersAPITestCase):
    """PATCH /auth/me/language"""

    def setUp(self) -> None:
        super().setUp()
        self.user: CustomUser = self.create_user()

    def test_change_language_success(self) -> None:
        self.client.force_authenticate(user=self.user)

        response: DRFResponse = self.client.patch(
            f"{AUTH_URL}/me/language", {"preferred_language": "kk"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertEqual(self.user.preferred_language, "kk")
        # The language is in Redis too, the middleware reads it from there.
        self.assertEqual(
            cache.get(USER_LANGUAGE_KEY.format(user_id=self.user.id)), "kk"
        )

    def test_change_language_without_token(self) -> None:
        response: DRFResponse = self.client.patch(
            f"{AUTH_URL}/me/language", {"preferred_language": "kk"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_change_language_unknown_language(self) -> None:
        self.client.force_authenticate(user=self.user)

        response: DRFResponse = self.client.patch(
            f"{AUTH_URL}/me/language", {"preferred_language": "de"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("preferred_language", response.data)

    def test_change_language_empty_body(self) -> None:
        self.client.force_authenticate(user=self.user)

        response: DRFResponse = self.client.patch(
            f"{AUTH_URL}/me/language", {}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("preferred_language", response.data)


# ==================== BLOGGER PROFILES ====================


class BloggerProfileTestCase(UsersAPITestCase):
    """Two bloggers with profiles, one business and two niches."""

    def setUp(self) -> None:
        super().setUp()
        self.blogger: CustomUser = self.create_user(email="blogger@test.kz")
        self.other_blogger: CustomUser = self.create_user(email="other@test.kz")
        self.business: CustomUser = self.create_user(
            email="business@test.kz", role=UserRole.BUSINESS
        )
        self.niche: Niche = Niche.objects.create(name="Food", slug="food")
        self.other_niche: Niche = Niche.objects.create(name="Tech", slug="tech")
        self.profile: BloggerProfile = BloggerProfile.objects.create(
            user=self.blogger,
            nickname="dana",
            city="Almaty",
            price_per_post=50_000,
        )
        self.profile.niches.add(self.niche)
        self.other_profile: BloggerProfile = BloggerProfile.objects.create(
            user=self.other_blogger,
            nickname="dias",
            city="Astana",
            price_per_post=200_000,
        )


class BloggerProfileListTests(BloggerProfileTestCase):
    """GET /blogger-profiles"""

    def test_list_success(self) -> None:
        self.client.force_authenticate(user=self.business)

        response: DRFResponse = self.client.get(BLOGGERS_URL)

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)
        self.assertIn("total_pages", response.data)

    def test_list_without_token(self) -> None:
        response: DRFResponse = self.client.get(BLOGGERS_URL)

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)

    def test_list_page_does_not_exist(self) -> None:
        self.client.force_authenticate(user=self.business)

        response: DRFResponse = self.client.get(BLOGGERS_URL, {"page": 99})

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_list_deleted_profile_is_hidden(self) -> None:
        self.other_profile.delete()
        self.client.force_authenticate(user=self.business)

        response: DRFResponse = self.client.get(BLOGGERS_URL)

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)


class BloggerProfileCreateTests(BloggerProfileTestCase):
    """POST /blogger-profiles"""

    def setUp(self) -> None:
        super().setUp()
        self.new_blogger: CustomUser = self.create_user(email="new@test.kz")
        self.data: dict[str, Any] = {
            "nickname": "aruzhan",
            "city": "Almaty",
            "price_per_post": "30000.00",
            "niches": [self.niche.id],
        }

    def test_create_success(self) -> None:
        self.client.force_authenticate(user=self.new_blogger)

        response: DRFResponse = self.client.post(BLOGGERS_URL, self.data, format="json")

        self.assertEqual(response.status_code, HTTP_201_CREATED)
        self.assertEqual(response.data["user"], self.new_blogger.id)
        self.assertEqual(len(response.data["niches"]), 1)

    def test_create_by_business(self) -> None:
        self.client.force_authenticate(user=self.business)

        response: DRFResponse = self.client.post(BLOGGERS_URL, self.data, format="json")

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_create_second_profile(self) -> None:
        self.client.force_authenticate(user=self.blogger)

        response: DRFResponse = self.client.post(BLOGGERS_URL, self.data, format="json")

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)

    def test_create_nickname_taken(self) -> None:
        self.client.force_authenticate(user=self.new_blogger)

        response: DRFResponse = self.client.post(
            BLOGGERS_URL, {**self.data, "nickname": "DANA"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("nickname", response.data)


class BloggerProfileRetrieveTests(BloggerProfileTestCase):
    """GET /blogger-profiles/<id>"""

    def test_retrieve_success(self) -> None:
        self.client.force_authenticate(user=self.business)

        response: DRFResponse = self.client.get(f"{BLOGGERS_URL}/{self.profile.id}")

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["nickname"], "dana")
        self.assertEqual(len(response.data["niches"]), 1)

    def test_retrieve_not_found(self) -> None:
        self.client.force_authenticate(user=self.business)

        response: DRFResponse = self.client.get(f"{BLOGGERS_URL}/99999")

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_retrieve_id_not_a_number(self) -> None:
        self.client.force_authenticate(user=self.business)

        response: DRFResponse = self.client.get(f"{BLOGGERS_URL}/abc")

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)

    def test_retrieve_without_token(self) -> None:
        response: DRFResponse = self.client.get(f"{BLOGGERS_URL}/{self.profile.id}")

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)


class BloggerProfileUpdateTests(BloggerProfileTestCase):
    """PATCH /blogger-profiles/<id>"""

    def test_update_success(self) -> None:
        self.client.force_authenticate(user=self.blogger)

        response: DRFResponse = self.client.patch(
            f"{BLOGGERS_URL}/{self.profile.id}", {"city": "Shymkent"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.city, "Shymkent")

    def test_update_not_owner(self) -> None:
        self.client.force_authenticate(user=self.other_blogger)

        response: DRFResponse = self.client.patch(
            f"{BLOGGERS_URL}/{self.profile.id}", {"city": "Shymkent"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.city, "Almaty")

    def test_update_negative_price(self) -> None:
        self.client.force_authenticate(user=self.blogger)

        response: DRFResponse = self.client.patch(
            f"{BLOGGERS_URL}/{self.profile.id}",
            {"price_per_post": "-100"},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("price_per_post", response.data)

    def test_update_not_found(self) -> None:
        self.client.force_authenticate(user=self.blogger)

        response: DRFResponse = self.client.patch(
            f"{BLOGGERS_URL}/99999", {"city": "Shymkent"}, format="json"
        )

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)


class BloggerProfileDestroyTests(BloggerProfileTestCase):
    """DELETE /blogger-profiles/<id>"""

    def test_destroy_success(self) -> None:
        self.client.force_authenticate(user=self.blogger)

        response: DRFResponse = self.client.delete(f"{BLOGGERS_URL}/{self.profile.id}")

        self.assertEqual(response.status_code, HTTP_204_NO_CONTENT)
        # Soft delete: the row stays, but it is not alive.
        self.assertFalse(
            BloggerProfile.objects.alive().filter(id=self.profile.id).exists()
        )
        self.assertTrue(BloggerProfile.objects.filter(id=self.profile.id).exists())

    def test_destroy_not_owner(self) -> None:
        self.client.force_authenticate(user=self.other_blogger)

        response: DRFResponse = self.client.delete(f"{BLOGGERS_URL}/{self.profile.id}")

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)

    def test_destroy_not_found(self) -> None:
        self.client.force_authenticate(user=self.blogger)

        response: DRFResponse = self.client.delete(f"{BLOGGERS_URL}/99999")

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_destroy_without_token(self) -> None:
        response: DRFResponse = self.client.delete(f"{BLOGGERS_URL}/{self.profile.id}")

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)


class BloggerProfileMeTests(BloggerProfileTestCase):
    """GET /blogger-profiles/me"""

    def test_me_success(self) -> None:
        self.client.force_authenticate(user=self.blogger)

        response: DRFResponse = self.client.get(f"{BLOGGERS_URL}/me")

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["id"], self.profile.id)

    def test_me_business_has_no_profile(self) -> None:
        self.client.force_authenticate(user=self.business)

        response: DRFResponse = self.client.get(f"{BLOGGERS_URL}/me")

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_me_profile_deleted(self) -> None:
        self.profile.delete()
        self.client.force_authenticate(user=self.blogger)

        response: DRFResponse = self.client.get(f"{BLOGGERS_URL}/me")

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)

    def test_me_without_token(self) -> None:
        response: DRFResponse = self.client.get(f"{BLOGGERS_URL}/me")

        self.assertEqual(response.status_code, HTTP_401_UNAUTHORIZED)


class BloggerProfileSearchTests(BloggerProfileTestCase):
    """GET /blogger-profiles/search"""

    def test_search_success(self) -> None:
        self.client.force_authenticate(user=self.business)

        response: DRFResponse = self.client.get(
            f"{BLOGGERS_URL}/search",
            {"niche": self.niche.id, "city": "almaty", "price_max": "100000"},
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["nickname"], "dana")

    def test_search_min_bigger_than_max(self) -> None:
        self.client.force_authenticate(user=self.business)

        response: DRFResponse = self.client.get(
            f"{BLOGGERS_URL}/search", {"price_min": "500", "price_max": "100"}
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("price_min", response.data)

    def test_search_niche_not_a_number(self) -> None:
        self.client.force_authenticate(user=self.business)

        response: DRFResponse = self.client.get(
            f"{BLOGGERS_URL}/search", {"niche": "food"}
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("niche", response.data)

    def test_search_too_many_requests(self) -> None:
        self.client.force_authenticate(user=self.business)
        for _number in range(20):
            self.client.get(f"{BLOGGERS_URL}/search")

        response: DRFResponse = self.client.get(f"{BLOGGERS_URL}/search")

        self.assertEqual(response.status_code, HTTP_429_TOO_MANY_REQUESTS)


class BloggerProfileNichesTests(BloggerProfileTestCase):
    """PUT /blogger-profiles/<id>/niches"""

    def test_set_niches_success(self) -> None:
        self.client.force_authenticate(user=self.blogger)

        response: DRFResponse = self.client.put(
            f"{BLOGGERS_URL}/{self.profile.id}/niches",
            {"niches": [self.niche.id, self.other_niche.id]},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_200_OK)
        self.assertEqual(self.profile.niches.count(), 2)

    def test_set_niches_not_owner(self) -> None:
        self.client.force_authenticate(user=self.other_blogger)

        response: DRFResponse = self.client.put(
            f"{BLOGGERS_URL}/{self.profile.id}/niches",
            {"niches": [self.other_niche.id]},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_403_FORBIDDEN)
        self.assertEqual(self.profile.niches.count(), 1)

    def test_set_niches_unknown_niche(self) -> None:
        self.client.force_authenticate(user=self.blogger)

        response: DRFResponse = self.client.put(
            f"{BLOGGERS_URL}/{self.profile.id}/niches",
            {"niches": [99999]},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_400_BAD_REQUEST)
        self.assertIn("niches", response.data)

    def test_set_niches_profile_not_found(self) -> None:
        self.client.force_authenticate(user=self.blogger)

        response: DRFResponse = self.client.put(
            f"{BLOGGERS_URL}/99999/niches",
            {"niches": [self.niche.id]},
            format="json",
        )

        self.assertEqual(response.status_code, HTTP_404_NOT_FOUND)
