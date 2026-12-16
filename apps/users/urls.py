"""URLs for users app: /api/users/v1/..."""

from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import DefaultRouter

from apps.users.views import (
    AuthViewSet,
    BloggerProfileViewSet,
    BusinessProfileViewSet,
    NicheViewSet,
    SocialAccountViewSet,
    UserViewSet,
)

router: DefaultRouter = DefaultRouter(trailing_slash=False)
router.register(prefix="auth", viewset=AuthViewSet, basename="auth")
router.register(prefix="users", viewset=UserViewSet, basename="user")
router.register(prefix="niches", viewset=NicheViewSet, basename="niche")
router.register(
    prefix="business-profiles",
    viewset=BusinessProfileViewSet,
    basename="business-profile",
)
router.register(
    prefix="blogger-profiles", viewset=BloggerProfileViewSet, basename="blogger-profile"
)
router.register(
    prefix="social-accounts", viewset=SocialAccountViewSet, basename="social-account"
)

urlpatterns: list[URLPattern | URLResolver] = [
    path("v1/", include(router.urls)),
]
