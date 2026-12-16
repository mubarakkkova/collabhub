"""Views of the users app."""

# Python modules
import time
from typing import Any

# Django modules
from django.core.cache import cache
from django.db.models import Prefetch, Q, QuerySet, Sum
from django.utils import translation
from django.utils.translation import gettext_lazy as _

# Django REST Framework
from drf_spectacular.utils import OpenApiResponse, extend_schema, inline_serializer
from rest_framework.decorators import action
from rest_framework.permissions import (
    AllowAny,
    BasePermission,
    IsAdminUser,
    IsAuthenticated,
)
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response as DRFResponse
from rest_framework.serializers import CharField, IntegerField
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_201_CREATED,
    HTTP_204_NO_CONTENT,
    HTTP_404_NOT_FOUND,
)
from rest_framework.viewsets import ViewSet
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenRefreshView

# Project modules
from apps.abstracts.decorators import (
    find_queryset_object_by_query_pk,
    validate_serializer_data,
)
from apps.abstracts.middleware import USER_LANGUAGE_KEY, USER_LANGUAGE_TIMEOUT
from apps.abstracts.mixins import DRFResponseMixin
from apps.abstracts.pagination import CustomPageNumberPagination
from apps.abstracts.ratelimit import rate_limit
from apps.users.models import (
    BloggerProfile,
    BusinessProfile,
    CustomUser,
    Niche,
    SocialAccount,
)
from apps.users.otp import RESET, VERIFY, create_otp
from apps.users.permissions import (
    IsAccountOwner,
    IsAdminOrReadOnly,
    IsBlogger,
    IsBusiness,
    IsProfileOwner,
)
from apps.users.serializers import (
    JWT_BLACKLIST_KEY,
    BlacklistTokenRefreshSerializer,
    BloggerNichesSerializer,
    BloggerProfileCreateSerializer,
    BloggerProfileDetailSerializer,
    BloggerProfileListSerializer,
    BloggerProfileUpdateSerializer,
    BloggerSearchSerializer,
    BusinessProfileCreateSerializer,
    BusinessProfileDetailSerializer,
    BusinessProfileFilterSerializer,
    BusinessProfileListSerializer,
    BusinessProfileUpdateSerializer,
    CustomUserDetailSerializer,
    CustomUserFilterSerializer,
    CustomUserListSerializer,
    CustomUserMeSerializer,
    CustomUserUpdateSerializer,
    EmailSerializer,
    LanguageSerializer,
    LoginSerializer,
    LogoutSerializer,
    NicheCreateSerializer,
    NicheDetailSerializer,
    NicheListSerializer,
    NicheUpdateSerializer,
    PasswordResetConfirmSerializer,
    RegisterSerializer,
    SocialAccountCreateSerializer,
    SocialAccountDetailSerializer,
    SocialAccountFilterSerializer,
    SocialAccountListSerializer,
    SocialAccountUpdateSerializer,
    VerifyEmailSerializer,
)
from apps.users.tasks import send_password_reset_code, send_verification_code

NICHES_CACHE_KEY = "users:niches:{language}"
NICHES_CACHE_TIMEOUT = 60 * 60  # 1 hour

# ----------------------------------------------
# Swagger: answers that repeat in many endpoints
#
RESPONSE_400 = OpenApiResponse(description="Invalid data or the ID is not a number.")
RESPONSE_401 = OpenApiResponse(description="No token or the token is not valid.")
RESPONSE_403 = OpenApiResponse(description="You don't have permission for this.")
RESPONSE_404 = OpenApiResponse(description="Not found.")
RESPONSE_429 = OpenApiResponse(description="Too many requests. Try again later.")
DETAIL_SCHEMA = inline_serializer(name="Detail", fields={"detail": CharField()})
TOKENS_SCHEMA = inline_serializer(
    name="AuthTokens",
    fields={
        "id": IntegerField(),
        "email": CharField(),
        "full_name": CharField(),
        "role": CharField(),
        "preferred_language": CharField(),
        "access": CharField(),
        "refresh": CharField(),
    },
)
LANGUAGE_SCHEMA = inline_serializer(
    name="LanguageChanged",
    fields={"preferred_language": CharField(), "detail": CharField()},
)


class BlacklistTokenRefreshView(TokenRefreshView):
    """POST /api/token/refresh/: a new access token, if refresh is not blacklisted."""

    serializer_class = BlacklistTokenRefreshSerializer


class AuthViewSet(DRFResponseMixin, ViewSet):
    """Registration, login, logout, password reset and the own account."""

    permission_classes = (AllowAny,)

    def get_tokens(self, user: CustomUser) -> dict[str, Any]:
        """Make access and refresh tokens for the user."""
        refresh_token: RefreshToken = RefreshToken.for_user(user)
        return {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "preferred_language": user.preferred_language,
            "access": str(refresh_token.access_token),
            "refresh": str(refresh_token),
        }

    @extend_schema(
        request=RegisterSerializer,
        responses={201: CustomUserMeSerializer, 400: RESPONSE_400, 429: RESPONSE_429},
    )
    @action(
        methods=("POST",),
        detail=False,
        url_path="register",
        url_name="register",
    )
    @rate_limit(scope="ip", limit=3, period="minute")
    @validate_serializer_data(serializer_class=RegisterSerializer)
    def register(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Create a not active user and send a code to the email."""
        serializer: RegisterSerializer = kwargs["serializer"]
        user: CustomUser = serializer.save()
        create_otp(VERIFY, user.email)
        send_verification_code.delay(user_id=user.id)
        return self.get_drf_response(
            request=request,
            data=user,
            serializer_class=CustomUserMeSerializer,
            status_code=HTTP_201_CREATED,
        )

    @extend_schema(
        request=VerifyEmailSerializer,
        responses={200: TOKENS_SCHEMA, 400: RESPONSE_400, 429: RESPONSE_429},
    )
    @action(
        methods=("POST",),
        detail=False,
        url_path="verify-email",
        url_name="verify-email",
    )
    @rate_limit(scope="ip", limit=5, period="minute")
    @validate_serializer_data(serializer_class=VerifyEmailSerializer)
    def verify_email(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """The code is right: turn the user on and give tokens at once."""
        user: CustomUser = kwargs["validated_data"]["user"]
        user.is_active = True
        user.is_email_verified = True
        user.save(update_fields=["is_active", "is_email_verified", "updated_at"])
        return DRFResponse(data=self.get_tokens(user), status=HTTP_200_OK)

    @extend_schema(
        request=EmailSerializer,
        responses={200: DETAIL_SCHEMA, 400: RESPONSE_400, 429: RESPONSE_429},
    )
    @action(
        methods=("POST",),
        detail=False,
        url_path="resend-code",
        url_name="resend-code",
    )
    @rate_limit(scope="user_or_ip", limit=1, period="minute")
    @validate_serializer_data(serializer_class=EmailSerializer)
    def resend_code(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """Make a new code instead of the old one and send it."""
        email: str = kwargs["validated_data"]["email"]
        user: CustomUser | None = (
            CustomUser.objects.alive()
            .filter(email=email, is_email_verified=False)
            .first()
        )
        if user is not None:
            create_otp(VERIFY, user.email)
            send_verification_code.delay(user_id=user.id)
        return DRFResponse(
            data={"detail": _("If this email waits for a code, we sent a new one.")},
            status=HTTP_200_OK,
        )

    @extend_schema(
        request=LoginSerializer,
        responses={200: TOKENS_SCHEMA, 400: RESPONSE_400, 429: RESPONSE_429},
    )
    @action(
        methods=("POST",),
        detail=False,
        url_path="login",
        url_name="login",
    )
    @rate_limit(scope="ip", limit=5, period="minute")
    @validate_serializer_data(serializer_class=LoginSerializer)
    def login(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Check email and password, give access and refresh tokens."""
        user: CustomUser = kwargs["validated_data"]["user"]
        return DRFResponse(data=self.get_tokens(user), status=HTTP_200_OK)

    @extend_schema(
        request=LogoutSerializer,
        responses={200: DETAIL_SCHEMA, 400: RESPONSE_400, 401: RESPONSE_401},
    )
    @action(
        methods=("POST",),
        detail=False,
        url_path="logout",
        url_name="logout",
        permission_classes=(IsAuthenticated,),
    )
    @validate_serializer_data(serializer_class=LogoutSerializer)
    def logout(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Put the refresh token into the blacklist until it ends by itself."""
        token: RefreshToken = kwargs["validated_data"]["refresh"]
        seconds_left: int = token["exp"] - int(time.time())
        cache.set(JWT_BLACKLIST_KEY.format(jti=token["jti"]), 1, seconds_left)
        return DRFResponse(
            data={"detail": _("You have logged out.")},
            status=HTTP_200_OK,
        )

    @extend_schema(
        request=EmailSerializer,
        responses={200: DETAIL_SCHEMA, 400: RESPONSE_400, 429: RESPONSE_429},
    )
    @action(
        methods=("POST",),
        detail=False,
        url_path="password-reset",
        url_name="password-reset",
    )
    @rate_limit(scope="user_or_ip", limit=1, period="minute")
    @validate_serializer_data(serializer_class=EmailSerializer)
    def password_reset(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """Send a code for a new password. The answer is the same for any email."""
        email: str = kwargs["validated_data"]["email"]
        user: CustomUser | None = (
            CustomUser.objects.alive().filter(email=email, is_active=True).first()
        )
        if user is not None:
            create_otp(RESET, user.email)
            send_password_reset_code.delay(user_id=user.id)
        return DRFResponse(
            data={"detail": _("If this email is registered, we sent a code to it.")},
            status=HTTP_200_OK,
        )

    @extend_schema(
        request=PasswordResetConfirmSerializer,
        responses={200: DETAIL_SCHEMA, 400: RESPONSE_400},
    )
    @action(
        methods=("POST",),
        detail=False,
        url_path="password-reset/confirm",
        url_name="password-reset-confirm",
    )
    @validate_serializer_data(serializer_class=PasswordResetConfirmSerializer)
    def password_reset_confirm(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """The code is right: save the new password."""
        validated_data: dict[str, Any] = kwargs["validated_data"]
        user: CustomUser = validated_data["user"]
        user.set_password(validated_data["new_password"])
        user.save(update_fields=["password", "updated_at"])
        return DRFResponse(
            data={"detail": _("The password has been changed.")},
            status=HTTP_200_OK,
        )

    @extend_schema(responses={200: CustomUserMeSerializer, 401: RESPONSE_401})
    @action(
        methods=("GET",),
        detail=False,
        url_path="me",
        url_name="me",
        permission_classes=(IsAuthenticated,),
    )
    def me(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """The account of the logged-in user."""
        return self.get_drf_response(
            request=request,
            data=request.user,
            serializer_class=CustomUserMeSerializer,
        )

    @extend_schema(
        request=CustomUserUpdateSerializer,
        responses={200: CustomUserMeSerializer, 400: RESPONSE_400, 401: RESPONSE_401},
    )
    @me.mapping.patch
    @validate_serializer_data(serializer_class=CustomUserUpdateSerializer)
    def update_me(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Change the name of the logged-in user."""
        user: CustomUser = request.user
        for field, value in kwargs["validated_data"].items():
            setattr(user, field, value)
        user.save()
        return self.get_drf_response(
            request=request,
            data=user,
            serializer_class=CustomUserMeSerializer,
        )

    @extend_schema(
        request=LanguageSerializer,
        responses={200: LANGUAGE_SCHEMA, 400: RESPONSE_400, 401: RESPONSE_401},
    )
    @action(
        methods=("PATCH",),
        detail=False,
        url_path="me/language",
        url_name="me-language",
        permission_classes=(IsAuthenticated,),
    )
    @validate_serializer_data(serializer_class=LanguageSerializer)
    def change_language(
        self, request: DRFRequest, *args: Any, **kwargs: Any
    ) -> DRFResponse:
        """Save the language in the database and in Redis at once."""
        user: CustomUser = request.user
        language: str = kwargs["validated_data"]["preferred_language"]
        user.preferred_language = language
        user.save(update_fields=["preferred_language", "updated_at"])
        cache.set(
            USER_LANGUAGE_KEY.format(user_id=user.id),
            language,
            USER_LANGUAGE_TIMEOUT,
        )
        translation.activate(language)
        return DRFResponse(
            data={
                "preferred_language": language,
                "detail": _("The language has been changed."),
            },
            status=HTTP_200_OK,
        )


class UserViewSet(DRFResponseMixin, ViewSet):
    """Users: the list for the admin, one user, block and unblock."""

    queryset = CustomUser.objects.alive()
    permission_classes = (IsAuthenticated, IsAccountOwner | IsAdminUser)

    def get_permissions(self) -> list[BasePermission]:
        """The list of all users is only for the admin."""
        if self.action == "list":
            return [IsAdminUser()]
        return super().get_permissions()

    @extend_schema(
        parameters=[CustomUserFilterSerializer],
        responses={
            200: CustomUserListSerializer(many=True),
            400: RESPONSE_400,
            403: RESPONSE_403,
        },
    )
    @validate_serializer_data(serializer_class=CustomUserFilterSerializer)
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """All users that are not deleted, ?role=&is_active=&search=."""
        filters: dict[str, Any] = kwargs["validated_data"]
        users: QuerySet[CustomUser] = self.queryset.all()

        if "role" in filters:
            users = users.filter(role=filters["role"])
        if filters.get("is_active") is not None:
            users = users.filter(is_active=filters["is_active"])
        if "search" in filters:
            users = users.filter(
                Q(email__icontains=filters["search"])
                | Q(full_name__icontains=filters["search"])
            )

        return self.get_drf_response(
            request=request,
            data=users,
            serializer_class=CustomUserListSerializer,
            many=True,
            paginator=CustomPageNumberPagination(),
        )

    @extend_schema(
        responses={
            200: CustomUserDetailSerializer,
            400: RESPONSE_400,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("User"))
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """One user."""
        user: CustomUser = kwargs["object"]
        self.check_object_permissions(request, user)
        return self.get_drf_response(
            request=request,
            data=user,
            serializer_class=CustomUserDetailSerializer,
        )

    @extend_schema(
        request=CustomUserUpdateSerializer,
        responses={
            200: CustomUserDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("User"))
    @validate_serializer_data(serializer_class=CustomUserUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Change the name of a user."""
        self.check_object_permissions(request, kwargs["object"])
        serializer: CustomUserUpdateSerializer = kwargs["serializer"]
        user: CustomUser = serializer.save()
        return self.get_drf_response(
            request=request,
            data=user,
            serializer_class=CustomUserDetailSerializer,
        )

    # PATCH: the same method, the decorator sees PATCH and sets partial=True
    partial_update = update

    @extend_schema(
        responses={204: None, 400: RESPONSE_400, 403: RESPONSE_403, 404: RESPONSE_404},
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("User"))
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Soft delete: the user stays in the database, but can't log in."""
        user: CustomUser = kwargs["object"]
        self.check_object_permissions(request, user)
        user.is_active = False
        user.save(update_fields=["is_active", "updated_at"])
        user.delete()
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    @extend_schema(
        request=None,
        responses={
            200: CustomUserDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @action(
        methods=("POST",),
        detail=True,
        url_path="block",
        url_name="block",
        permission_classes=(IsAdminUser,),
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("User"))
    def block(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """The admin turns the account off: login doesn't work."""
        user: CustomUser = kwargs["object"]
        self.check_object_permissions(request, user)
        user.is_active = False
        user.save(update_fields=["is_active", "updated_at"])
        return self.get_drf_response(
            request=request,
            data=user,
            serializer_class=CustomUserDetailSerializer,
        )

    @extend_schema(
        request=None,
        responses={
            200: CustomUserDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @action(
        methods=("POST",),
        detail=True,
        url_path="unblock",
        url_name="unblock",
        permission_classes=(IsAdminUser,),
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("User"))
    def unblock(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """The admin turns the account on again."""
        user: CustomUser = kwargs["object"]
        self.check_object_permissions(request, user)
        user.is_active = True
        user.save(update_fields=["is_active", "updated_at"])
        return self.get_drf_response(
            request=request,
            data=user,
            serializer_class=CustomUserDetailSerializer,
        )


class NicheViewSet(DRFResponseMixin, ViewSet):
    """Niches: everybody reads, the list comes from Redis."""

    queryset = Niche.objects.alive()
    permission_classes = (IsAuthenticated, IsAdminOrReadOnly)

    @extend_schema(responses={200: NicheListSerializer(many=True)})
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """All niches. The first request goes to the database, then to Redis."""
        key: str = NICHES_CACHE_KEY.format(language=translation.get_language())
        data: Any = cache.get(key)
        if data is None:
            niches: QuerySet[Niche] = self.queryset.all()
            data = NicheListSerializer(niches, many=True).data
            cache.set(key, data, NICHES_CACHE_TIMEOUT)
        return DRFResponse(data=data, status=HTTP_200_OK)

    @extend_schema(
        request=NicheCreateSerializer,
        responses={201: NicheDetailSerializer, 400: RESPONSE_400, 403: RESPONSE_403},
    )
    @validate_serializer_data(serializer_class=NicheCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """A new niche."""
        serializer: NicheCreateSerializer = kwargs["serializer"]
        niche: Niche = serializer.save()
        cache.delete_pattern(NICHES_CACHE_KEY.format(language="*"))
        return self.get_drf_response(
            request=request,
            data=niche,
            serializer_class=NicheDetailSerializer,
            status_code=HTTP_201_CREATED,
        )

    @extend_schema(
        responses={200: NicheDetailSerializer, 400: RESPONSE_400, 404: RESPONSE_404},
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Niche"))
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """One niche."""
        niche: Niche = kwargs["object"]
        self.check_object_permissions(request, niche)
        return self.get_drf_response(
            request=request,
            data=niche,
            serializer_class=NicheDetailSerializer,
        )

    @extend_schema(
        request=NicheUpdateSerializer,
        responses={
            200: NicheDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Niche"))
    @validate_serializer_data(serializer_class=NicheUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Change a niche and delete the old list from Redis."""
        self.check_object_permissions(request, kwargs["object"])
        serializer: NicheUpdateSerializer = kwargs["serializer"]
        niche: Niche = serializer.save()
        cache.delete_pattern(NICHES_CACHE_KEY.format(language="*"))
        return self.get_drf_response(
            request=request,
            data=niche,
            serializer_class=NicheDetailSerializer,
        )

    # PATCH: the same method, the decorator sees PATCH and sets partial=True
    partial_update = update

    @extend_schema(
        responses={204: None, 400: RESPONSE_400, 403: RESPONSE_403, 404: RESPONSE_404},
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Niche"))
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Soft delete a niche and delete the old list from Redis."""
        niche: Niche = kwargs["object"]
        self.check_object_permissions(request, niche)
        niche.delete()
        cache.delete_pattern(NICHES_CACHE_KEY.format(language="*"))
        return DRFResponse(status=HTTP_204_NO_CONTENT)


class BusinessProfileViewSet(DRFResponseMixin, ViewSet):
    """Business profiles: everybody reads, the owner changes."""

    queryset = BusinessProfile.objects.alive().select_related("user")

    def get_permissions(self) -> list[BasePermission]:
        """Create: only a business. Change and delete: the owner or the admin."""
        if self.action == "create":
            return [IsAuthenticated(), IsBusiness()]
        if self.action in ("update", "partial_update", "destroy"):
            return [IsAuthenticated(), (IsProfileOwner | IsAdminUser)()]
        return super().get_permissions()

    @extend_schema(
        parameters=[BusinessProfileFilterSerializer],
        responses={200: BusinessProfileListSerializer(many=True), 400: RESPONSE_400},
    )
    @validate_serializer_data(serializer_class=BusinessProfileFilterSerializer)
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """All business profiles: ?city=&search="""
        filters: dict[str, Any] = kwargs["validated_data"]
        profiles: QuerySet[BusinessProfile] = self.queryset.all()

        if "city" in filters:
            profiles = profiles.filter(city__iexact=filters["city"])
        if "search" in filters:
            profiles = profiles.filter(
                Q(company_name__icontains=filters["search"])
                | Q(description__icontains=filters["search"])
            )

        return self.get_drf_response(
            request=request,
            data=profiles,
            serializer_class=BusinessProfileListSerializer,
            many=True,
            paginator=CustomPageNumberPagination(),
        )

    @extend_schema(
        request=BusinessProfileCreateSerializer,
        responses={
            201: BusinessProfileDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
        },
    )
    @validate_serializer_data(serializer_class=BusinessProfileCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """A profile for the logged-in user. The user is not taken from the body."""
        serializer: BusinessProfileCreateSerializer = kwargs["serializer"]
        profile: BusinessProfile = serializer.save(user=request.user)
        return self.get_drf_response(
            request=request,
            data=profile,
            serializer_class=BusinessProfileDetailSerializer,
            status_code=HTTP_201_CREATED,
        )

    @extend_schema(
        responses={
            200: BusinessProfileDetailSerializer,
            400: RESPONSE_400,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Profile"))
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """One business profile."""
        profile: BusinessProfile = kwargs["object"]
        self.check_object_permissions(request, profile)
        return self.get_drf_response(
            request=request,
            data=profile,
            serializer_class=BusinessProfileDetailSerializer,
        )

    @extend_schema(
        request=BusinessProfileUpdateSerializer,
        responses={
            200: BusinessProfileDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Profile"))
    @validate_serializer_data(serializer_class=BusinessProfileUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Change the profile."""
        self.check_object_permissions(request, kwargs["object"])
        serializer: BusinessProfileUpdateSerializer = kwargs["serializer"]
        profile: BusinessProfile = serializer.save()
        return self.get_drf_response(
            request=request,
            data=profile,
            serializer_class=BusinessProfileDetailSerializer,
        )

    # PATCH: the same method, the decorator sees PATCH and sets partial=True
    partial_update = update

    @extend_schema(
        responses={204: None, 400: RESPONSE_400, 403: RESPONSE_403, 404: RESPONSE_404},
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Profile"))
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Soft delete the profile."""
        profile: BusinessProfile = kwargs["object"]
        self.check_object_permissions(request, profile)
        profile.delete()
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    @extend_schema(
        responses={200: BusinessProfileDetailSerializer, 404: RESPONSE_404},
    )
    @action(methods=("GET",), detail=False, url_path="me", url_name="me")
    def me(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """The business profile of the logged-in user."""
        profile: BusinessProfile | None = self.queryset.filter(
            user=request.user
        ).first()
        if profile is None:
            return DRFResponse(
                data={"detail": _("You don't have a business profile yet.")},
                status=HTTP_404_NOT_FOUND,
            )
        return self.get_drf_response(
            request=request,
            data=profile,
            serializer_class=BusinessProfileDetailSerializer,
        )


class BloggerProfileViewSet(DRFResponseMixin, ViewSet):
    """Blogger profiles: list, search, niches of a blogger."""

    queryset = (
        BloggerProfile.objects.alive()
        .select_related("user")
        .prefetch_related(
            Prefetch("niches", queryset=Niche.objects.alive()),
            Prefetch("social_accounts", queryset=SocialAccount.objects.alive()),
        )
        .annotate(
            followers_total=Sum(
                "social_accounts__followers_count",
                filter=Q(social_accounts__deleted_at__isnull=True),
                default=0,
            ),
        )
        .order_by("nickname")
    )

    def get_permissions(self) -> list[BasePermission]:
        """Create: only a blogger. Change, delete, niches: the owner or the admin."""
        if self.action == "create":
            return [IsAuthenticated(), IsBlogger()]
        if self.action in ("update", "partial_update", "destroy", "set_niches"):
            return [IsAuthenticated(), (IsProfileOwner | IsAdminUser)()]
        return super().get_permissions()

    @extend_schema(responses={200: BloggerProfileListSerializer(many=True)})
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """All bloggers, page by page."""
        return self.get_drf_response(
            request=request,
            data=self.queryset.all(),
            serializer_class=BloggerProfileListSerializer,
            many=True,
            paginator=CustomPageNumberPagination(),
        )

    @extend_schema(
        request=BloggerProfileCreateSerializer,
        responses={
            201: BloggerProfileDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
        },
    )
    @validate_serializer_data(serializer_class=BloggerProfileCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """A profile for the logged-in blogger."""
        serializer: BloggerProfileCreateSerializer = kwargs["serializer"]
        profile: BloggerProfile = serializer.save(user=request.user)
        return self.get_drf_response(
            request=request,
            data=self.queryset.get(pk=profile.pk),
            serializer_class=BloggerProfileDetailSerializer,
            status_code=HTTP_201_CREATED,
        )

    @extend_schema(
        responses={
            200: BloggerProfileDetailSerializer,
            400: RESPONSE_400,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Profile"))
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """One blogger with niches and social accounts."""
        profile: BloggerProfile = kwargs["object"]
        self.check_object_permissions(request, profile)
        return self.get_drf_response(
            request=request,
            data=profile,
            serializer_class=BloggerProfileDetailSerializer,
        )

    @extend_schema(
        request=BloggerProfileUpdateSerializer,
        responses={
            200: BloggerProfileDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Profile"))
    @validate_serializer_data(serializer_class=BloggerProfileUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Change the profile."""
        self.check_object_permissions(request, kwargs["object"])
        serializer: BloggerProfileUpdateSerializer = kwargs["serializer"]
        profile: BloggerProfile = serializer.save()
        return self.get_drf_response(
            request=request,
            data=self.queryset.get(pk=profile.pk),
            serializer_class=BloggerProfileDetailSerializer,
        )

    # PATCH: the same method, the decorator sees PATCH and sets partial=True
    partial_update = update

    @extend_schema(
        responses={204: None, 400: RESPONSE_400, 403: RESPONSE_403, 404: RESPONSE_404},
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Profile"))
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Soft delete the profile."""
        profile: BloggerProfile = kwargs["object"]
        self.check_object_permissions(request, profile)
        profile.delete()
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    @extend_schema(
        responses={200: BloggerProfileDetailSerializer, 404: RESPONSE_404},
    )
    @action(methods=("GET",), detail=False, url_path="me", url_name="me")
    def me(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """The blogger profile of the logged-in user."""
        profile: BloggerProfile | None = self.queryset.filter(user=request.user).first()
        if profile is None:
            return DRFResponse(
                data={"detail": _("You don't have a blogger profile yet.")},
                status=HTTP_404_NOT_FOUND,
            )
        return self.get_drf_response(
            request=request,
            data=profile,
            serializer_class=BloggerProfileDetailSerializer,
        )

    @extend_schema(
        parameters=[BloggerSearchSerializer],
        responses={
            200: BloggerProfileListSerializer(many=True),
            400: RESPONSE_400,
            429: RESPONSE_429,
        },
    )
    @action(methods=("GET",), detail=False, url_path="search", url_name="search")
    @rate_limit(scope="user", limit=20, period="minute")
    @validate_serializer_data(serializer_class=BloggerSearchSerializer)
    def search(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Find bloggers: ?niche=1&city=Almaty&price_min=&price_max=&min_followers="""
        filters: dict[str, Any] = kwargs["validated_data"]
        bloggers: QuerySet[BloggerProfile] = self.queryset.all()

        if "niche" in filters:
            bloggers = bloggers.filter(niches__id=filters["niche"])
        if "city" in filters:
            bloggers = bloggers.filter(city__iexact=filters["city"])
        if "price_min" in filters:
            bloggers = bloggers.filter(price_per_post__gte=filters["price_min"])
        if "price_max" in filters:
            bloggers = bloggers.filter(price_per_post__lte=filters["price_max"])
        if "min_followers" in filters:
            bloggers = bloggers.filter(followers_total__gte=filters["min_followers"])

        return self.get_drf_response(
            request=request,
            data=bloggers,
            serializer_class=BloggerProfileListSerializer,
            many=True,
            paginator=CustomPageNumberPagination(),
        )

    @extend_schema(
        request=BloggerNichesSerializer,
        responses={
            200: BloggerProfileDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @action(methods=("PUT",), detail=True, url_path="niches", url_name="niches")
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Profile"))
    @validate_serializer_data(serializer_class=BloggerNichesSerializer)
    def set_niches(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Replace all niches of the blogger: {"niches": [1, 3]}."""
        profile: BloggerProfile = kwargs["object"]
        self.check_object_permissions(request, profile)
        profile.niches.set(kwargs["validated_data"]["niches"])
        return self.get_drf_response(
            request=request,
            data=self.queryset.get(pk=profile.pk),
            serializer_class=BloggerProfileDetailSerializer,
        )


class SocialAccountViewSet(DRFResponseMixin, ViewSet):
    """Social accounts of bloggers. Only the admin verifies them."""

    queryset = SocialAccount.objects.alive().select_related("blogger")

    def get_permissions(self) -> list[BasePermission]:
        """Create: only a blogger. Change and delete: the owner or the admin."""
        if self.action == "create":
            return [IsAuthenticated(), IsBlogger()]
        if self.action in ("update", "partial_update", "destroy"):
            return [IsAuthenticated(), (IsProfileOwner | IsAdminUser)()]
        return super().get_permissions()

    @extend_schema(
        parameters=[SocialAccountFilterSerializer],
        responses={200: SocialAccountListSerializer(many=True), 400: RESPONSE_400},
    )
    @validate_serializer_data(serializer_class=SocialAccountFilterSerializer)
    def list(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """All social accounts: ?platform=&is_verified=&blogger="""
        filters: dict[str, Any] = kwargs["validated_data"]
        accounts: QuerySet[SocialAccount] = self.queryset.all()

        if "platform" in filters:
            accounts = accounts.filter(platform=filters["platform"])
        if filters.get("is_verified") is not None:
            accounts = accounts.filter(is_verified=filters["is_verified"])
        if "blogger" in filters:
            accounts = accounts.filter(blogger_id=filters["blogger"])

        return self.get_drf_response(
            request=request,
            data=accounts,
            serializer_class=SocialAccountListSerializer,
            many=True,
            paginator=CustomPageNumberPagination(),
        )

    @extend_schema(
        request=SocialAccountCreateSerializer,
        responses={
            201: SocialAccountDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
        },
    )
    @validate_serializer_data(serializer_class=SocialAccountCreateSerializer)
    def create(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """A new account for the profile of the logged-in blogger."""
        serializer: SocialAccountCreateSerializer = kwargs["serializer"]
        account: SocialAccount = serializer.save()
        return self.get_drf_response(
            request=request,
            data=account,
            serializer_class=SocialAccountDetailSerializer,
            status_code=HTTP_201_CREATED,
        )

    @extend_schema(
        responses={
            200: SocialAccountDetailSerializer,
            400: RESPONSE_400,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Account"))
    def retrieve(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """One social account."""
        account: SocialAccount = kwargs["object"]
        self.check_object_permissions(request, account)
        return self.get_drf_response(
            request=request,
            data=account,
            serializer_class=SocialAccountDetailSerializer,
        )

    @extend_schema(
        request=SocialAccountUpdateSerializer,
        responses={
            200: SocialAccountDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Account"))
    @validate_serializer_data(serializer_class=SocialAccountUpdateSerializer)
    def update(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Change the account."""
        self.check_object_permissions(request, kwargs["object"])
        serializer: SocialAccountUpdateSerializer = kwargs["serializer"]
        account: SocialAccount = serializer.save()
        return self.get_drf_response(
            request=request,
            data=account,
            serializer_class=SocialAccountDetailSerializer,
        )

    # PATCH: the same method, the decorator sees PATCH and sets partial=True
    partial_update = update

    @extend_schema(
        responses={204: None, 400: RESPONSE_400, 403: RESPONSE_403, 404: RESPONSE_404},
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Account"))
    def destroy(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """Soft delete the account."""
        account: SocialAccount = kwargs["object"]
        self.check_object_permissions(request, account)
        account.delete()
        return DRFResponse(status=HTTP_204_NO_CONTENT)

    @extend_schema(
        request=None,
        responses={
            200: SocialAccountDetailSerializer,
            400: RESPONSE_400,
            403: RESPONSE_403,
            404: RESPONSE_404,
        },
    )
    @action(
        methods=("POST",),
        detail=True,
        url_path="verify",
        url_name="verify",
        permission_classes=(IsAdminUser,),
    )
    @find_queryset_object_by_query_pk(queryset=queryset, entity_name=_("Account"))
    def verify(self, request: DRFRequest, *args: Any, **kwargs: Any) -> DRFResponse:
        """The admin checked that the account belongs to the blogger."""
        account: SocialAccount = kwargs["object"]
        self.check_object_permissions(request, account)
        account.is_verified = True
        account.save(update_fields=["is_verified", "updated_at"])
        return self.get_drf_response(
            request=request,
            data=account,
            serializer_class=SocialAccountDetailSerializer,
        )
