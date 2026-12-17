"""python manage.py seed — activités types, chantiers, entreprises, comptes de démo."""
from django.core.management.base import BaseCommand

from accounts.models import User
from hse.models import Activity, Company, Site


def R(danger, risque, g, p, mesures):
    return {"danger": danger, "risque": risque, "g": g, "p": p, "mesures": mesures}


ACTIVITIES = [
    {
        "name": "Curage des sédiments", "icon": "shovel", "circuit": "PREALABLE",
        "materials": ["Pelle hydraulique", "Camion benne", "Pompe de relevage"],
        "ppe": ["Bottes étanches", "Gilet de sauvetage"],
        "checks": ["Zone balisée", "Gilets de sauvetage disponibles", "Engins vérifiés (VGP à jour)",
                   "Guide/signaleur désigné"],
        "risk_template": [
            R("Eau / berge instable", "Chute, noyade", 4, 2, "Gilet de sauvetage, balisage des berges, travail à deux"),
            R("Engins en mouvement", "Écrasement, heurt", 4, 2, "Signaleur, zone d'évolution balisée, avertisseur de recul"),
            R("Boues contaminées", "Contact cutané, infection", 2, 3, "Gants, bottes, lavage des mains"),
        ],
        "extra_fields": [{"key": "volume", "label": "Volume estimé (m³)", "type": "number"}],
    },
    {
        "name": "Coulage des accropodes", "icon": "boxes", "circuit": "PREALABLE",
        "materials": ["Grue", "Coffrages", "Toupie béton", "Vibreur"],
        "ppe": ["Bottes caoutchouc", "Gants anti-ciment"],
        "checks": ["Coffrages contrôlés", "Accès sécurisé au poste de travail", "Grue vérifiée", "Zone de levage balisée"],
        "risk_template": [
            R("Charge suspendue", "Écrasement", 4, 2, "Balisage, chef de manœuvre, pas de personnel sous la charge"),
            R("Béton frais", "Brûlure chimique", 2, 3, "Gants, bottes, lunettes, lavage à l'eau"),
            R("Bruit du vibreur", "Atteinte auditive", 2, 3, "Bouchons d'oreilles"),
        ],
        "extra_fields": [{"key": "quantity", "label": "Nombre d'accropodes", "type": "number"}],
    },
    {
        "name": "Travaux de soudage (point chaud)", "icon": "flame", "circuit": "PREALABLE", "requires_gas": True,
        "materials": ["Poste à souder", "Chalumeau", "Meuleuse", "Extincteur"],
        "ppe": ["Masque de soudeur", "Tablier cuir", "Gants de soudeur", "Manchettes"],
        "checks": ["Matières combustibles éloignées (10 m)", "Extincteur à proximité", "Permis feu affiché",
                   "Surveillant incendie désigné", "Bouteilles arrimées et clapets anti-retour"],
        "risk_template": [
            R("Étincelles / projections", "Incendie, brûlures", 4, 3, "Écrans, éloignement des combustibles, extincteur"),
            R("Fumées de soudage", "Intoxication", 3, 3, "Ventilation, aspiration à la source"),
            R("Rayonnement UV", "Lésion oculaire", 3, 3, "Masque adapté, écrans"),
        ],
        "extra_fields": [{"key": "fire_watch", "label": "Surveillance après travaux (min)", "type": "number"}],
    },
    {
        "name": "Consignation électrique", "icon": "zap", "circuit": "PREALABLE",
        "materials": ["VAT", "Cadenas de consignation", "Tapis isolant", "Perche"],
        "ppe": ["Gants isolants", "Écran facial arc électrique", "Vêtements ignifugés"],
        "checks": ["Séparation effectuée", "Condamnation (cadenas + pancarte)", "Vérification d'absence de tension (VAT)",
                   "Mise à la terre et en court-circuit", "Habilitation électrique vérifiée"],
        "risk_template": [
            R("Pièces nues sous tension", "Électrisation, électrocution", 4, 3, "Consignation en 5 étapes, VAT, habilitation"),
            R("Arc électrique", "Brûlures", 4, 2, "Écran facial, vêtements ignifugés"),
            R("Réalimentation intempestive", "Électrocution", 4, 2, "Cadenas personnels, pancartes"),
        ],
        "extra_fields": [
            {"key": "equipment", "label": "Ouvrage / équipement consigné", "type": "text"},
            {"key": "voltage", "label": "Tension (V)", "type": "number"},
            {"key": "lock_number", "label": "N° de cadenas", "type": "text"},
        ],
    },
    {
        "name": "Travail en hauteur", "icon": "ladder", "circuit": "PREALABLE",
        "materials": ["Échafaudage", "Nacelle", "Harnais", "Ligne de vie"],
        "ppe": ["Harnais antichute", "Longe double avec absorbeur", "Casque avec jugulaire"],
        "checks": ["Échafaudage réceptionné", "Points d'ancrage vérifiés", "Garde-corps en place",
                   "Plan de sauvetage défini", "Zone au sol balisée"],
        "risk_template": [
            R("Travail > 2 m", "Chute de hauteur", 4, 3, "Protection collective, harnais, ligne de vie"),
            R("Chute d'objets", "Blessure de tiers", 3, 3, "Balisage au sol, porte-outils, plinthes"),
            R("Vent fort", "Déséquilibre", 3, 2, "Arrêt si vent > 50 km/h"),
        ],
        "extra_fields": [{"key": "height", "label": "Hauteur de travail (m)", "type": "number"}],
    },
    {
        "name": "Espace confiné", "icon": "cylinder", "circuit": "PREALABLE", "requires_gas": True,
        "materials": ["Détecteur 4 gaz", "Ventilateur", "Trépied de sauvetage", "Radio"],
        "ppe": ["Harnais avec anneau dorsal", "ARI à proximité", "Lampe ATEX"],
        "checks": ["Atmosphère mesurée avant entrée", "Ventilation en place", "Surveillant extérieur désigné",
                   "Moyen de sauvetage en place", "Isolement des fluides et énergies", "Moyen de communication testé"],
        "risk_template": [
            R("Atmosphère appauvrie / toxique", "Asphyxie, intoxication", 4, 3, "Mesure continue, ventilation, surveillant"),
            R("Atmosphère explosive", "Explosion", 4, 2, "Mesure LIE, matériel ATEX"),
            R("Accès difficile", "Chute, blessure", 3, 3, "Trépied, harnais, éclairage"),
        ],
        "extra_fields": [{"key": "space", "label": "Espace concerné (cuve, regard…)", "type": "text"}],
    },
    {
        "name": "Levage et manutention", "icon": "anchor", "circuit": "PREALABLE",
        "materials": ["Grue mobile", "Élingues", "Manilles", "Palonnier"],
        "ppe": ["Gants de manutention"],
        "checks": ["Plan de levage établi", "Accessoires vérifiés", "Calage / stabilisateurs déployés",
                   "Vent compatible", "Chef de manœuvre désigné", "Zone balisée"],
        "risk_template": [
            R("Charge suspendue", "Écrasement", 4, 3, "Plan de levage, balisage, chef de manœuvre"),
            R("Rupture d'élingue", "Chute de charge", 4, 2, "Accessoires vérifiés, CMU respectée"),
            R("Renversement de la grue", "Écrasement", 4, 1, "Calage, sol portant, anémomètre"),
        ],
        "extra_fields": [
            {"key": "load", "label": "Masse de la charge (t)", "type": "number"},
            {"key": "crane", "label": "Engin de levage", "type": "text"},
        ],
    },
    {
        "name": "Fouille / excavation", "icon": "construction", "circuit": "PREALABLE",
        "materials": ["Pelle hydraulique", "Blindage", "Détecteur de réseaux"],
        "ppe": ["Bottes de sécurité"],
        "checks": ["DICT / réseaux repérés", "Blindage si profondeur > 1,30 m", "Accès par échelle",
                   "Déblais à 40 cm du bord", "Balisage de la fouille"],
        "risk_template": [
            R("Parois instables", "Ensevelissement", 4, 2, "Talutage ou blindage"),
            R("Réseaux enterrés", "Électrocution, explosion", 4, 2, "Détection, terrassement manuel à proximité"),
            R("Chute dans la fouille", "Blessure", 3, 2, "Garde-corps, balisage"),
        ],
        "extra_fields": [{"key": "depth", "label": "Profondeur (m)", "type": "number"}],
    },
    {
        "name": "Travail à froid", "icon": "wrench", "circuit": "INFORMATION",
        "materials": ["Outillage manuel", "Clés", "Échelle"],
        "ppe": [],
        "checks": [],
        "risk_template": [
            R("Outillage manuel", "Coupure, écrasement", 2, 2, "Gants, outils en bon état"),
            R("Sol glissant / encombré", "Chute de plain-pied", 2, 2, "Rangement, balisage"),
        ],
        "extra_fields": [],
    },
]


class Command(BaseCommand):
    help = "Charge les données de référence et des comptes de démonstration."

    def add_arguments(self, parser):
        parser.add_argument("--no-demo", action="store_true", help="Ne pas créer de comptes de démo")

    def handle(self, *args, **opts):
        for i, a in enumerate(ACTIVITIES):
            Activity.objects.update_or_create(name=a["name"], defaults={**a, "order": i})
        for name, loc in [("Port de Cotonou — Quai Sud", "Cotonou"), ("Digue Est", "Cotonou"),
                          ("Station de pompage", "Porto-Novo")]:
            Site.objects.get_or_create(name=name, defaults={"location": loc})
        for name in ["Entreprise générale", "Sous-traitant électricité", "Location de grues"]:
            Company.objects.get_or_create(name=name)

        if not opts["no_demo"]:
            demo = [
                ("responsable", "Awa", "Mensah", User.Role.RESPONSABLE),
                ("superviseur", "Koffi", "Agbo", User.Role.SUPERVISEUR),
                ("superviseur2", "Mariam", "Sossa", User.Role.SUPERVISEUR),
            ]
            for username, fn, ln, role in demo:
                u, created = User.objects.get_or_create(
                    username=username, defaults={"first_name": fn, "last_name": ln, "role": role})
                if created:
                    u.set_password("demo12345")
                    u.is_staff = role == User.Role.RESPONSABLE
                    u.save()
            self.stdout.write("Comptes de démo : responsable / superviseur / superviseur2 — mot de passe demo12345")
        self.stdout.write(self.style.SUCCESS("Données chargées."))
