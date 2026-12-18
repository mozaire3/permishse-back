"""Entreprises clientes : chacune a son propre schéma PostgreSQL (django-tenants)."""
import re
import secrets

from django.db import models
from django.utils.text import slugify
from django_tenants.models import DomainMixin, TenantMixin


class Organization(TenantMixin):
    name = models.CharField("Entreprise", max_length=150)
    is_active = models.BooleanField("Active", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # Le schéma est créé et migré automatiquement à l'enregistrement.
    auto_create_schema = True
    auto_drop_schema = False

    class Meta:
        ordering = ["name"]
        verbose_name = "entreprise"

    def __str__(self):
        return self.name

    @staticmethod
    def make_schema_name(name):
        base = re.sub(r"[^a-z0-9]+", "_", slugify(name)).strip("_")[:40] or "org"
        return f"t_{base}_{secrets.token_hex(3)}"


class Domain(DomainMixin):
    """Requis par django-tenants ; l'entreprise est déduite du compte, pas du domaine."""
