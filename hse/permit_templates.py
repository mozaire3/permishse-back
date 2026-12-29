"""Modèles de permis, repris des formulaires papier (docs/*.pdf).

Chaque activité est rattachée à un type de permis. Le type fixe les listes à cocher
(types de travail, dangers, EPI, EPC, documents), les mesures de prévention
« Requis / Fait / N/A » et les sections propres (données de levage, mesures
d'atmosphère, registre des entrées, surveillance incendie…).
Les numéros des mesures sont ceux des formulaires.
"""

GENERAL, CHAUD, HAUTEUR, CONFINE, LEVAGE = "GENERAL", "CHAUD", "HAUTEUR", "CONFINE", "LEVAGE"
KIND_CHOICES = [
    (GENERAL, "Permis de travail général"),
    (CHAUD, "Permis de travail à chaud"),
    (HAUTEUR, "Permis de travail en hauteur"),
    (CONFINE, "Permis de travail en espace confiné"),
    (LEVAGE, "Permis de levage"),
]

# Permis spécifiques associés (permis général et conclusion de l'analyse de risques)
SPECIFIC_PERMITS = [
    "Permis de feu", "Permis travail en hauteur", "Permis espace confiné", "Consignation (LOTO)",
    "Permis de fouille", "Plan de levage", "Mesure d'atmosphère", "Aucun",
]

# Décision de l'analyse de risques
DECISIONS = [
    ("AUTORISE", "Travaux autorisés"),
    ("SOUS_CONDITIONS", "Autorisés sous conditions"),
    ("REFUSE", "Travaux refusés"),
]

# Libellés des niveaux de l'analyse de risques (codes internes conservés)
RISK_LEVELS = [
    {"value": "FAIBLE", "label": "Faible", "text": "Acceptable. Maintenir les mesures habituelles."},
    {"value": "MOYEN", "label": "Modéré", "text": "Acceptable sous surveillance, avec les mesures prévues."},
    {"value": "ELEVE", "label": "Élevé", "text": "Mesures renforcées et accord du superviseur HSE requis."},
    {"value": "CRITIQUE", "label": "Grave", "text": "Travaux interdits tant que les mesures ne sont pas en place et vérifiées."},
]
MEASURE_CODES = [
    {"value": "S", "label": "Suppression / substitution"},
    {"value": "T", "label": "Technique / collective"},
    {"value": "O", "label": "Organisation"},
    {"value": "E", "label": "Équipement individuel"},
]


def _m(start, *labels):
    return [{"n": start + i, "label": label} for i, label in enumerate(labels)]


TEMPLATES = {
    GENERAL: {
        "title": "Permis de travail général",
        "code": "HSE-PT-01",
        "obligation": "",
        "max_hours": None,
        "validity_label": "Fin prévue",
        "work_types": [],
        "dangers_title": "Risques identifiés",
        "dangers": [
            "Travail en hauteur", "Point chaud (soudure, meulage…)", "Espace confiné", "Risque électrique",
            "Levage / manutention", "Fouille / excavation", "Produits chimiques", "Fluides sous pression",
            "Circulation d'engins", "Bruit / poussières", "Co-activité",
        ],
        "epi": [
            "Casque", "Chaussures de sécurité", "Gilet haute visibilité", "Gants", "Lunettes / écran facial",
            "Harnais antichute", "Protection auditive", "Protection respiratoire",
        ],
        "epc": [],
        "documents": [],
        "conditions": [],
        "specific_permits": True,
        "precautions": True,
        # Mesures : celles de l'activité (contrôles avant travaux)
        "phases": [],
        "sections": [],
        "closure_checks": [
            "Outils et matériel retirés, zone propre", "Personnel sorti de la zone", "Consignations levées",
        ],
    },
    CHAUD: {
        "title": "Permis de travail à chaud",
        "code": "HSE-PT-02",
        "obligation": (
            "Obligatoire pour tous les travaux avec flamme nue ou produisant de la chaleur ou des étincelles "
            "(brasage, coupage, meulage, torche oxyacétylénique). Vérifier et appliquer les mesures de prévention "
            "ci-dessous. Compléter et afficher ce permis sur les lieux de travail."
        ),
        "max_hours": 24,
        "validity_label": "Échéance (max. 24 h)",
        "work_types": ["Brasage", "Coupage", "Meulage", "Chalumeau", "Soudage"],
        "dangers_title": "Dangers / risques",
        "dangers": [
            "Incendie / explosion", "Brûlure", "Projections dans les yeux", "Éclat aveuglant", "Électrisation",
            "Travaux en hauteur", "Chute", "Opération de levage", "Bruit", "Écrasement", "Encombrement", "Ergonomique",
        ],
        "epi": [
            "Cagoule de soudage", "Gants de soudage", "Boléro", "Guêtres", "Visière anti-feu", "Lunettes", "Gants",
            "Veste", "Combinaison", "Casque", "Chaussures de sécurité", "Protections auditives",
        ],
        "epc": [
            "Extincteur portatif", "Bâche ignifugée", "Point d'eau à proximité",
            "Surveillance prolongée après opération", "Clapet anti-retour de flamme (gaz)",
        ],
        "documents": [
            "Analyse de risques", "Mode opératoire", "Certificat de la bâche", "Plans", "Balisage", "Fermeture de route",
        ],
        "conditions": [],
        "specific_permits": False,
        "precautions": False,
        "phases": [
            {"key": "avant", "title": "Mesures de prévention avant le travail", "items": _m(
                1,
                "Quart d'heure de sécurité réalisé",
                "Inspecter le matériel et s'assurer qu'il est en bon état (tuyaux, connecteurs, anti-retour, bouteilles de gaz)",
                "Balayer le plancher (poussières, résidus) et nettoyer tout liquide inflammable ou combustible (graisse, huile)",
                "Enlever les matières combustibles ou inflammables dans un rayon de 15 m",
                "Protéger les matières combustibles ou inflammables non déplaçables par des bâches ignifuges ou des écrans protecteurs",
                "Arroser le plancher combustible, ou le couvrir de sable humide ou de matériaux ignifuges (bâches, panneaux…)",
                "Protéger les travailleurs contre les chocs électriques lorsque le plancher est mouillé",
                "Contrôler les émissions par une ventilation locale ou générale adéquate",
                "Colmater avec un matériau à l'épreuve du feu les ouvertures ou fissures du plancher et des murs",
                "Recouvrir et protéger les conduits de ventilation",
                "S'assurer que l'atmosphère n'est pas explosive",
                "S'assurer que les exécutants et le surveillant sont qualifiés pour les travaux à chaud (certificats disponibles)",
            )},
            {"key": "pendant", "title": "Pendant le travail", "items": _m(
                13,
                "S'assurer que les travailleurs portent les EPI requis, selon l'analyse de risques",
                "S'assurer de la présence d'un surveillant d'incendie durant les travaux, pauses et repas compris",
                "S'assurer que le surveillant dispose du matériel d'extinction (extincteur ABC, boyaux…) à proximité de l'aire de travail",
                "S'assurer d'une surveillance dans les aires voisines",
            )},
            {"key": "apres", "title": "Après le travail", "items": _m(
                17,
                "Inspecter minutieusement les lieux pour vérifier d'éventuelles projections d'étincelles ou un transfert de chaleur",
                "Nettoyer les lieux et ranger le matériel utilisé",
                "Maintenir une surveillance pendant 30 minutes après l'achèvement des travaux",
            )},
        ],
        "sections": ["fire_watch"],
        "closure_checks": [],
    },
    HAUTEUR: {
        "title": "Permis de travail en hauteur",
        "code": "HSE-PT-03",
        "obligation": (
            "Obligatoire pour tout travail effectué au-dessus de 2 mètres. Vérifier et appliquer les mesures de "
            "prévention ci-dessous. Compléter et afficher ce permis sur les lieux de travail."
        ),
        "max_hours": None,
        "validity_label": "Échéance du permis",
        "work_types": [
            "Travail sur poteau", "Travail sur centrale à béton", "Travail sur camion nacelle", "Travail en nacelle",
            "Travail sur échelle", "Travail sur toiture",
        ],
        "dangers_title": "Dangers / risques",
        "dangers": [
            "Chute", "Travaux en hauteur", "Électrisation", "Encombrement", "Excavation / ensevelissement",
            "Opération de levage", "Bruit", "Ergonomique", "Faible concentration en oxygène", "Incendie / explosion",
            "Brûlure", "Écrasement",
        ],
        "epi": [
            "Protections auditives", "Combinaison", "Lunettes", "Gilet fluorescent", "Ceinture porte-outils", "Casque",
            "Chaussures de sécurité", "Gants", "Harnais de sécurité", "Jugulaire", "Ligne de vie", "Absorbeur d'énergie",
            "Ceinture de maintien ventrale", "Longe rétractile à rappel automatique",
        ],
        "epc": [],
        "documents": [
            "Analyse de risques", "Mode opératoire", "Plans", "Habilitation électrique", "Réception d'échafaudage",
        ],
        "conditions": [
            {"key": "meteo", "label": "Conditions météorologiques acceptables ?"},
            {"key": "scaffold", "label": "Présence d'un échafaudage ?", "detail": "N° du permis d'échafaudage"},
        ],
        "specific_permits": False,
        "precautions": False,
        "phases": [
            {"key": "harnais", "title": "Mesures de prévention — harnais", "items": _m(
                1,
                "Quart d'heure sécurité avant démarrage", "EPI adaptés à disposition des opérateurs",
                "Opérateurs formés au risque", "Équipements vérifiés visuellement",
                "Opérateur formé aux systèmes antichute", "Matériel conforme CE",
                "Antichute à rappel auto. en sangle textile", "Points d'ancrage identifiés",
                "Points d'ancrage conformes", "Inspection documentée tous les 6 mois",
                "Matériel inspecté visuellement avant les opérations", "Ceintures de positionnement disponibles",
                "Ceintures de positionnement inspectées", "Harnais muni d'un absorbeur d'énergie",
                "Indicateur de chute de l'absorbeur « valide »",
                "Distance sous l'opérateur supérieure à la longueur de l'absorbeur d'énergie",
                "Mousquetons d'échafaudage sur longes", "Mousquetons à fermeture automatique",
                "Zone de travail dégagée et balisée", "Sac ou seau pour hisser les outils",
                "Casque de l'utilisateur avec jugulaire", "Personne surveillée par du personnel au sol",
                "Grimpettes à disposition", "Ceintures porte-outils disponibles",
            )},
            {"key": "nacelle", "title": "Nacelle", "items": _m(
                25,
                "Nacelle testée à vide, sans opérateur", "Arrêt d'urgence présent et fonctionnel",
                "Garde-corps du panier fermant correctement", "Zone de travail balisée",
                "Vérification périodique dans les délais", "Panier muni de plinthes",
                "Surveillance visuelle et auditive au sol", "Ceintures porte-outils disponibles",
            )},
            {"key": "echelle", "title": "Échelle", "items": _m(
                33,
                "Échelle en bon état", "Positionnement au ratio 4 pour 1", "Échelle maintenue au sol par un opérateur",
            )},
            {"key": "urgence", "title": "Urgence", "items": _m(
                36,
                "Matériel de sauvetage disponible à proximité", "Personnes formées à son utilisation",
            )},
        ],
        "sections": [],
        "closure_checks": [],
    },
    CONFINE: {
        "title": "Permis de travail en espace confiné",
        "code": "HSE-PT-04",
        "obligation": (
            "Obligatoire pour toute intervention dans un volume creux, totalement ou partiellement fermé (cuve, regard, "
            "fosse, galerie…), à l'atmosphère potentiellement dangereuse. Vérifier et appliquer les mesures de "
            "prévention ci-dessous. Compléter et afficher ce permis sur les lieux de travail."
        ),
        "max_hours": 24,
        "validity_label": "Échéance (24 h max.)",
        "work_types": [],
        "dangers_title": "Dangers / risques",
        "dangers": [
            "Chute", "Travaux en hauteur", "Étouffement", "Encombrement", "Excavation / ensevelissement",
            "Opération de levage", "Bruit", "Ergonomique", "Faible concentration en oxygène", "Gaz toxiques (H₂S, CO…)",
            "Incendie / explosion", "Brûlure", "Écrasement",
        ],
        "epi": [
            "Protections auditives", "Combinaison", "Lunettes", "Gilet fluorescent", "Lampe torche",
            "Harnais de sécurité", "Casque", "Chaussures de sécurité", "Gants",
        ],
        "epc": ["Surveillance permanente", "Éclairage", "Balisage", "Étayage", "Blindage"],
        "documents": [
            "Autorisations", "Analyse de risques", "Mode opératoire", "Plans", "Permis municipaux",
            "Certificat d'étalonnage du détecteur",
        ],
        "conditions": [],
        "specific_permits": False,
        "precautions": False,
        "phases": [
            {"key": "mesures", "title": "Mesures de prévention", "items": _m(
                1,
                "Visite médicale valide (opérateur entrant dans l'espace)", "Intervenants et surveillants formés",
                "Espace confiné identifié", "Quart d'heure sécurité réalisé",
                "Certificat d'étalonnage du détecteur de gaz valide", "Éclairage d'appoint antidéflagrant",
                "Corde de guidage", "Travail seul interdit",
                "Temps de travail limité à 30 minutes maximum (registre des entrées)",
                "Ventilation mécanisée de l'espace confiné",
                "Équipements de protection individuelle et collective disponibles",
                "Mesures d'atmosphère documentées", "Nombre d'intervenants limité",
                "Ligne de vie et harnais de sécurité", "Trépied ou potence de sécurité pour extraire une personne",
                "Surveillance à l'entrée de la zone confinée", "Moyen de communication disponible (radio, corde)",
                "Appareil respiratoire isolant (ARI) disponible", "Inertage de la zone avant d'entrer",
                "Détecteur de gaz portable individuel",
                "Prise d'atmosphère effectuée et enregistrée avant l'opération",
            )},
        ],
        "sections": ["detector", "atmosphere", "register"],
        "closure_checks": [],
    },
    LEVAGE: {
        "title": "Permis de levage",
        "code": "HSE-PT-05",
        "obligation": (
            "Obligatoire pour toute opération de levage à l'aide d'un appareil (grue, chariot, palan, treuil…). "
            "Vérifier et appliquer les mesures de prévention ci-dessous. Compléter et afficher ce permis sur les lieux "
            "de travail."
        ),
        "max_hours": 24 * 7,
        "validity_label": "Échéance (max. 7 jours)",
        "work_types": [
            "Grue sur chenilles", "Chariot élévateur", "Palan / tire-fort", "Treuil", "Grue mobile",
            "Grue auxiliaire", "Excavatrice",
        ],
        "work_types_title": "Type d'appareil",
        "dangers_title": "Dangers / risques",
        "dangers": [
            "Décrochage de charge", "Rupture de câble", "Électrisation", "Encombrement", "Affaissement / sol instable",
            "Chute de personnes", "Bruit", "Mauvaise visibilité", "Pente du terrain", "Incendie / explosion",
            "Accident de circulation", "Écrasement",
        ],
        "epi": [
            "Protections auditives", "Combinaison", "Lunettes", "Gilet fluorescent", "Longe", "Casque", "Jugulaire",
            "Chaussures de sécurité", "Gants", "Harnais de sécurité", "Absorbeur d'énergie", "Ligne de vie",
            "Ceinture de maintien ventrale", "Antichute à rappel automatique",
        ],
        "epc": ["2 cordes de guidage", "Linguet de sécurité", "Radio fonctionnelle"],
        "documents": [
            "Analyse de risques", "Mode opératoire", "Plan de levage", "Diagramme de charges de la grue", "Habilitation",
            "Permis de conduire", "Certificat de conformité des apparaux", "Carnet de maintenance de l'engin",
        ],
        "conditions": [],
        "specific_permits": False,
        "precautions": False,
        "phases": [
            {"key": "avant", "title": "Mesures de prévention avant le travail", "items": _m(
                1,
                "Quart d'heure de sécurité réalisé", "Communications disponibles et fonctionnelles",
                "Certificat de conformité de l'engin disponible", "Carnet de maintenance de l'engin disponible",
                "Rapport de vérification périodique disponible", "EPI adaptés (casque, gants, gilet, lunettes)",
                "Conducteur de l'engin habilité", "Habilitation sur site et dans l'engin",
                "Superviseur ou chef de manœuvre identifié", "Signes connus du conducteur et du chef de manœuvre",
                "Accessoires contrôlés visuellement", "Accessoires de levage en bon état",
                "Abaques disponibles dans la grue", "Tonnage de la charge à lever connu",
                "Cordes de guidage disponibles", "Absence de nœud sur les cordes de guidage",
                "Balisage de la zone effectué", "Stabilisateurs de l'engin fonctionnels",
                "Contrôleur de charge (CEC) fonctionnel", "Conditions météorologiques favorables",
                "Moyen de levage adapté à la charge", "Tonnage du moyen de levage respecté",
                "Plan de levage disponible", "Terrain / sol stable",
            )},
            {"key": "pendant", "title": "Pendant le travail", "items": _m(
                25, "Absence de personnes sous la charge", "Visibilité suffisante",
            )},
            {"key": "apres", "title": "Après le travail", "items": _m(
                27, "Flèche de l'engin rentrée en fin de journée", "Absence de charge suspendue",
            )},
        ],
        "sections": ["lifting"],
        "closure_checks": [],
    },
}

# Rattachement des activités de référence à leur type de permis
ACTIVITY_KINDS = {
    "Travaux de soudage (point chaud)": CHAUD,
    "Travail en hauteur": HAUTEUR,
    "Espace confiné": CONFINE,
    "Levage et manutention": LEVAGE,
}


def template_for(kind):
    return TEMPLATES.get(kind) or TEMPLATES[GENERAL]


def measures_for(kind, activity_checks=()):
    """Liste à plat des mesures « Requis / Fait / N/A » d'un permis."""
    tpl = template_for(kind)
    if tpl["phases"]:
        return [{"n": it["n"], "phase": ph["key"], "label": it["label"]} for ph in tpl["phases"] for it in ph["items"]]
    return [{"n": i + 1, "phase": "avant", "label": label} for i, label in enumerate(activity_checks)]


def lifting_ratio(data):
    """Taux d'utilisation = (charge + accessoires) / capacité à la portée, en %."""
    try:
        load = float(data.get("load") or 0) + float(data.get("accessories") or 0)
        cap = float(data.get("capacity") or 0)
    except (TypeError, ValueError):
        return None
    return round(load / cap * 100, 1) if cap > 0 and load > 0 else None


def public_templates():
    return {k: {**v, "kind": k} for k, v in TEMPLATES.items()}
