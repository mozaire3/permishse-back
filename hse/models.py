from django.conf import settings
from django.db import connection, models
from django.utils import timezone

from .permit_templates import KIND_CHOICES


def risk_level(g, p):
    """Niveau = G × P : faible ≤3, moyen 4–6, élevé 8–9, critique ≥12."""
    score = (g or 0) * (p or 0)
    if score >= 12:
        return "CRITIQUE"
    if score >= 8:
        return "ELEVE"
    if score >= 4:
        return "MOYEN"
    return "FAIBLE"


RISK_ORDER = ["FAIBLE", "MOYEN", "ELEVE", "CRITIQUE"]

# Seuils d'atmosphère : (min, max) — None = pas de borne
GAS_LIMITS = {
    "o2": (19.5, 23.5),
    "lie": (None, 10),
    "h2s": (None, 5),
    "co": (None, 20),
}
# Seuils stricts (« < 10 ») ; les autres sont inclusifs (« ≤ 5 », « ≤ 20 », « 19,5 à 23,5 »)
GAS_STRICT_MAX = {"lie"}


def gas_out(key, value):
    if value in (None, ""):
        return False
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    lo, hi = GAS_LIMITS[key]
    if lo is not None and v < lo:
        return True
    if hi is not None:
        return v >= hi if key in GAS_STRICT_MAX else v > hi
    return False


class Site(models.Model):
    name = models.CharField("Chantier", max_length=150, unique=True)
    location = models.CharField("Localisation", max_length=200, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Zone(models.Model):
    """Site (zone de travail) à l'intérieur d'un chantier : un chantier peut en avoir plusieurs."""

    chantier = models.ForeignKey(Site, on_delete=models.CASCADE, related_name="zones", verbose_name="Chantier")
    name = models.CharField("Site", max_length=150)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "site"
        constraints = [models.UniqueConstraint(fields=["chantier", "name"], name="unique_zone_par_chantier")]

    def __str__(self):
        return f"{self.chantier} — {self.name}"


def logo_path(instance, filename):
    ext = filename.rsplit(".", 1)[-1].lower()[:5]
    kind = "companies" if isinstance(instance, Company) else "header"
    return f"{connection.schema_name}/logos/{kind}-{instance.pk or 'new'}-{timezone.now():%Y%m%d%H%M%S}.{ext}"


class Company(models.Model):
    """Entreprise intervenante (structure exécutante)."""
    name = models.CharField("Entreprise", max_length=150, unique=True)
    logo = models.ImageField(upload_to=logo_path, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "companies"

    def __str__(self):
        return self.name


class Activity(models.Model):
    class Circuit(models.TextChoices):
        PREALABLE = "PREALABLE", "Autorisation préalable"
        INFORMATION = "INFORMATION", "Pour information"

    name = models.CharField("Activité", max_length=150, unique=True)
    icon = models.CharField(max_length=40, blank=True, help_text="Nom d'icône lucide")
    circuit = models.CharField(max_length=20, choices=Circuit.choices, default=Circuit.PREALABLE)
    materials = models.JSONField(default=list, blank=True)
    ppe = models.JSONField("EPI spécifiques", default=list, blank=True)
    checks = models.JSONField("Contrôles avant travaux", default=list, blank=True)
    # [{danger, risque, g, p, mesures}]
    risk_template = models.JSONField(default=list, blank=True)
    requires_gas = models.BooleanField("Mesure d'atmosphère", default=False)
    permit_kind = models.CharField("Type de permis", max_length=10, choices=KIND_CHOICES, default="GENERAL")
    # Champs propres : [{key, label, type: text|number|select, options?}]
    extra_fields = models.JSONField(default=list, blank=True)
    active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["order", "name"]
        verbose_name_plural = "activities"

    def __str__(self):
        return self.name


class DocumentSettings(models.Model):
    """En-tête des permis et analyses de risques de l'entreprise HSE (une seule ligne par schéma)."""
    company_name = models.CharField("Nom affiché", max_length=150, blank=True)
    logo = models.ImageField(upload_to=logo_path, blank=True)
    revision = models.CharField("Révision", max_length=20, default="01")
    emergency_phone = models.CharField("Numéro d'urgence", max_length=40, blank=True)
    # {GENERAL: "HSE-PT-01", ..., ANALYSE: "HSE-AR-01"}
    doc_codes = models.JSONField(default=dict, blank=True)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


COMMON_PPE = [
    "Casque", "Chaussures de sécurité", "Gilet haute visibilité", "Gants", "Lunettes de protection",
]


class Permit(models.Model):
    class Status(models.TextChoices):
        EN_ATTENTE = "EN_ATTENTE", "En attente de validation"
        A_CORRIGER = "A_CORRIGER", "Correction demandée"
        A_CONTROLER = "A_CONTROLER", "En attente de la mission de contrôle"
        VALIDE = "VALIDE", "Validé"
        TRANSMIS = "TRANSMIS", "Transmis (pour information)"
        REFUSE = "REFUSE", "Refusé"
        SUSPENDU = "SUSPENDU", "Suspendu"
        TERMINE = "TERMINE", "Travaux terminés"
        CLOTURE = "CLOTURE", "Clôturé"

    # Statuts où le superviseur peut encore modifier son permis
    EDITABLE_STATUSES = [Status.EN_ATTENTE, Status.A_CORRIGER, Status.A_CONTROLER, Status.VALIDE, Status.TRANSMIS]
    # Statuts où les travaux sont en cours sur le terrain
    ACTIVE_STATUSES = [Status.VALIDE, Status.TRANSMIS]

    number = models.CharField(max_length=20, unique=True, editable=False)
    activity = models.ForeignKey(Activity, on_delete=models.PROTECT, related_name="permits")
    supervisor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="permits")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="permits")
    zone = models.ForeignKey(Zone, on_delete=models.PROTECT, null=True, blank=True, related_name="permits",
                             verbose_name="Site")
    # Position GPS du superviseur au moment de la saisie (relevée automatiquement par le navigateur)
    gps_lat = models.DecimalField("Latitude", max_digits=9, decimal_places=6, null=True, blank=True)
    gps_lng = models.DecimalField("Longitude", max_digits=9, decimal_places=6, null=True, blank=True)
    gps_accuracy = models.PositiveIntegerField("Précision GPS (m)", null=True, blank=True)
    location = models.CharField("Localisation précise", max_length=200)
    works_manager = models.CharField("Responsable des travaux", max_length=150)
    company = models.ForeignKey(Company, on_delete=models.SET_NULL, null=True, blank=True)
    headcount = models.PositiveIntegerField("Effectif mobilisé")
    start_at = models.DateTimeField("Début des travaux")
    end_at = models.DateTimeField("Fin prévue")
    materials = models.TextField("Matériels / équipements")
    description = models.TextField("Description des travaux")
    extra_data = models.JSONField(default=dict, blank=True)
    # Contenu propre au type de permis (types de travail, dangers, EPC, documents, levage, atmosphère…)
    form_data = models.JSONField(default=dict, blank=True)
    # Conclusion de l'analyse de risques : {decision, conditions, specific_permits, team: [{name, function}]}
    analysis = models.JSONField(default=dict, blank=True)
    # Mesures de prévention [{n, phase, label, answer: REQUIS|FAIT|NA}] (anciens permis : OUI|NON|NA)
    checks = models.JSONField(default=list, blank=True)
    gas = models.JSONField(default=dict, blank=True)  # {o2, lie, h2s, co}
    ppe = models.JSONField(default=list, blank=True)
    observations = models.TextField(blank=True)
    commitment = models.BooleanField(default=False)

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.EN_ATTENTE)
    risk_level = models.CharField(max_length=10, default="FAIBLE")
    client_uuid = models.UUIDField(null=True, blank=True, unique=True, help_text="Anti-doublon envoi hors ligne")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.number} — {self.activity}"

    def save(self, *args, **kwargs):
        if not self.number:
            year = timezone.now().year
            last = Permit.objects.filter(number__startswith=f"PT-{year}-").order_by("-number").first()
            seq = int(last.number.split("-")[-1]) + 1 if last else 1
            self.number = f"PT-{year}-{seq:04d}"
        super().save(*args, **kwargs)

    def compute_risk_level(self):
        levels = [risk_level(r.g, r.p) for r in self.risks.all()]
        self.risk_level = max(levels, key=RISK_ORDER.index) if levels else "FAIBLE"
        return self.risk_level

    @property
    def failed_checks(self):
        """Mesures restées « Requis » (ou « Non » sur les anciens permis) : signalées au responsable."""
        return [c["label"] for c in self.checks if c.get("answer") in ("NON", "REQUIS")]

    @property
    def analysis_number(self):
        return self.number.replace("PT-", "AR-", 1) if self.number else ""

    @property
    def gas_alerts(self):
        """Gaz hors seuil sur la mesure principale ou sur l'une des mesures du registre d'atmosphère."""
        readings = [self.gas or {}] + list((self.form_data or {}).get("atmosphere") or [])
        alerts = []
        for key in GAS_LIMITS:
            for reading in readings:
                if isinstance(reading, dict) and gas_out(key, reading.get(key)):
                    alerts.append(key)
                    break
        return alerts


class RiskRow(models.Model):
    permit = models.ForeignKey(Permit, on_delete=models.CASCADE, related_name="risks")
    danger = models.CharField(max_length=200)
    risque = models.CharField(max_length=200)
    g = models.PositiveSmallIntegerField()
    p = models.PositiveSmallIntegerField()
    mesures = models.TextField(blank=True)
    # Nature des mesures : S suppression/substitution, T technique/collective, O organisation, E EPI
    codes = models.JSONField(default=list, blank=True)

    @property
    def level(self):
        return risk_level(self.g, self.p)


def permit_photo_path(instance, filename):
    return f"{connection.schema_name}/permits/{instance.permit_id}/{filename}"


class PermitPhoto(models.Model):
    permit = models.ForeignKey(Permit, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to=permit_photo_path)
    created_at = models.DateTimeField(auto_now_add=True)


def signature_path(instance, filename):
    return f"{connection.schema_name}/permits/{instance.permit_id}/signatures/{filename}"


class PermitSignature(models.Model):
    """Signature manuscrite (tracée à l'écran) d'une personne sur le permis ou l'analyse de risques.

    slot : demande · demandeur · executant-<clé> · team-<clé> (équipe informée)
           approbation · visa · fin · cloture (signatures du circuit de validation)
    """
    WORKFLOW_SLOTS = ("approbation", "visa", "fin", "cloture")

    permit = models.ForeignKey(Permit, on_delete=models.CASCADE, related_name="sign_offs")
    slot = models.CharField(max_length=40)
    name = models.CharField("Nom", max_length=150)
    company = models.CharField("Société", max_length=150, blank=True)
    role = models.CharField("Fonction", max_length=150, blank=True)
    image = models.ImageField(upload_to=signature_path)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    signed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["signed_at"]
        constraints = [models.UniqueConstraint(fields=["permit", "slot"], name="unique_signature_slot")]

    def delete(self, *args, **kwargs):
        self.image.delete(save=False)
        return super().delete(*args, **kwargs)


class PermitEvent(models.Model):
    """Historique : soumission, décisions, observations, fin de travaux…"""

    class Action(models.TextChoices):
        SOUMIS = "SOUMIS", "Soumis"
        RESOUMIS = "RESOUMIS", "Renvoyé après correction"
        MODIFIE = "MODIFIE", "Modifié par le superviseur"
        VALIDE_RESP = "VALIDE_RESP", "Validé par le responsable HSE"
        VALIDE = "VALIDE", "Validé"
        CORRECTION = "CORRECTION", "Correction demandée"
        OBSERVATION = "OBSERVATION", "Observation"
        REFUSE = "REFUSE", "Refusé"
        SUSPENDU = "SUSPENDU", "Suspendu"
        REPRIS = "REPRIS", "Suspension levée"
        TERMINE = "TERMINE", "Fin des travaux déclarée"
        CLOTURE = "CLOTURE", "Clôturé"
        MESSAGE = "MESSAGE", "Message"

    permit = models.ForeignKey(Permit, on_delete=models.CASCADE, related_name="events")
    # Réponse à une observation, une demande de correction ou un autre message
    reply_to = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="replies")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    action = models.CharField(max_length=20, choices=Action.choices)
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class JournalEntry(models.Model):
    """Main courante HSE."""

    class Kind(models.TextChoices):
        RAPPORT = "RAPPORT", "Rapport journalier"
        INCIDENT = "INCIDENT", "Incident"
        NON_CONFORMITE = "NON_CONFORMITE", "Non-conformité"
        INSPECTION = "INSPECTION", "Inspection HSE"
        CAUSERIE = "CAUSERIE", "Causerie HSE"

    kind = models.CharField(max_length=20, choices=Kind.choices)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="journal")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="journal")
    occurred_at = models.DateTimeField()
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    # Champs selon le type : gravité, mesures immédiates, catégorie, action corrective,
    # échéance, objet, résultat, constats, thème, animateur, participants…
    data = models.JSONField(default=dict, blank=True)
    treated = models.BooleanField(default=False)
    treated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    treated_at = models.DateTimeField(null=True, blank=True)
    treated_comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-occurred_at"]
        verbose_name_plural = "journal entries"

    @property
    def needs_treatment(self):
        return self.kind in (self.Kind.INCIDENT, self.Kind.NON_CONFORMITE)


def journal_photo_path(instance, filename):
    return f"{connection.schema_name}/journal/{instance.entry_id}/{filename}"


class JournalPhoto(models.Model):
    entry = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to=journal_photo_path)


class Notification(models.Model):
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=200)
    body = models.CharField(max_length=400, blank=True)
    link = models.CharField(max_length=200, blank=True)
    level = models.CharField(max_length=10, default="info")  # info | warning | danger | success
    read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


# ---------------------------------------------------------------------------
# Procédures : rédigées par le responsable HSE, visées par la mission de contrôle
# ---------------------------------------------------------------------------
class Procedure(models.Model):
    class Status(models.TextChoices):
        EN_ATTENTE = "EN_ATTENTE", "En attente de la mission de contrôle"
        A_CORRIGER = "A_CORRIGER", "Correction demandée"
        VALIDEE = "VALIDEE", "Validée"
        REFUSEE = "REFUSEE", "Refusée"

    number = models.CharField(max_length=20, unique=True, editable=False)
    title = models.CharField("Titre", max_length=200)
    body = models.TextField("Contenu")
    chantier = models.ForeignKey(Site, on_delete=models.SET_NULL, null=True, blank=True, related_name="procedures")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="procedures")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.EN_ATTENTE)
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    EDITABLE_STATUSES = [Status.EN_ATTENTE, Status.A_CORRIGER]

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.number} — {self.title}"

    def save(self, *args, **kwargs):
        if not self.number:
            year = timezone.now().year
            last = Procedure.objects.filter(number__startswith=f"PR-{year}-").order_by("-number").first()
            seq = int(last.number.split("-")[-1]) + 1 if last else 1
            self.number = f"PR-{year}-{seq:04d}"
        super().save(*args, **kwargs)


def procedure_file_path(instance, filename):
    return f"{connection.schema_name}/procedures/{instance.procedure_id}/{filename}"


class ProcedureAttachment(models.Model):
    class Kind(models.TextChoices):
        PHOTO = "PHOTO", "Photo"
        VIDEO = "VIDEO", "Vidéo"

    procedure = models.ForeignKey(Procedure, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to=procedure_file_path)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    name = models.CharField(max_length=200, blank=True)
    size = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class ProcedureEvent(models.Model):
    class Action(models.TextChoices):
        SOUMISE = "SOUMISE", "Envoyée à la mission de contrôle"
        RESOUMISE = "RESOUMISE", "Renvoyée après correction"
        MODIFIEE = "MODIFIEE", "Modifiée"
        VALIDEE = "VALIDEE", "Validée"
        CORRECTION = "CORRECTION", "Correction demandée"
        REFUSEE = "REFUSEE", "Refusée"
        MESSAGE = "MESSAGE", "Message"

    procedure = models.ForeignKey(Procedure, on_delete=models.CASCADE, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    action = models.CharField(max_length=20, choices=Action.choices)
    comment = models.TextField(blank=True)
    reply_to = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="replies")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


# ---------------------------------------------------------------------------
# Fiches terrain : inspection des équipements et engins, sensibilisation
# (formulaires docs/inspection-vierge.pdf et docs/sensibilisation-vierge.pdf)
# ---------------------------------------------------------------------------

def fieldwork_path(instance, filename):
    owner = getattr(instance, "inspection_id", None) or getattr(instance, "session_id", None) or "x"
    folder = "inspections" if isinstance(instance, (Inspection, InspectionItem)) else "sensibilisations"
    return f"{connection.schema_name}/{folder}/{owner if owner != 'x' else instance.pk or 'new'}/{filename}"


def next_number(model, prefix):
    year = timezone.now().year
    last = model.objects.filter(number__startswith=f"{prefix}-{year}-").order_by("-number").first()
    seq = int(last.number.split("-")[-1]) + 1 if last else 1
    return f"{prefix}-{year}-{seq:04d}"


class FieldSheet(models.Model):
    """Champs communs aux deux fiches (en-tête et bandeau du formulaire)."""

    class Status(models.TextChoices):
        SOUMISE = "SOUMISE", "Soumise"
        VISEE = "VISEE", "Visée par le responsable"

    number = models.CharField(max_length=20, unique=True, editable=False)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+",
                               verbose_name="Superviseur HSE")
    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="+", verbose_name="Chantier")
    zone = models.ForeignKey(Zone, on_delete=models.PROTECT, null=True, blank=True, related_name="+", verbose_name="Site")
    company = models.ForeignKey(Company, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                verbose_name="Entreprise intervenante")
    date = models.DateField()
    start_time = models.TimeField("Heure de début")
    end_time = models.TimeField("Heure de fin", null=True, blank=True)
    location = models.CharField("Lieu", max_length=200)
    gps_lat = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    gps_lng = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    gps_accuracy = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SOUMISE)
    # Signature tracée du superviseur HSE
    signature = models.ImageField(upload_to=fieldwork_path, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    PREFIX = ""

    class Meta:
        abstract = True
        ordering = ["-date", "-created_at"]

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = next_number(type(self), self.PREFIX)
        super().save(*args, **kwargs)


class Inspection(FieldSheet):
    """Fiche d'inspection des équipements et engins."""
    PREFIX = "INS"

    class Meta(FieldSheet.Meta):
        pass

    def __str__(self):
        return self.number

    @property
    def non_conformities(self):
        return [i for i in self.items.all() if i.result == InspectionItem.Result.NON_CONFORME]


class InspectionItem(models.Model):
    class Result(models.TextChoices):
        CONFORME = "CONFORME", "Conforme"
        NON_CONFORME = "NON_CONFORME", "Non conforme"

    inspection = models.ForeignKey(Inspection, on_delete=models.CASCADE, related_name="items")
    order = models.PositiveSmallIntegerField(default=0)
    equipment = models.CharField("Équipement ou engin", max_length=150)
    reference = models.CharField("Numéro", max_length=80, blank=True)
    result = models.CharField(max_length=15, choices=Result.choices)
    observations = models.TextField(blank=True)
    # Photo de la fiche de l'équipement (carnet, étiquette de vérification…)
    photo = models.ImageField(upload_to=fieldwork_path, blank=True)

    class Meta:
        ordering = ["order", "id"]


class Awareness(FieldSheet):
    """Séance de sensibilisation : pré-start meeting ou quart d'heure sécurité."""
    PREFIX = "SEN"

    class Kind(models.TextChoices):
        PRESTART = "PRESTART", "Pré-start meeting"
        QUART_HEURE = "QUART_HEURE", "Quart d'heure sécurité"

    kind = models.CharField("Type de séance", max_length=15, choices=Kind.choices, default=Kind.QUART_HEURE)
    theme = models.TextField("Thème de la sensibilisation")

    class Meta(FieldSheet.Meta):
        pass

    def __str__(self):
        return self.number


class AwarenessRisk(models.Model):
    session = models.ForeignKey(Awareness, on_delete=models.CASCADE, related_name="risks")
    order = models.PositiveSmallIntegerField(default=0)
    danger = models.CharField(max_length=200)
    risque = models.CharField(max_length=200, blank=True)
    mesures = models.TextField(blank=True)

    class Meta:
        ordering = ["order", "id"]


class AwarenessPerson(models.Model):
    """Animateur ou participant, avec sa signature tracée."""

    class Role(models.TextChoices):
        ANIMATEUR = "ANIMATEUR", "Animateur"
        PARTICIPANT = "PARTICIPANT", "Participant"

    session = models.ForeignKey(Awareness, on_delete=models.CASCADE, related_name="people")
    role = models.CharField(max_length=12, choices=Role.choices)
    order = models.PositiveSmallIntegerField(default=0)
    name = models.CharField("Nom et prénom", max_length=150)
    function = models.CharField("Fonction", max_length=150, blank=True)
    signature = models.ImageField(upload_to=fieldwork_path, blank=True)

    class Meta:
        ordering = ["role", "order", "id"]
