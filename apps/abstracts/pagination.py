from typing import Any

from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response as DRFResponse


class CustomPageNumberPagination(PageNumberPagination):
    """Pages by number. The client may ask for another page size"""

    page_size: int = 10
    page_size_query_param: str = "page_size"
    max_page_size: int = 100

    def get_paginated_response(self, data: list[Any]) -> DRFResponse:
        """Return one page with the count of the pages and the links"""
        return DRFResponse(
            data={
                "count": self.page.paginator.count,
                "total_pages": self.page.paginator.num_pages,
                "current_page": self.page.number,
                "next": self.get_next_link(),
                "previous": self.get_previous_link(),
                "results": data,
            }
        )
