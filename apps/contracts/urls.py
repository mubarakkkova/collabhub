"""URLs of the contracts app: /api/contracts/v1/..."""

from django.urls import URLPattern, URLResolver, include, path
from rest_framework.routers import DefaultRouter

from apps.contracts.views import ContractItemViewSet, ContractViewSet

router: DefaultRouter = DefaultRouter(trailing_slash=False)
router.register("contracts", ContractViewSet, basename="contract")



urlpatterns: list[URLPattern | URLResolver] = [
    path(
        "v1/contracts/<int:contract_pk>/items",
        contract_items,
        name="contract-items",
    ),
    path(
        "v1/contracts/<int:contract_pk>/items/<int:pk>",
        contract_item,
        name="contract-item",
    ),
    path("v1/", include(router.urls)),
]
