"""URLs of the campaigns app"""

from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import SimpleRouter

from apps.campaigns.views import CampaignViewSet

router: SimpleRouter = SimpleRouter(trailing_slash=False)
router.register(
    prefix="campaigns",
    viewset=CampaignViewSet,
    basename="campaign",
)

urlpatterns: list[URLPattern | URLResolver] = [
    path("v1/", include(router.urls)),
]
