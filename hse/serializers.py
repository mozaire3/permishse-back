import base64
import uuid

from django.core.files.base import ContentFile
from django.db import transaction
from rest_framework import serializers

from .models import (
    GAS_LIMITS, Activity, Company, JournalEntry, JournalPhoto, Notification, Permit,
    PermitEvent, PermitPhoto, RiskRow, Site, risk_level, Zone,
)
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


class CompanySerializer(serializers.ModelSerializer):
    class Meta:
        model = Company
        fields = ["id", "name", "active"]


class ActivitySerializer(serializers.ModelSerializer):
    circuit_label = serializers.CharField(source="get_circuit_display", read_only=True)

    class Meta:
        model = Activity
        fields = [
            "id", "name", "icon", "circuit", "circuit_label", "materials", "ppe", "checks",
            "risk_template", "requires_gas", "extra_fields", "active", "order",
        ]


class RiskRowSerializer(serializers.ModelSerializer):
    level = serializers.CharField(read_only=True)

    class Meta:
        model = RiskRow
        fields = ["id", "danger", "risque", "g", "p", "mesures", "level"]

    def validate(self, attrs):
        for k in ("g", "p"):
            if not 1 <= attrs[k] <= 4:
                raise serializers.ValidationError({k: "Entre 1 et 4."})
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
    site_name = serializers.CharField(source="site.name", read_only=True)
    zone_name = serializers.CharField(source="zone.name", default="", read_only=True)
    supervisor_name = serializers.CharField(source="supervisor.display_name", read_only=True)
    company_name = serializers.CharField(source="company.name", default="", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    alerts = serializers.SerializerMethodField()

    class Meta:
        model = Permit
        fields = [
            "id", "number", "activity", "activity_name", "activity_icon", "site", "site_name", "zone", "zone_name",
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

    class Meta(PermitListSerializer.Meta):
        fields = PermitListSerializer.Meta.fields + [
            "works_manager", "company", "description", "extra_data", "checks", "gas", "ppe",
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
        if any(c.get("answer") not in ("OUI", "NON", "NA") for c in checks):
            raise serializers.ValidationError({"checks": "Répondez à chaque contrôle."})
        nb = len(attrs.get("new_photos") or []) + (self.instance.photos.count() if self.instance else 0)
        if nb > MAX_PHOTOS:
            raise serializers.ValidationError({"new_photos": f"{MAX_PHOTOS} photos au maximum."})
        return attrs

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
        permit = Permit(**validated_data, supervisor=self.context["request"].user)
        permit.status = initial_status(permit)
        permit.save()
        self._save_children(permit, risks, new_photos, None)
        permit.save()
        on_submitted(permit)
        return permit

    @transaction.atomic
    def update(self, instance, validated_data):
        risks = validated_data.pop("risks", None)
        new_photos = validated_data.pop("new_photos", [])
        remove_photos = validated_data.pop("remove_photos", [])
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
        instance.save()
        if previous == S.A_CORRIGER:
            on_submitted(instance, resubmitted=True)
        else:
            note = "Permis validé modifié : nouvelle validation requise." if previous in (S.VALIDE, S.A_CONTROLER) else ""
            on_submitted(instance, event=PermitEvent.Action.MODIFIE, comment=note)
        return instance


class ActionSerializer(serializers.Serializer):
    action = serializers.CharField()
    comment = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)
    reply_to = serializers.IntegerField(required=False, allow_null=True, default=None)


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
