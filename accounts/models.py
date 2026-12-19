from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Role(models.TextChoices):
        SUPERVISEUR = "SUPERVISEUR", "Superviseur HSE"
        RESPONSABLE = "RESPONSABLE", "Responsable HSE"
        CONTROLEUR = "CONTROLEUR", "Mission de contrôle"
        LECTEUR = "LECTEUR", "Lecteur"

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.SUPERVISEUR)
    phone = models.CharField("Téléphone", max_length=30, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True)
    # Entreprise cliente (schéma PostgreSQL). Vide pour les administrateurs de la plateforme.
    organization = models.ForeignKey(
        "tenants.Organization", null=True, blank=True, on_delete=models.CASCADE, related_name="users"
    )

    @property
    def is_responsable(self):
        return self.role == self.Role.RESPONSABLE or self.is_superuser

    @property
    def is_controleur(self):
        """Mission de contrôle : visa final des permis validés par le responsable."""
        return self.role == self.Role.CONTROLEUR

    @property
    def can_oversee(self):
        """Voit tous les permis et le tableau de bord (responsable ou mission de contrôle)."""
        return self.is_responsable or self.is_controleur

    @property
    def display_name(self):
        return self.get_full_name() or self.username

    def __str__(self):
        return self.display_name
