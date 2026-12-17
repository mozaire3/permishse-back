from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    fieldsets = BaseUserAdmin.fieldsets + (("HSE", {"fields": ("role", "phone", "sites", "last_seen")}),)
    list_display = ("username", "first_name", "last_name", "role", "is_active", "last_seen")
    list_filter = ("role", "is_active")
