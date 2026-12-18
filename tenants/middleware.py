"""Sélectionne le schéma PostgreSQL de l'entreprise de l'utilisateur, d'après son jeton JWT."""
from django.db import connection
from django.http import JsonResponse
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import AccessToken

from .models import Organization

PUBLIC_PREFIXES = ("/api/auth/", "/admin/", "/static/")


class TenantFromTokenMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        connection.set_schema_to_public()
        request.tenant = self.resolve(request)
        if request.tenant:
            connection.set_tenant(request.tenant)
        elif request.path.startswith(("/api/", "/media/")) and not request.path.startswith(PUBLIC_PREFIXES) \
                and getattr(request, "_tenant_denied", False):
            return JsonResponse({"detail": "Aucune entreprise active n'est associée à ce compte."}, status=403)
        try:
            return self.get_response(request)
        finally:
            connection.set_schema_to_public()

    @staticmethod
    def resolve(request):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return None
        try:
            user_id = AccessToken(header[7:]).get("user_id")
        except TokenError:
            return None  # DRF renverra 401
        org = Organization.objects.filter(users__id=user_id, users__is_active=True, is_active=True).first()
        if org is None:
            request._tenant_denied = True
        return org
