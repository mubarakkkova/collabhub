"""Admin panel configuration for the deliverables app."""

from django.contrib.admin import ModelAdmin, action, display, register
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from apps.deliverables.cache import clear_post_analytics
from apps.deliverables.models import Deliverable, DeliverableStatsSnapshot, Review


class SoftDeleteAdmin(ModelAdmin):
    """Keeps soft delete safe in the admin (Lecture 5, section 9)."""

    def has_delete_permission(
        self,
        request: HttpRequest,
        obj: Deliverable | Review | DeliverableStatsSnapshot | None = None,
    ) -> bool:
        # obj is None on the list page -> hides "Delete selected",
        # which would call queryset.delete() and remove rows for real
        if obj is None or obj.deleted_at is not None:
            return False
        return super().has_delete_permission(request, obj)


@register(Deliverable)
class DeliverableAdmin(SoftDeleteAdmin):
    """Deliverables list: status, statistics and quick approve / reject."""

    list_display = (
        "id",
        "contract",
        "post_link",
        "status",
        "views",
        "likes",
        "comments",
        "engagement",
        "published_at",
        "is_deleted",
    )
    list_display_links = ("id", "contract")
    list_filter = ("status", "published_at")
    search_fields = ("post_url", "business_comment")
    list_select_related = ("contract",)  # one JOIN instead of a query per row
    raw_id_fields = ("contract",)
    date_hierarchy = "published_at"
    readonly_fields = ("created_at", "updated_at", "deleted_at")
    list_per_page = 50
    save_on_top = True
    actions = ("mark_approved", "mark_needs_changes")
    fieldsets = (
        (_("Publication"), {"fields": ("contract", "post_url", "published_at")}),
        (_("Statistics"), {"fields": (("views", "likes", "comments"),)}),
        (_("Review by business"), {"fields": ("status", "business_comment")}),
        (
            _("Date and time information"),
            {"fields": ("created_at", "updated_at", "deleted_at")},
        ),
    )

    @display(description=_("Post"))
    def post_link(self, obj: Deliverable) -> str:
        return format_html('<a href="{}" target="_blank">open</a>', obj.post_url)

    @display(description=_("Engagement"))
    def engagement(self, obj: Deliverable) -> int:
        return obj.engagement

    @display(description=_("Deleted"), boolean=True)
    def is_deleted(self, obj: Deliverable) -> bool:
        return obj.deleted_at is not None

    @action(description=_("Approve selected deliverables"))
    def mark_approved(
        self, request: HttpRequest, queryset: QuerySet[Deliverable]
    ) -> None:
        updated: int = queryset.update(status=Deliverable.Status.APPROVED)
        for deliverable in queryset.select_related("contract__collaboration"):
            clear_post_analytics(deliverable)
        self.message_user(
            request, _("%(count)s deliverable(s) approved.") % {"count": updated}
        )

    @action(description=_("Send selected back for changes"))
    def mark_needs_changes(
        self, request: HttpRequest, queryset: QuerySet[Deliverable]
    ) -> None:
        updated: int = queryset.update(status=Deliverable.Status.NEEDS_CHANGES)
        for deliverable in queryset.select_related("contract__collaboration"):
            clear_post_analytics(deliverable)
        self.message_user(
            request, _("%(count)s deliverable(s) sent back.") % {"count": updated}
        )


@register(Review)
class ReviewAdmin(SoftDeleteAdmin):
    """Reviews list with filters by rating."""

    list_display = (
        "id",
        "contract",
        "author",
        "target",
        "stars",
        "created_at",
        "is_deleted",
    )
    list_display_links = ("id", "contract")
    list_filter = ("rating", "created_at")
    search_fields = ("author__email", "target__email", "comment")
    list_select_related = ("contract", "author", "target")
    raw_id_fields = ("contract", "author", "target")
    readonly_fields = ("created_at", "updated_at", "deleted_at")
    list_per_page = 50

    @display(description=_("Rating"), ordering="rating")
    def stars(self, obj: Review) -> str:
        return "★" * obj.rating + "☆" * (Review.RATING_MAX - obj.rating)

    @display(description=_("Deleted"), boolean=True)
    def is_deleted(self, obj: Review) -> bool:
        return obj.deleted_at is not None


@register(DeliverableStatsSnapshot)
class DeliverableStatsSnapshotAdmin(SoftDeleteAdmin):
    """Daily statistics of posts, filled in by the nightly task."""

    list_display = ("id", "deliverable", "date", "views", "likes", "comments")
    list_display_links = ("id", "deliverable")
    list_filter = ("date",)
    list_select_related = ("deliverable",)
    raw_id_fields = ("deliverable",)
    date_hierarchy = "date"
    readonly_fields = ("created_at", "updated_at", "deleted_at")
    list_per_page = 50
