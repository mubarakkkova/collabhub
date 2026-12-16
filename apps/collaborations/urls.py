"""URLs of the collaborations app: /api/collaborations/v1/..."""

from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import DefaultRouter

from apps.collaborations.views import CollaborationViewSet, StatusHistorViewSet

router: DefaultRouter = DefaultRouter(trailing_slash=False)
router.register("collaborations", CollaborationViewSet, basename="collaboration")
router.register("status-history", StatusHistorViewSet, basename="status-history")

urlpatterns: list[URLPattern | URLResolver] = [
    path("v1/", include(router.urls)),
]
