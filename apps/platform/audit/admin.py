"""The audit log screen: read only, for everyone, superusers included."""

import json
from typing import Any

from django.contrib import admin
from django.contrib.admin import ActionLocation
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.platform.audit.models import AuditEvent
from apps.platform.audit.words import change_page, describe
from apps.platform.core.admin_look import ModelAdmin


@admin.register(AuditEvent)
class AuditEventAdmin(ModelAdmin):  # type: ignore[type-arg]
    list_display = ("occurred_at", "actor", "what_happened", "item", "what_changed")
    list_filter = ("object_type",)
    list_select_related = ("actor",)
    search_fields = ("=object_id", "=request_id", "actor__email", "action")
    date_hierarchy = "occurred_at"
    fields = (
        "occurred_at",
        "actor",
        "what_happened",
        "item",
        "action",
        "object_type",
        "object_id",
        "changes_shown",
        "ip_address",
        "request_id",
    )
    readonly_fields = fields

    @admin.display(description="What happened", ordering="action")
    def what_happened(self, event: AuditEvent) -> str:
        return describe(event.action)

    @admin.display(description="Item")
    def item(self, event: AuditEvent) -> SafeString | str:
        page = (
            None
            if event.action.endswith(".deleted")
            else change_page(event.object_type, event.object_id)
        )
        if page is None:
            return "-"
        return format_html('<a class="text-link" href="{}">Open</a>', page)

    @admin.display(description="What changed")
    def what_changed(self, event: AuditEvent) -> str:
        names = [name.removesuffix("_id").replace("_", " ") for name in event.changes]
        shown = ", ".join(names[:4])
        return f"{shown} and {len(names) - 4} more" if len(names) > 4 else shown or "-"

    @admin.display(description="changes")
    def changes_shown(self, event: AuditEvent) -> str:
        return format_html("<pre>{}</pre>", json.dumps(event.changes, indent=2, ensure_ascii=False))

    def get_actions(
        self, request: HttpRequest, action_location: Any = ActionLocation.CHANGE_LIST
    ) -> Any:
        actions = super().get_actions(request, action_location=action_location)
        actions.pop("delete_selected", None)
        return actions

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False
