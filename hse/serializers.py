import base64
import re
import uuid

from django.core.files.base import ContentFile
from django.db import models, transaction
from rest_framework import serializers

from .models import (
    GAS_LIMITS, Activity, Company, DocumentSettings, JournalEntry, JournalPhoto, Notification, Permit,
    PermitEvent, PermitPhoto, PermitSignature, RiskRow, Site, risk_level, Zone,
)
from .permit_templates import DECISIONS, lifting_ratio, template_for
from .services import initial_status, on_submitted, allowed_actions

MAX_PHOTOS = 8


def decode_image(data_url):
    """Accepte « data:image/jpeg;base64,... » (photos compressées côté client)."""
    try:
        header, b64 = data_url.split(";base64,")
        ext = header.split("/")[-1].replace("jpeg", "jpg")
        if ext not in ("jpg", "png", "webp"):
            raise ValueError
        return ContentFile(base64.b64decode(b64), name=f"{uuid.uuid4().hex[:12]}.{ext}")
    except Exception as exc:  # noqa: BLE001
        raise serializers.ValidationError("Photo invalide.") from exc


MAX_SIGNATURE = 400 * 1024
FORM_SLOTS = re.compile(r"^(demande|demandeur|executant-[\w-]{1,24}|team-[\w-]{1,24})$")


def decode_signature(data_url):
    """Signature tracée à l'écran : « data:image/png;base64,... »."""
    if not isinstance(data_url, str) or not data_url.startswith("data:image/png;base64,"):
        raise serializers.ValidationError("Signature invalide.")
    raw = base64.b64decode(data_url.split(",", 1)[1] or "", validate=False)
    if not raw.startswith(b"\x89PNG") or len(raw) > MAX_SIGNATURE:
        raise serializers.ValidationError("Signature invalide.")
    return ContentFile(raw, name=f"{uuid.uuid4().hex[:12]}.png")


def save_signature(permit, slot, data_url, name, company="", role="", user=None):
    image = decode_signature(data_url)
    for old in permit.sign_offs.filter(slot=slot):
        old.delete()
    return PermitSignature.objects.create(permit=permit, slot=slot, name=name[:150], company=company[:150],
                                          role=role[:150], image=image, user=user)


def org_display_name(user):
    s = DocumentSettings.load()
    org = getattr(user, "organization", None)
    return s.company_name or (org.name if org else "")


class ZoneSerializer(serializers.ModelSerializer):
    class Meta:
        model = Zone
        fields = ["id", "chantier", "name", "active"]
        validators = []

    def validate(self, attrs):
        chantier = attrs.get("chantier", getattr(self.instance, "chantier", None))
        name = attrs.get("name", getattr(self.instance, "name", "")).strip()
        dup = Zone.objects.filter(chantier=chantier, name__iexact=name)
        if self.instance:
            dup = dup.exclude(pk=self.instance.pk)
        if dup.exists():
            raise serializers.ValidationError({"name": "Ce site existe déjà sur ce chantier."})
        attrs["name"] = name
        return attrs


class SiteSerializer(serializers.ModelSerializer):
    zones = serializers.SerializerMethodField()

    class Meta:
        model = Site
        fields = ["id", "name", "location", "active", "zones"]

    def get_zones(self, obj):
        return [{"id": z.id, "name": z.name, "active": z.active} for z in obj.zones.all()]


MAX_LOGO = 2 * 1024 * 1024


def check_logo(f):
    if f and f.size > MAX_LOGO:
        raise serializers.ValidationError("Logo trop lourd (2 Mo au maximum).")
    return f


class LogoMixin(serializers.Serializer):
    """Logo envoyé en multipart ; remove_logo=true pour le retirer."""
    remove_logo = serializers.BooleanField(write_only=True, required=False, default=False)

    def validate_logo(self, f):
        return check_logo(f)

    def update(self, instance, validated_data):
        remove = validated_data.pop("remove_logo", False)
        if (remove or validated_data.get("logo")) and instance.logo:
            instance.logo.delete(save=False)
        if remove and not validated_data.get("logo"):
            instance.logo = ""
        return super().update(instance, validated_data)

    def create(self, validated_data):
        validated_data.pop("remove_logo", None)
        return super().create(validated_data)


class CompanySerializer(LogoMixin, serializers.ModelSerializer):
    logo = serializers.ImageField(required=False, allow_null=True)

    class Meta:
        model = Company
        fields = ["id", "name", "active", "logo", "remove_logo"]


class DocumentSettingsSerializer(LogoMixin, serializers.ModelSerializer):
    logo = serializers.ImageField(required=False, allow_null=True)
    organization_name = serializers.SerializerMethodField()
    display_name = serializers.SerializerMethodField()

    class Meta:
        model = DocumentSettings
        fields = ["company_name", "display_name", "organization_name", "logo", "remove_logo", "revision",
                  "emergency_phone", "doc_codes"]

    def _org(self):
        req = self.context.get("request")
        org = getattr(getattr(req, "user", None), "organization", None)
        return org.name if org else ""

    def get_organization_name(self, obj):
        return self._org()

    def get_display_name(self, obj):
        return obj.company_name or self._org()

    def validate_doc_codes(self, value):
        if not isinstance(value, dict) or any(not isinstance(v, str) or len(v) > 30 for v in value.values()):
            raise serializers.ValidationError("Codes invalides.")
        return value


class ActivitySerializer(serializers.ModelSerializer):
    circuit_label = serializers.CharField(source="get_circuit_display", read_only=True)
    permit_kind_label = serializers.CharField(source="get_permit_kind_display", read_only=True)

    class Meta:
        model = Activity
        fields = [
            "id", "name", "icon", "circuit", "circuit_label", "materials", "ppe", "checks",
            "risk_template", "requires_gas", "extra_fields", "active", "order", "permit_kind", "permit_kind_label",
        ]


class RiskRowSerializer(serializers.ModelSerializer):
    level = serializers.CharField(read_only=True)

    class Meta:
        model = RiskRow
        fields = ["id", "danger", "risque", "g", "p", "mesures", "codes", "level"]

    def validate(self, attrs):
        for k in ("g", "p"):
            if not 1 <= attrs[k] <= 4:
                raise serializers.ValidationError({k: "Entre 1 et 4."})
        codes = attrs.get("codes") or []
        if not isinstance(codes, list) or any(c not in ("S", "T", "O", "E") for c in codes):
            raise serializers.ValidationError({"codes": "Codes S, T, O ou E."})
        attrs["codes"] = [c for c in "STOE" if c in codes]
        return attrs


class EventSerializer(serializers.ModelSerializer):
    actor_name = serializers.CharField(source="actor.display_name", default="", read_only=True)
    actor_role = serializers.CharField(source="actor.get_role_display", default="", read_only=True)
    actor_id = serializers.IntegerField(source="actor.id", default=None, read_only=True)
    action_label = serializers.CharField(source="get_action_display", read_only=True)
    reply_to_excerpt = serializers.SerializerMethodField()

    class Meta:
        model = PermitEvent
        fields = ["id", "action", "action_label", "comment", "actor_id", "actor_name", "actor_role", "created_at",
                  "reply_to", "reply_to_excerpt"]

    def get_reply_to_excerpt(self, obj):
        if not obj.reply_to_id or not obj.reply_to:
            return None
        r = obj.reply_to
        text = r.comment if len(r.comment) <= 90 else r.comment[:87] + "…"
        return {"actor_name": r.actor.display_name if r.actor else "", "label": r.get_action_display(), "comment": text}


class PhotoSerializer(serializers.ModelSerializer):
    class Meta:
        model = PermitPhoto
        fields = ["id", "image"]


class PermitListSerializer(serializers.ModelSerializer):
    activity_name = serializers.CharField(source="activity.name", read_only=True)
    activity_icon = serializers.CharField(source="activity.icon", read_only=True)
    permit_kind = serializers.CharField(source="activity.permit_kind", read_only=True)
    site_name = serializers.CharField(source="site.name", read_only=True)
    zone_name = serializers.CharField(source="zone.name", default="", read_only=True)
    supervisor_name = serializers.CharField(source="supervisor.display_name", read_only=True)
    company_name = serializers.CharField(source="company.name", default="", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    alerts = serializers.SerializerMethodField()

    class Meta:
        model = Permit
        fields = [
            "id", "number", "activity", "activity_name", "activity_icon", "permit_kind", "site", "site_name", "zone", "zone_name",
            "location", "gps_lat", "gps_lng", "gps_accuracy", "supervisor", "supervisor_name", "company_name", "headcount", "materials",
            "start_at", "end_at", "status", "status_label", "risk_level", "created_at", "alerts",
        ]

    def get_alerts(self, obj):
        return {"failed_checks": len(obj.failed_checks), "gas": obj.gas_alerts}


class PermitSerializer(PermitListSerializer):
    risks = RiskRowSerializer(many=True)
    photos = PhotoSerializer(many=True, read_only=True)
    events = EventSerializer(many=True, read_only=True)
    new_photos = serializers.ListField(child=serializers.CharField(), write_only=True, required=False)
    remove_photos = serializers.ListField(child=serializers.IntegerField(), write_only=True, required=False)
    failed_checks = serializers.ListField(read_only=True)
    gas_limits = serializers.SerializerMethodField()
    allowed_actions = serializers.SerializerMethodField()
    company_logo = serializers.SerializerMethodField()
    analysis_number = serializers.CharField(read_only=True)
    lifting_ratio = serializers.SerializerMethodField()
    signatures = serializers.SerializerMethodField()
    sign_offs = serializers.SerializerMethodField()
    # [{slot, name, company, role, image: data URL}] : signatures tracées dans le formulaire
    new_signatures = serializers.ListField(child=serializers.DictField(), write_only=True, required=False)

    class Meta(PermitListSerializer.Meta):
        fields = PermitListSerializer.Meta.fields + [
            "works_manager", "company", "company_logo", "description", "extra_data", "form_data", "analysis",
            "analysis_number", "lifting_ratio", "signatures", "sign_offs", "new_signatures", "checks", "gas", "ppe",
            "observations", "commitment", "client_uuid", "risks", "photos", "events",
            "new_photos", "remove_photos", "failed_checks", "gas_limits", "decided_at", "closed_at",
            "allowed_actions",
        ]
        read_only_fields = ["supervisor", "status", "risk_level"]
        # L'unicité est gérée dans create() : un renvoi renvoie le permis existant
        extra_kwargs = {"client_uuid": {"validators": []}}

    def get_allowed_actions(self, obj):
        req = self.context.get("request")
        return allowed_actions(obj, req.user) if req and req.user.is_authenticated else []

    def get_gas_limits(self, obj):
        return GAS_LIMITS

    def get_company_logo(self, obj):
        if not obj.company or not obj.company.logo:
            return None
        req = self.context.get("request")
        return req.build_absolute_uri(obj.company.logo.url) if req else obj.company.logo.url

    def get_lifting_ratio(self, obj):
        return lifting_ratio((obj.form_data or {}).get("lifting") or {})

    def get_signatures(self, obj):
        return permit_signatures(obj, self.context.get("request"))

    def get_sign_offs(self, obj):
        req = self.context.get("request")
        return {s.slot: sign_off_data(s, req) for s in obj.sign_offs.all()}

    def validate_new_signatures(self, value):
        if len(value) > 60:
            raise serializers.ValidationError("Trop de signatures.")
        for item in value:
            if not FORM_SLOTS.match(str(item.get("slot", ""))):
                raise serializers.ValidationError("Emplacement de signature inconnu.")
            if not str(item.get("name", "")).strip():
                raise serializers.ValidationError("Le nom du signataire est obligatoire.")
            decode_signature(item.get("image"))
        return value

    def validate_form_data(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Format invalide.")
        for key in ("atmosphere", "register", "executants"):
            rows = value.get(key) or []
            if not isinstance(rows, list) or len(rows) > 40 or any(not isinstance(r, dict) for r in rows):
                raise serializers.ValidationError({key: "Format invalide."})
        return value

    def validate_analysis(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Format invalide.")
        if value.get("decision") not in (None, "", *dict(DECISIONS)):
            raise serializers.ValidationError({"decision": "Décision inconnue."})
        team = value.get("team") or []
        if not isinstance(team, list) or len(team) > 40:
            raise serializers.ValidationError({"team": "Format invalide."})
        return value

    def validate(self, attrs):
        start, end = attrs.get("start_at"), attrs.get("end_at")
        if start and end and end <= start:
            raise serializers.ValidationError({"end_at": "La fin doit être après le début."})
        site = attrs.get("site", getattr(self.instance, "site", None))
        zone = attrs["zone"] if "zone" in attrs else getattr(self.instance, "zone", None)
        if zone and site and zone.chantier_id != site.id:
            raise serializers.ValidationError({"zone": "Ce site n'appartient pas au chantier choisi."})
        if site and not zone and site.zones.filter(active=True).exists():
            raise serializers.ValidationError({"zone": "Choisissez le site du chantier."})
        if self.instance is None and not attrs.get("commitment"):
            raise serializers.ValidationError({"commitment": "L'engagement doit être coché."})
        if "risks" in attrs and not attrs["risks"]:
            raise serializers.ValidationError({"risks": "Au moins un danger est requis."})
        checks = attrs.get("checks") or []
        if any(c.get("answer") not in ("REQUIS", "FAIT", "NA", "OUI", "NON") for c in checks):
            raise serializers.ValidationError({"checks": "Répondez à chaque mesure."})
        activity = attrs.get("activity", getattr(self.instance, "activity", None))
        tpl = template_for(activity.permit_kind if activity else None)
        if tpl["max_hours"] and start and end and (end - start).total_seconds() > tpl["max_hours"] * 3600:
            limit = "7 jours" if tpl["max_hours"] > 48 else f"{tpl['max_hours']} h"
            raise serializers.ValidationError({"end_at": f"Ce permis est valable {limit} au maximum."})
        rows = [r for r in (attrs.get("form_data") or {}).get("atmosphere") or []
                if any(r.get(k) not in (None, "") for k in GAS_LIMITS)]
        if rows:
            attrs["gas"] = {k: rows[-1].get(k, "") for k in GAS_LIMITS}
        risks = attrs.get("risks")
        decision = (attrs.get("analysis") or {}).get("decision")
        if risks and decision == "AUTORISE" and any(risk_level(r["g"], r["p"]) == "CRITIQUE" for r in risks):
            raise serializers.ValidationError(
                {"analysis": "Un risque grave interdit le démarrage : choisissez « Autorisés sous conditions » ou « Refusés »."})
        nb = len(attrs.get("new_photos") or []) + (self.instance.photos.count() if self.instance else 0)
        if nb > MAX_PHOTOS:
            raise serializers.ValidationError({"new_photos": f"{MAX_PHOTOS} photos au maximum."})
        return attrs

    def _save_signatures(self, permit, items):
        for item in items or []:
            save_signature(permit, item["slot"], item["image"], str(item["name"]).strip(),
                           str(item.get("company", "")), str(item.get("role", "")), self.context["request"].user)
        # Exécutants / membres retirés : leur signature disparaît avec eux
        keep = {f"executant-{e.get('key')}" for e in (permit.form_data or {}).get("executants") or []}
        keep |= {f"team-{m.get('key')}" for m in (permit.analysis or {}).get("team") or []}
        for so in permit.sign_offs.filter(models.Q(slot__startswith="executant-") | models.Q(slot__startswith="team-")):
            if so.slot not in keep:
                so.delete()

    def _save_children(self, permit, risks, new_photos, remove_photos):
        if risks is not None:
            permit.risks.all().delete()
            RiskRow.objects.bulk_create([RiskRow(permit=permit, **r) for r in risks])
            permit.compute_risk_level()
        if remove_photos:
            for ph in permit.photos.filter(id__in=remove_photos):
                ph.image.delete(save=False)
                ph.delete()
        for data_url in new_photos or []:
            PermitPhoto.objects.create(permit=permit, image=decode_image(data_url))

    @transaction.atomic
    def create(self, validated_data):
        # Idempotence pour la file d'envoi hors ligne
        cu = validated_data.get("client_uuid")
        if cu and (existing := Permit.objects.filter(client_uuid=cu).first()):
            return existing
        risks = validated_data.pop("risks")
        new_photos = validated_data.pop("new_photos", [])
        validated_data.pop("remove_photos", None)
        new_signatures = validated_data.pop("new_signatures", [])
        permit = Permit(**validated_data, supervisor=self.context["request"].user)
        permit.status = initial_status(permit)
        permit.save()
        self._save_children(permit, risks, new_photos, None)
        self._save_signatures(permit, new_signatures)
        permit.save()
        on_submitted(permit)
        return permit

    @transaction.atomic
    def update(self, instance, validated_data):
        risks = validated_data.pop("risks", None)
        new_photos = validated_data.pop("new_photos", [])
        remove_photos = validated_data.pop("remove_photos", [])
        new_signatures = validated_data.pop("new_signatures", [])
        validated_data.pop("client_uuid", None)
        for k, v in validated_data.items():
            setattr(instance, k, v)
        previous = instance.status
        S = Permit.Status
        if previous == S.A_CORRIGER:
            # Correction demandée : renvoi dans le circuit normal
            instance.status = initial_status(instance)
        elif previous in (S.VALIDE, S.A_CONTROLER):
            # Un permis validé puis modifié doit être revalidé avant de reprendre les travaux
            instance.status = S.EN_ATTENTE
        instance.save()
        self._save_children(instance, risks, new_photos, remove_photos)
        self._save_signatures(instance, new_signatures)
        # Un permis modifié repart en validation : les visas déjà signés ne valent plus
        for so in instance.sign_offs.filter(slot__in=("approbation", "visa")):
            so.delete()
        instance.save()
        if previous == S.A_CORRIGER:
            on_submitted(instance, resubmitted=True)
        else:
            note = "Permis validé modifié : nouvelle validation requise." if previous in (S.VALIDE, S.A_CONTROLER) else ""
            on_submitted(instance, event=PermitEvent.Action.MODIFIE, comment=note)
        return instance


def sign_off_data(so, request=None):
    url = so.image.url if so.image else ""
    return {"slot": so.slot, "name": so.name, "company": so.company, "role": so.role, "signed_at": so.signed_at,
            "image": request.build_absolute_uri(url) if request and url else url}


def permit_signatures(permit, request=None):
    """Visas du permis, déduits de l'historique (une modification remet les validations à zéro),
    avec la signature tracée par la personne quand elle existe."""
    A = PermitEvent.Action
    drawn = {so.slot: so for so in permit.sign_offs.all()}

    def sign(user, at):
        return {"name": user.display_name if user else "", "role": user.get_role_display() if user else "",
                "at": at}

    sig = {"demande": sign(permit.supervisor, permit.created_at), "approbation": None, "visa": None,
           "fin": None, "cloture": None}
    for e in sorted(permit.events.all(), key=lambda x: x.created_at):
        role = getattr(e.actor, "role", "")
        if e.action in (A.MODIFIE, A.RESOUMIS):
            sig["approbation"] = sig["visa"] = None
        elif e.action == A.VALIDE_RESP or (e.action == A.VALIDE and role != "CONTROLEUR"):
            sig["approbation"] = sign(e.actor, e.created_at)
        elif e.action == A.VALIDE:
            sig["visa"] = sign(e.actor, e.created_at)
        elif e.action == A.TERMINE:
            sig["fin"] = sign(e.actor, e.created_at)
        elif e.action == A.CLOTURE:
            sig["cloture"] = sign(e.actor, e.created_at)
    for slot in ("demande", "approbation", "visa", "fin", "cloture"):
        if sig[slot] and slot in drawn:
            sig[slot]["image"] = sign_off_data(drawn[slot], request)["image"]
    return sig


class ActionSerializer(serializers.Serializer):
    action = serializers.CharField()
    comment = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)
    reply_to = serializers.IntegerField(required=False, allow_null=True, default=None)
    # Fin des travaux / clôture : {checks: [...], status: TERMINES|SUSPENDUS|AUTRE, note}
    closure = serializers.JSONField(required=False, default=None)
    # Signature tracée à l'écran pour viser l'action (validation, fin des travaux, clôture)
    signature = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_signature(self, value):
        if value:
            decode_signature(value)
        return value

    def validate_closure(self, value):
        if value is None:
            return None
        if not isinstance(value, dict):
            raise serializers.ValidationError("Format invalide.")
        if value.get("status") not in (None, "", "TERMINES", "SUSPENDUS", "AUTRE"):
            raise serializers.ValidationError("Statut inconnu.")
        clean = {k: value[k] for k in ("checks", "status", "note") if k in value}
        if not isinstance(clean.get("checks", []), list):
            raise serializers.ValidationError("Format invalide.")
        clean["note"] = str(clean.get("note", ""))[:500]
        return clean


class JournalEntrySerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    author_name = serializers.CharField(source="author.display_name", read_only=True)
    site_name = serializers.CharField(source="site.name", read_only=True)
    treated_by_name = serializers.CharField(source="treated_by.display_name", default="", read_only=True)
    photos = serializers.SerializerMethodField()
    new_photos = serializers.ListField(child=serializers.CharField(), write_only=True, required=False)

    class Meta:
        model = JournalEntry
        fields = [
            "id", "kind", "kind_label", "author", "author_name", "site", "site_name", "occurred_at",
            "title", "description", "data", "treated", "treated_by_name", "treated_at",
            "treated_comment", "photos", "new_photos", "created_at",
        ]
        read_only_fields = ["author", "treated", "treated_at", "treated_comment"]

    def get_photos(self, obj):
        req = self.context.get("request")
        return [req.build_absolute_uri(p.image.url) if req else p.image.url for p in obj.photos.all()]

    @transaction.atomic
    def create(self, validated_data):
        photos = validated_data.pop("new_photos", [])[:MAX_PHOTOS]
        entry = JournalEntry.objects.create(**validated_data, author=self.context["request"].user)
        for d in photos:
            JournalPhoto.objects.create(entry=entry, image=decode_image(d))
        return entry


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "title", "body", "link", "level", "read", "created_at"]


__all__ = ["risk_level"]
