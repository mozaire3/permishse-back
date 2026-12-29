"""Fiches terrain : inspection des équipements et engins, séance de sensibilisation.

Reprennent les formulaires docs/inspection-vierge.pdf et docs/sensibilisation-vierge.pdf.
Tout compte ayant accès aux données (superviseur, responsable, mission de contrôle) peut
remplir une fiche. Le superviseur voit ses fiches ; le responsable et la mission de
contrôle voient toutes les fiches. Le responsable vise la fiche (statut « Visée »).
L'auteur peut la modifier tant qu'elle n'est pas visée.
"""
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from accounts.middleware import touch_last_seen
from accounts.permissions import IsContributor

from .models import Awareness, AwarenessPerson, AwarenessRisk, Inspection, InspectionItem
from .serializers import decode_image, decode_signature
from .services import notify, responsables

MAX_ROWS = 40
MAX_PEOPLE = 80


def abs_url(request, f):
    if not f:
        return None
    return request.build_absolute_uri(f.url) if request else f.url


class SheetSerializer(serializers.ModelSerializer):
    """Champs communs : en-tête, bandeau, GPS, signature du superviseur, visa du responsable."""
    author_name = serializers.CharField(source="author.display_name", read_only=True)
    site_name = serializers.CharField(source="site.name", read_only=True)
    zone_name = serializers.CharField(source="zone.name", default="", read_only=True)
    company_name = serializers.CharField(source="company.name", default="", read_only=True)
    company_logo = serializers.SerializerMethodField()
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    reviewed_by_name = serializers.CharField(source="reviewed_by.display_name", default="", read_only=True)
    signature_url = serializers.SerializerMethodField()
    # Signature tracée (data URL PNG), envoyée à la création ou à la modification
    signature = serializers.CharField(write_only=True, required=False, allow_blank=True)
    can_edit = serializers.SerializerMethodField()
    can_review = serializers.SerializerMethodField()

    COMMON = [
        "id", "number", "author", "author_name", "site", "site_name", "zone", "zone_name", "company", "company_name",
        "company_logo", "date", "start_time", "end_time", "location", "gps_lat", "gps_lng", "gps_accuracy", "status",
        "status_label", "signature", "signature_url", "signed_at", "reviewed_by_name", "reviewed_at", "review_comment",
        "created_at", "can_edit", "can_review",
    ]
    READ_ONLY = ["author", "status", "signed_at", "reviewed_at", "review_comment"]

    def get_company_logo(self, obj):
        return abs_url(self.context.get("request"), obj.company.logo if obj.company else None)

    def get_signature_url(self, obj):
        return abs_url(self.context.get("request"), obj.signature)

    def _user(self):
        req = self.context.get("request")
        return req.user if req else None

    def get_can_edit(self, obj):
        u = self._user()
        return bool(u and obj.author_id == u.id and obj.status == obj.Status.SOUMISE)

    def get_can_review(self, obj):
        u = self._user()
        return bool(u and u.is_responsable and obj.status == obj.Status.SOUMISE)

    def validate_signature(self, value):
        if value and not value.startswith("http"):
            decode_signature(value)
        return value

    def validate(self, attrs):
        site = attrs.get("site", getattr(self.instance, "site", None))
        zone = attrs["zone"] if "zone" in attrs else getattr(self.instance, "zone", None)
        if zone and site and zone.chantier_id != site.id:
            raise ValidationError({"zone": "Ce site n'appartient pas au chantier choisi."})
        start = attrs.get("start_time", getattr(self.instance, "start_time", None))
        end = attrs.get("end_time", getattr(self.instance, "end_time", None))
        if start and end and end < start:
            raise ValidationError({"end_time": "L'heure de fin doit être après l'heure de début."})
        if self.instance is None and not attrs.get("signature"):
            raise ValidationError({"signature": "La signature du superviseur HSE est obligatoire."})
        return attrs

    def _sign(self, obj, value):
        if value and not value.startswith("http"):
            if obj.signature:
                obj.signature.delete(save=False)
            obj.signature = decode_signature(value)
            obj.signed_at = timezone.now()
            obj.save(update_fields=["signature", "signed_at", "updated_at"])


def check_image(data_url):
    """Photo compressée côté client (data URL) ; une URL existante est conservée telle quelle."""
    if data_url and not str(data_url).startswith("http"):
        decode_image(data_url)
    return data_url


# --- Inspection -------------------------------------------------------------------------------

class InspectionItemSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(required=False)
    photo = serializers.CharField(required=False, allow_blank=True, allow_null=True)

    class Meta:
        model = InspectionItem
        fields = ["id", "equipment", "reference", "result", "observations", "photo"]

    def to_representation(self, obj):
        data = super().to_representation(obj)
        data["photo"] = abs_url(self.context.get("request"), obj.photo)
        data["result_label"] = obj.get_result_display()
        return data

    def validate_photo(self, value):
        return check_image(value)


class InspectionSerializer(SheetSerializer):
    items = InspectionItemSerializer(many=True)
    items_count = serializers.SerializerMethodField()
    non_conformities = serializers.SerializerMethodField()

    class Meta:
        model = Inspection
        fields = SheetSerializer.COMMON + ["items", "items_count", "non_conformities"]
        read_only_fields = SheetSerializer.READ_ONLY

    def get_items_count(self, obj):
        return len(obj.items.all())

    def get_non_conformities(self, obj):
        return len(obj.non_conformities)

    def validate_items(self, items):
        if not items:
            raise ValidationError("Inscrivez au moins un équipement ou engin.")
        if len(items) > MAX_ROWS:
            raise ValidationError(f"{MAX_ROWS} lignes au maximum.")
        return items

    def _save_items(self, obj, items):
        keep = {}
        for old in obj.items.all():
            keep[old.id] = old
        seen = set()
        for i, it in enumerate(items):
            photo = it.pop("photo", None)
            old = keep.get(it.pop("id", None))
            row = old or InspectionItem(inspection=obj)
            for k, v in it.items():
                setattr(row, k, v)
            row.order = i
            if photo and not photo.startswith("http"):
                if row.photo:
                    row.photo.delete(save=False)
                row.photo = decode_image(photo)
            elif not photo and row.photo:
                row.photo.delete(save=False)
                row.photo = ""
            row.save()
            seen.add(row.id)
        for old_id, old in keep.items():
            if old_id not in seen:
                if old.photo:
                    old.photo.delete(save=False)
                old.delete()

    @transaction.atomic
    def create(self, validated_data):
        items = validated_data.pop("items")
        signature = validated_data.pop("signature", "")
        obj = Inspection.objects.create(**validated_data, author=self.context["request"].user)
        self._save_items(obj, items)
        self._sign(obj, signature)
        return obj

    @transaction.atomic
    def update(self, instance, validated_data):
        items = validated_data.pop("items", None)
        signature = validated_data.pop("signature", "")
        for k, v in validated_data.items():
            setattr(instance, k, v)
        instance.save()
        if items is not None:
            self._save_items(instance, items)
        self._sign(instance, signature)
        return instance


# --- Sensibilisation ------------------------------------------------------------------------

class AwarenessRiskSerializer(serializers.ModelSerializer):
    class Meta:
        model = AwarenessRisk
        fields = ["danger", "risque", "mesures"]


class AwarenessPersonSerializer(serializers.ModelSerializer):
    signature = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    id = serializers.IntegerField(required=False)

    class Meta:
        model = AwarenessPerson
        fields = ["id", "role", "name", "function", "signature"]

    def to_representation(self, obj):
        data = super().to_representation(obj)
        data["signature"] = abs_url(self.context.get("request"), obj.signature)
        return data

    def validate_signature(self, value):
        if value and not value.startswith("http"):
            decode_signature(value)
        return value


class AwarenessSerializer(SheetSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    risks = AwarenessRiskSerializer(many=True, required=False)
    people = AwarenessPersonSerializer(many=True)
    participants_count = serializers.SerializerMethodField()

    class Meta:
        model = Awareness
        fields = SheetSerializer.COMMON + ["kind", "kind_label", "theme", "risks", "people", "participants_count"]
        read_only_fields = SheetSerializer.READ_ONLY

    def get_participants_count(self, obj):
        return sum(1 for p in obj.people.all() if p.role == AwarenessPerson.Role.PARTICIPANT)

    def validate_people(self, people):
        if len(people) > MAX_PEOPLE:
            raise ValidationError(f"{MAX_PEOPLE} personnes au maximum.")
        if not any(p["role"] == AwarenessPerson.Role.ANIMATEUR for p in people):
            raise ValidationError("Indiquez au moins un animateur.")
        return people

    def validate_risks(self, risks):
        if len(risks) > MAX_ROWS:
            raise ValidationError(f"{MAX_ROWS} lignes au maximum.")
        return risks

    def _save_children(self, obj, risks, people):
        if risks is not None:
            obj.risks.all().delete()
            AwarenessRisk.objects.bulk_create(
                [AwarenessRisk(session=obj, order=i, **r) for i, r in enumerate(risks) if r.get("danger", "").strip()])
        if people is None:
            return
        old = {p.id: p for p in obj.people.all()}
        seen = set()
        for i, person in enumerate(people):
            sig = person.pop("signature", None)
            row = old.get(person.pop("id", None)) or AwarenessPerson(session=obj)
            for k, v in person.items():
                setattr(row, k, v)
            row.order = i
            if sig and not sig.startswith("http"):
                if row.signature:
                    row.signature.delete(save=False)
                row.signature = decode_signature(sig)
            elif not sig and row.signature:
                row.signature.delete(save=False)
                row.signature = ""
            row.save()
            seen.add(row.id)
        for pid, p in old.items():
            if pid not in seen:
                if p.signature:
                    p.signature.delete(save=False)
                p.delete()

    @transaction.atomic
    def create(self, validated_data):
        risks = validated_data.pop("risks", [])
        people = validated_data.pop("people")
        signature = validated_data.pop("signature", "")
        obj = Awareness.objects.create(**validated_data, author=self.context["request"].user)
        self._save_children(obj, risks, people)
        self._sign(obj, signature)
        return obj

    @transaction.atomic
    def update(self, instance, validated_data):
        risks = validated_data.pop("risks", None)
        people = validated_data.pop("people", None)
        signature = validated_data.pop("signature", "")
        for k, v in validated_data.items():
            setattr(instance, k, v)
        instance.save()
        self._save_children(instance, risks, people)
        self._sign(instance, signature)
        return instance


# --- Vues -------------------------------------------------------------------------------------

class SheetViewSet(viewsets.ModelViewSet):
    permission_classes = [IsContributor]
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_fields = ["status", "site", "author"]
    search_fields = ["number", "location"]
    model = None
    label = ""
    path = ""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        touch_last_seen(request.user)

    def base_queryset(self):
        return self.model.objects.select_related("author", "site", "zone", "company", "reviewed_by")

    def get_queryset(self):
        qs = self.base_queryset()
        u = self.request.user
        return qs if u.can_oversee else qs.filter(author=u)

    def perform_update(self, serializer):
        obj = serializer.instance
        if obj.author_id != self.request.user.id:
            raise PermissionDenied("Seul l'auteur peut modifier la fiche.")
        if obj.status != obj.Status.SOUMISE:
            raise ValidationError({"status": "Une fiche visée ne peut plus être modifiée."})
        serializer.save()

    def notify_created(self, obj, level="info", extra=""):
        others = [u for u in responsables() if u.id != obj.author_id]
        notify(others, f"{self.label} {obj.number}", f"{obj.author.display_name} · {obj.site.name}{extra}",
               f"/{self.path}/{obj.id}", level)

    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        """Visa du responsable HSE."""
        obj = self.get_object()
        if not request.user.is_responsable:
            raise PermissionDenied("Réservé au responsable HSE.")
        if obj.status != obj.Status.SOUMISE:
            raise ValidationError({"status": "Fiche déjà visée."})
        obj.status = obj.Status.VISEE
        obj.reviewed_by = request.user
        obj.reviewed_at = timezone.now()
        obj.review_comment = str(request.data.get("comment", ""))[:2000]
        obj.save()
        notify([obj.author], f"{self.label} {obj.number} visée", obj.review_comment or "Visée par le responsable HSE.",
               f"/{self.path}/{obj.id}", "success")
        return Response(self.get_serializer(self.get_queryset().get(pk=obj.pk)).data)

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        from .pdf_fieldwork import build_awareness_pdf, build_inspection_pdf
        obj = self.get_object()
        build = build_inspection_pdf if isinstance(obj, Inspection) else build_awareness_pdf
        resp = HttpResponse(build(obj), content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="{obj.number}.pdf"'
        return resp


class InspectionViewSet(SheetViewSet):
    serializer_class = InspectionSerializer
    model = Inspection
    label = "Inspection"
    path = "inspections"

    def base_queryset(self):
        return super().base_queryset().prefetch_related("items")

    def perform_create(self, serializer):
        obj = serializer.save()
        nc = len(obj.non_conformities)
        self.notify_created(obj, "warning" if nc else "info", f" · {nc} non-conformité(s)" if nc else "")


class AwarenessViewSet(SheetViewSet):
    serializer_class = AwarenessSerializer
    model = Awareness
    label = "Sensibilisation"
    path = "sensibilisations"
    filterset_fields = SheetViewSet.filterset_fields + ["kind"]
    search_fields = SheetViewSet.search_fields + ["theme"]

    def base_queryset(self):
        return super().base_queryset().prefetch_related("risks", "people")

    def perform_create(self, serializer):
        obj = serializer.save()
        self.notify_created(obj, extra=f" · {obj.get_kind_display()}")
