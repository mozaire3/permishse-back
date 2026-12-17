from django.contrib import admin

from .models import Activity, Company, JournalEntry, Notification, Permit, PermitEvent, RiskRow, Site

admin.site.register([Site, Company, Notification])


@admin.register(Activity)
class ActivityAdmin(admin.ModelAdmin):
    list_display = ("name", "circuit", "requires_gas", "active", "order")
    list_editable = ("order", "active")


class RiskInline(admin.TabularInline):
    model = RiskRow
    extra = 0


class EventInline(admin.TabularInline):
    model = PermitEvent
    extra = 0
    readonly_fields = ("actor", "action", "comment", "created_at")


@admin.register(Permit)
class PermitAdmin(admin.ModelAdmin):
    list_display = ("number", "activity", "site", "supervisor", "status", "risk_level", "created_at")
    list_filter = ("status", "risk_level", "activity", "site")
    search_fields = ("number", "location", "description")
    inlines = [RiskInline, EventInline]


@admin.register(JournalEntry)
class JournalAdmin(admin.ModelAdmin):
    list_display = ("kind", "title", "site", "author", "occurred_at", "treated")
    list_filter = ("kind", "treated", "site")
