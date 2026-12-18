from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    fieldsets = BaseUserAdmin.fieldsets + (("HSE", {"fields": ("organization", "role", "phone", "last_seen")}),)
    list_display = ("username", "first_name", "last_name", "organization", "role", "is_active", "last_seen")
    list_filter = ("organization", "role", "is_active")
