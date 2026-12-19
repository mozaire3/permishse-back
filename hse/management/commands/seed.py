"""python manage.py seed — crée l'entreprise de démonstration (schéma « demo ») et ses comptes."""
from django.core.management.base import BaseCommand
from django_tenants.utils import schema_context

from accounts.models import User
from hse.models import Company, Site, Zone
from hse.reference import load_reference_data
from tenants.models import Organization

DEMO_SCHEMA = "demo"


class Command(BaseCommand):
    help = "Crée l'entreprise de démonstration avec ses données de référence et ses comptes."

    def add_arguments(self, parser):
        parser.add_argument("--no-demo", action="store_true", help="Ne pas créer de comptes de démo")

    def handle(self, *args, **opts):
        org = Organization.objects.filter(schema_name=DEMO_SCHEMA).first()
        if org is None:
            org = Organization(schema_name=DEMO_SCHEMA, name="Entreprise de démonstration")
            org.save()  # crée et migre le schéma
        with schema_context(DEMO_SCHEMA):
            load_reference_data()
            chantiers = {
                ("Port de Cotonou — Quai Sud", "Cotonou"): ["Quai A", "Quai B", "Poste HT n°3"],
                ("Digue Est", "Cotonou"): ["Section nord", "Section sud"],
                ("Station de pompage", "Porto-Novo"): ["Salle des pompes", "Bassin de rétention"],
            }
            for (name, loc), zones in chantiers.items():
                site, _ = Site.objects.get_or_create(name=name, defaults={"location": loc})
                for z in zones:
                    Zone.objects.get_or_create(chantier=site, name=z)
            for name in ["Entreprise générale", "Sous-traitant électricité", "Location de grues"]:
                Company.objects.get_or_create(name=name)

        if not opts["no_demo"]:
            demo = [
                ("responsable", "Awa", "Mensah", User.Role.RESPONSABLE),
                ("superviseur", "Koffi", "Agbo", User.Role.SUPERVISEUR),
                ("superviseur2", "Mariam", "Sossa", User.Role.SUPERVISEUR),
                ("controle", "Rodrigue", "Hounkpatin", User.Role.CONTROLEUR),
            ]
            for username, fn, ln, role in demo:
                u, created = User.objects.get_or_create(
                    username=username,
                    defaults={"first_name": fn, "last_name": ln, "role": role, "organization": org})
                if created:
                    u.set_password("demo12345")
                    u.save()
            self.stdout.write("Comptes de démo : responsable / superviseur / superviseur2 / controle — mot de passe demo12345")
        self.stdout.write(self.style.SUCCESS("Entreprise de démonstration prête."))
