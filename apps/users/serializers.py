"""Serializers of the users app."""

# Python modules
from typing import Any

# Django modules
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import QuerySet
from django.utils.translation import gettext_lazy as _

# Django REST Framework
from rest_framework.serializers import (
    BooleanField,
    CharField,
    ChoiceField,
    DecimalField,
    EmailField,
    IntegerField,
    ModelSerializer,
    PrimaryKeyRelatedField,
    Serializer,
    SerializerMethodField,
    ValidationError,
)
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

# Project modules
from apps.users.models import (
    BloggerProfile,
    BusinessProfile,
    CustomUser,
    Language,
    Niche,
    SocialAccount,
    SocialPlatform,
    UserRole,
)
from apps.users.otp import OTP_LENGTH, RESET, VERIFY, check_otp

PASSWORD_MAX_LEN = 128
JWT_BLACKLIST_KEY = "jwt:blacklist:{jti}"


# ---------- Auth ----------


class RegisterSerializer(ModelSerializer):
    """Data for registration. The password goes in, but never out."""

    password = CharField(write_only=True, max_length=PASSWORD_MAX_LEN)

    class Meta:
        """Meta class for RegisterSerializer."""

        model = CustomUser
        fields = (
            "email",
            "full_name",
            "role",
            "password",
            "preferred_language",
        )

    def validate_email(self, value: str) -> str:
        """Save emails in lower case, so login always finds the user."""
        email: str = value.lower()
        if CustomUser.objects.filter(email=email).exists():
            raise ValidationError(_("A user with this email already exists."))
        return email

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Check the password with the validators from AUTH_PASSWORD_VALIDATORS."""
        user: CustomUser = CustomUser(
            email=attrs["email"],
            full_name=attrs["full_name"],
        )
        try:
            validate_password(attrs["password"], user=user)
        except DjangoValidationError as error:
            raise ValidationError({"password": list(error.messages)}) from error
        return attrs

    def create(self, validated_data: dict[str, Any]) -> CustomUser:
        """Create the user with a hashed password. Not active before the code."""
        return CustomUser.objects.create_user(is_active=False, **validated_data)


class VerifyEmailSerializer(Serializer):
    """Email and the 6-digit code from the email."""

    email = EmailField()
    code = CharField(min_length=OTP_LENGTH, max_length=OTP_LENGTH)

    def validate_email(self, value: str) -> str:
        """Emails are saved in lower case."""
        return value.lower()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Find a not verified user and check the code."""
        user: CustomUser | None = (
            CustomUser.objects.alive()
            .filter(email=attrs["email"], is_email_verified=False)
            .first()
        )
        if user is None or not check_otp(VERIFY, attrs["email"], attrs["code"]):
            raise ValidationError({"code": [_("The code is wrong or expired.")]})
        attrs["user"] = user
        return attrs


class EmailSerializer(Serializer):
    """Only an email: for resend-code and password-reset."""

    email = EmailField()

    def validate_email(self, value: str) -> str:
        """Emails are saved in lower case."""
        return value.lower()


class LoginSerializer(Serializer):
    """Email and password. One error for both, so emails are not exposed."""

    email = EmailField()
    password = CharField(write_only=True, max_length=PASSWORD_MAX_LEN)

    def validate_email(self, value: str) -> str:
        """Emails are saved in lower case."""
        return value.lower()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Find an active, not deleted user and check the password."""
        user: CustomUser | None = (
            CustomUser.objects.alive()
            .filter(email=attrs["email"], is_active=True)
            .first()
        )
        if user is None or not user.check_password(attrs["password"]):
            raise ValidationError(_("Invalid email or password."))
        attrs["user"] = user
        return attrs


class LogoutSerializer(Serializer):
    """The refresh token that goes to the blacklist."""

    refresh = CharField()

    def validate_refresh(self, value: str) -> RefreshToken:
        """Turn the string into a token. A bad or old token is an error."""
        try:
            return RefreshToken(value)
        except TokenError as error:
            raise ValidationError(_("The token is invalid or expired.")) from error

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Only the owner of the token can log it out."""
        token: RefreshToken = attrs["refresh"]
        user: CustomUser = self.context["request"].user
        if str(token["user_id"]) != str(user.id):
            raise ValidationError({"refresh": [_("This token is not yours.")]})
        return attrs


class BlacklistTokenRefreshSerializer(TokenRefreshSerializer):
    """The usual refresh, but a token from the blacklist doesn't work."""

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Check the blacklist in Redis, then make a new access token."""
        token: RefreshToken = RefreshToken(attrs["refresh"])
        if cache.get(JWT_BLACKLIST_KEY.format(jti=token["jti"])) is not None:
            raise TokenError(_("Token is blacklisted"))
        return super().validate(attrs)


class PasswordResetConfirmSerializer(Serializer):
    """Email, the code from the email and a new password."""

    email = EmailField()
    code = CharField(min_length=OTP_LENGTH, max_length=OTP_LENGTH)
    new_password = CharField(write_only=True, max_length=PASSWORD_MAX_LEN)

    def validate_email(self, value: str) -> str:
        """Emails are saved in lower case."""
        return value.lower()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Check the new password first: a right code is deleted after use."""
        user: CustomUser | None = (
            CustomUser.objects.alive()
            .filter(email=attrs["email"], is_active=True)
            .first()
        )
        if user is None:
            raise ValidationError({"code": [_("The code is wrong or expired.")]})
        try:
            validate_password(attrs["new_password"], user=user)
        except DjangoValidationError as error:
            raise ValidationError({"new_password": list(error.messages)}) from error
        if not check_otp(RESET, attrs["email"], attrs["code"]):
            raise ValidationError({"code": [_("The code is wrong or expired.")]})
        attrs["user"] = user
        return attrs


# ---------- The own account ----------


class CustomUserBaseSerializer(ModelSerializer):
    """Base serializer for CustomUser. Never send it to the client."""

    class Meta:
        """Meta class for CustomUserBaseSerializer."""

        model = CustomUser
        fields = "__all__"


class CustomUserMeSerializer(CustomUserBaseSerializer):
    """The own account: what the user sees about themselves."""

    class Meta(CustomUserBaseSerializer.Meta):
        """Meta class for CustomUserMeSerializer."""

        fields = (
            "id",
            "email",
            "full_name",
            "role",
            "preferred_language",
            "is_email_verified",
            "created_at",
        )


class CustomUserUpdateSerializer(CustomUserBaseSerializer):
    """What can be changed in an account: only the name."""

    class Meta(CustomUserBaseSerializer.Meta):
        """Meta class for CustomUserUpdateSerializer."""

        fields = ("full_name",)


class LanguageSerializer(Serializer):
    """The new language of the user: en, ru or kk."""

    preferred_language = ChoiceField(choices=Language.choices)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """PATCH makes every field optional, but here the field is required."""
        if "preferred_language" not in attrs:
            raise ValidationError(
                {"preferred_language": [_("This field is required.")]}
            )
        return attrs


# ---------- Users ----------


class CustomUserListSerializer(CustomUserBaseSerializer):
    """A user in the list for the admin."""

    class Meta(CustomUserBaseSerializer.Meta):
        """Meta class for CustomUserListSerializer."""

        fields = (
            "id",
            "email",
            "full_name",
            "role",
            "is_active",
        )


class CustomUserDetailSerializer(CustomUserBaseSerializer):
    """One user with all public fields."""

    class Meta(CustomUserBaseSerializer.Meta):
        """Meta class for CustomUserDetailSerializer."""

        fields = (
            "id",
            "email",
            "full_name",
            "role",
            "preferred_language",
            "is_active",
            "is_email_verified",
            "is_staff",
            "created_at",
            "updated_at",
        )


# ---------- Niches ----------


class NicheBaseSerializer(ModelSerializer):
    """Base serializer for Niche."""

    class Meta:
        """Meta class for NicheBaseSerializer."""

        model = Niche
        fields = "__all__"

    def validate_name(self, value: str) -> str:
        """Two not deleted niches can't have one name."""
        niches: QuerySet[Niche] = Niche.objects.alive().filter(name__iexact=value)
        if self.instance is not None:
            niches = niches.exclude(pk=self.instance.pk)
        if niches.exists():
            raise ValidationError(_("A niche with this name already exists."))
        return value

    def validate_slug(self, value: str) -> str:
        """Two not deleted niches can't have one slug."""
        niches: QuerySet[Niche] = Niche.objects.alive().filter(slug=value)
        if self.instance is not None:
            niches = niches.exclude(pk=self.instance.pk)
        if niches.exists():
            raise ValidationError(_("A niche with this slug already exists."))
        return value


class NicheListSerializer(NicheBaseSerializer):
    """A niche in a list. The name comes in the language of the request."""

    name = SerializerMethodField()

    class Meta(NicheBaseSerializer.Meta):
        """Meta class for NicheListSerializer."""

        fields = (
            "id",
            "name",
            "slug",
        )

    def get_name(self, obj: Niche) -> str:
        """The name in en, ru or kk."""
        return obj.get_translated("name")


class NicheDetailSerializer(NicheListSerializer):
    """One niche with the description in the language of the request."""

    description = SerializerMethodField()

    class Meta(NicheListSerializer.Meta):
        """Meta class for NicheDetailSerializer."""

        fields = (
            "id",
            "name",
            "slug",
            "description",
            "created_at",
            "updated_at",
        )

    def get_description(self, obj: Niche) -> str:
        """The description in en, ru or kk."""
        return obj.get_translated("description")


class NicheCreateSerializer(NicheBaseSerializer):
    """Data for a new niche: English fields and their translations."""

    class Meta(NicheBaseSerializer.Meta):
        """Meta class for NicheCreateSerializer."""

        fields = (
            "name",
            "name_ru",
            "name_kk",
            "slug",
            "description",
            "description_ru",
            "description_kk",
        )


class NicheUpdateSerializer(NicheCreateSerializer):
    """Data for changing a niche: the same fields as for a new one."""

    class Meta(NicheCreateSerializer.Meta):
        """Meta class for NicheUpdateSerializer."""


# ---------- Business profiles ----------


class BusinessProfileBaseSerializer(ModelSerializer):
    """Base serializer for BusinessProfile."""

    class Meta:
        """Meta class for BusinessProfileBaseSerializer."""

        model = BusinessProfile
        fields = "__all__"


class BusinessProfileListSerializer(BusinessProfileBaseSerializer):
    """A business profile in a list."""

    class Meta(BusinessProfileBaseSerializer.Meta):
        """Meta class for BusinessProfileListSerializer."""

        fields = (
            "id",
            "user",
            "company_name",
            "city",
        )


class BusinessProfileDetailSerializer(BusinessProfileBaseSerializer):
    """One business profile."""

    user_full_name = CharField(source="user.full_name", read_only=True)

    class Meta(BusinessProfileBaseSerializer.Meta):
        """Meta class for BusinessProfileDetailSerializer."""

        fields = (
            "id",
            "user",
            "user_full_name",
            "company_name",
            "description",
            "website",
            "city",
            "created_at",
            "updated_at",
        )


class BusinessProfileCreateSerializer(BusinessProfileBaseSerializer):
    """Data for a new business profile. The user comes from the token."""

    class Meta(BusinessProfileBaseSerializer.Meta):
        """Meta class for BusinessProfileCreateSerializer."""

        fields = (
            "company_name",
            "description",
            "website",
            "city",
        )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """One user can have only one business profile."""
        user: CustomUser = self.context["request"].user
        if BusinessProfile.objects.filter(user=user).exists():
            raise ValidationError(_("You already have a business profile."))
        return attrs


class BusinessProfileUpdateSerializer(BusinessProfileBaseSerializer):
    """Data for changing a business profile."""

    class Meta(BusinessProfileBaseSerializer.Meta):
        """Meta class for BusinessProfileUpdateSerializer."""

        fields = (
            "company_name",
            "description",
            "website",
            "city",
        )


# ---------- Social accounts ----------


class SocialAccountBaseSerializer(ModelSerializer):
    """Base serializer for SocialAccount."""

    class Meta:
        """Meta class for SocialAccountBaseSerializer."""

        model = SocialAccount
        fields = "__all__"


class SocialAccountListSerializer(SocialAccountBaseSerializer):
    """A social account in a list."""

    class Meta(SocialAccountBaseSerializer.Meta):
        """Meta class for SocialAccountListSerializer."""

        fields = (
            "id",
            "blogger",
            "platform",
            "username",
            "followers_count",
            "is_verified",
        )


class SocialAccountDetailSerializer(SocialAccountBaseSerializer):
    """One social account."""

    class Meta(SocialAccountBaseSerializer.Meta):
        """Meta class for SocialAccountDetailSerializer."""

        fields = (
            "id",
            "blogger",
            "platform",
            "username",
            "profile_url",
            "followers_count",
            "is_verified",
            "created_at",
            "updated_at",
        )


class SocialAccountCreateSerializer(SocialAccountBaseSerializer):
    """Data for a new account. The blogger profile comes from the token."""

    class Meta(SocialAccountBaseSerializer.Meta):
        """Meta class for SocialAccountCreateSerializer."""

        fields = (
            "platform",
            "username",
            "profile_url",
            "followers_count",
        )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """The blogger needs a profile and only one account on each platform."""
        user: CustomUser = self.context["request"].user
        blogger: BloggerProfile | None = (
            BloggerProfile.objects.alive().filter(user=user).first()
        )
        if blogger is None:
            raise ValidationError(_("Create a blogger profile first."))

        platform_is_used: bool = (
            SocialAccount.objects.alive()
            .filter(blogger=blogger, platform=attrs["platform"])
            .exists()
        )
        if platform_is_used:
            raise ValidationError(
                {"platform": [_("You already have an account on this platform.")]}
            )
        attrs["blogger"] = blogger
        return attrs


class SocialAccountUpdateSerializer(SocialAccountBaseSerializer):
    """Data for changing an account. Platform and is_verified don't change."""

    class Meta(SocialAccountBaseSerializer.Meta):
        """Meta class for SocialAccountUpdateSerializer."""

        fields = (
            "username",
            "profile_url",
            "followers_count",
        )


# ---------- Blogger profiles ----------


class BloggerProfileBaseSerializer(ModelSerializer):
    """Base serializer for BloggerProfile."""

    class Meta:
        """Meta class for BloggerProfileBaseSerializer."""

        model = BloggerProfile
        fields = "__all__"
        extra_kwargs = {"price_per_post": {"min_value": 0}}

    def validate_nickname(self, value: str) -> str:
        """Two not deleted bloggers can't have one nickname."""
        bloggers: QuerySet[BloggerProfile] = BloggerProfile.objects.alive().filter(
            nickname__iexact=value
        )
        if self.instance is not None:
            bloggers = bloggers.exclude(pk=self.instance.pk)
        if bloggers.exists():
            raise ValidationError(_("This nickname is already taken."))
        return value


class BloggerProfileListSerializer(BloggerProfileBaseSerializer):
    """A blogger in a list: with niches and the sum of followers."""

    niches = NicheListSerializer(many=True, read_only=True)
    followers_total = IntegerField(read_only=True)

    class Meta(BloggerProfileBaseSerializer.Meta):
        """Meta class for BloggerProfileListSerializer."""

        fields = (
            "id",
            "nickname",
            "city",
            "price_per_post",
            "followers_total",
            "niches",
        )


class BloggerProfileDetailSerializer(BloggerProfileBaseSerializer):
    """One blogger with niches and social accounts."""

    niches = NicheListSerializer(many=True, read_only=True)
    social_accounts = SocialAccountListSerializer(many=True, read_only=True)
    followers_total = IntegerField(read_only=True)

    class Meta(BloggerProfileBaseSerializer.Meta):
        """Meta class for BloggerProfileDetailSerializer."""

        fields = (
            "id",
            "user",
            "nickname",
            "bio",
            "city",
            "price_per_post",
            "followers_total",
            "niches",
            "social_accounts",
            "created_at",
            "updated_at",
        )


class BloggerProfileCreateSerializer(BloggerProfileBaseSerializer):
    """Data for a new blogger profile. The user comes from the token."""

    niches = PrimaryKeyRelatedField(
        many=True,
        required=False,
        queryset=Niche.objects.alive(),
    )

    class Meta(BloggerProfileBaseSerializer.Meta):
        """Meta class for BloggerProfileCreateSerializer."""

        fields = (
            "nickname",
            "bio",
            "city",
            "price_per_post",
            "niches",
        )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """One user can have only one blogger profile."""
        user: CustomUser = self.context["request"].user
        if BloggerProfile.objects.filter(user=user).exists():
            raise ValidationError(_("You already have a blogger profile."))
        return attrs


class BloggerProfileUpdateSerializer(BloggerProfileBaseSerializer):
    """Data for changing a blogger profile. Niches change at <pk>/niches."""

    class Meta(BloggerProfileBaseSerializer.Meta):
        """Meta class for BloggerProfileUpdateSerializer."""

        fields = (
            "nickname",
            "bio",
            "city",
            "price_per_post",
        )


class BloggerNichesSerializer(Serializer):
    """The new list of niches of a blogger: [1, 3, 5]."""

    niches = PrimaryKeyRelatedField(many=True, queryset=Niche.objects.alive())


class BloggerSearchSerializer(Serializer):
    """Filters of the blogger search from the URL: ?niche=1&city=Almaty."""

    niche = IntegerField(required=False, min_value=1)
    city = CharField(required=False, max_length=BloggerProfile.CITY_MAX_LEN)
    price_min = DecimalField(required=False, max_digits=10, decimal_places=2)
    price_max = DecimalField(required=False, max_digits=10, decimal_places=2)
    min_followers = IntegerField(required=False, min_value=0)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """price_min can't be bigger than price_max."""
        price_min: Any = attrs.get("price_min")
        price_max: Any = attrs.get("price_max")
        if price_min is not None and price_max is not None and price_min > price_max:
            raise ValidationError(
                {"price_min": [_("price_min must not be bigger than price_max.")]}
            )
        return attrs


# --------- Filters for GET lists (from URL) --------------


class CustomUserFilterSerializer(Serializer):
    """Filters of the users list: ?role=blogger&is_active=true&search=dana"""

    role = ChoiceField(required=False, choices=UserRole.choices)
    is_active = BooleanField(required=False, allow_null=True, default=None)
    search = CharField(required=False, max_length=100)


class BusinessProfileFilterSerializer(Serializer):
    """Filters of the business profiles list: ?city=Almaty&search=coffee"""

    city = CharField(required=False, max_length=BusinessProfile.CITY_MAX_LEN)
    search = CharField(required=False, max_length=100)


class SocialAccountFilterSerializer(Serializer):
    """Filters of the social account list: ?platform=tiktok&is_verified=true"""

    platform = ChoiceField(required=False, choices=SocialPlatform.choices)
    is_verified = BooleanField(required=False, allow_null=True, default=None)
    blogger = IntegerField(required=False, min_value=1)
