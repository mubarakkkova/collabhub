"""URLs for deliverables app"""

from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import DefaultRouter

from apps.deliverables.views import (
    BloggerAnalyticsViewSet,
    ContractAnalyticsViewSet,
    DeliverableViewSet,
    ReviewViewSet,
    SnapshotViewSet,
)

router = DefaultRouter(trailing_slash=False)
router.register(
    prefix="deliverables", viewset=DeliverableViewSet, basename="deliverable"
)
router.register(prefix="reviews", viewset=ReviewViewSet, basename="review")
router.register(prefix="snapshots", viewset=SnapshotViewSet, basename="snapshot")

router.register(
    prefix="analytics/contracts",
    viewset=ContractAnalyticsViewSet,
    basename="analytics-contract",
)
router.register(
    prefix="analytics/bloggers",
    viewset=BloggerAnalyticsViewSet,
    basename="analytics-blogger",
)

urlpatterns: list[URLPattern | URLResolver] = [path("v1/", include(router.urls))]
