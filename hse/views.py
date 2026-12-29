import csv
import json
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.utils import timezone
from django_filters import rest_framework as df
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action, api_view, parser_classes, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.middleware import touch_last_seen
from accounts.permissions import CanOversee, IsContributor, IsResponsable, IsResponsableOrReadOnly

from .pdf import build_permit_pdf
from . import permit_templates as tpl
from .models import COMMON_PPE, GAS_LIMITS, Activity, Company, DocumentSettings, JournalEntry, Notification, Permit, Site, Zone
from .serializers import (
    ActionSerializer, ActivitySerializer, CompanySerializer, DocumentSettingsSerializer, JournalEntrySerializer,
    NotificationSerializer, PermitListSerializer, PermitSerializer, SiteSerializer, ZoneSerializer,
)
from .serializers import org_display_name, save_signature
from .services import apply_action, notify, responsables, tenant_users


# Actions visées par une signature tracée : emplacement de la signature
SIGNED_ACTIONS = {"validate": "approbation", "finish": "fin", "close": "cloture"}


class TouchMixin:
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.user.is_authenticated:
            touch_last_seen(request.user)


class SiteViewSet(TouchMixin, viewsets.ModelViewSet):
    queryset = Site.objects.prefetch_related("zones")
    serializer_class = SiteSerializer
    permission_classes = [IsResponsableOrReadOnly]
    pagination_class = None


class ZoneViewSet(TouchMixin, viewsets.ModelViewSet):
    queryset = Zone.objects.select_related("chantier")
    serializer_class = ZoneSerializer
    permission_classes = [IsResponsableOrReadOnly]
    pagination_class = None
    filterset_fields = ["chantier", "active"]


class CompanyViewSet(TouchMixin, viewsets.ModelViewSet):
    queryset = Company.objects.all()
    serializer_class = CompanySerializer
    permission_classes = [IsResponsableOrReadOnly]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    pagination_class = None


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
@parser_classes([JSONParser, MultiPartParser, FormParser])
def document_settings(request):
    """En-tête des documents : logo de l'entreprise HSE, codes, révision, numéro d'urgence."""
    obj = DocumentSettings.load()
    if request.method == "PATCH":
        if not request.user.is_responsable:
            raise PermissionDenied("Réservé au responsable HSE.")
        data = {k: request.data.get(k) for k in request.data}
        # doc_codes arrive en JSON texte dans un envoi multipart
        if isinstance(data.get("doc_codes"), str):
            try:
                data["doc_codes"] = json.loads(data["doc_codes"])
            except ValueError:
                raise ValidationError({"doc_codes": "Format invalide."})
        ser = DocumentSettingsSerializer(obj, data=data, partial=True, context={"request": request})
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)
    return Response(DocumentSettingsSerializer(obj, context={"request": request}).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def permit_templates(request):
    """Modèles de permis (listes à cocher, mesures) et barème de l'analyse de risques."""
    return Response({
        "templates": tpl.public_templates(),
        "specific_permits": tpl.SPECIFIC_PERMITS,
        "decisions": [{"value": v, "label": l} for v, l in tpl.DECISIONS],
        "risk_levels": tpl.RISK_LEVELS,
        "measure_codes": tpl.MEASURE_CODES,
        "gas_limits": GAS_LIMITS,
    })


class ActivityViewSet(TouchMixin, viewsets.ModelViewSet):
    queryset = Activity.objects.all()
    serializer_class = ActivitySerializer
    permission_classes = [IsResponsableOrReadOnly]
    pagination_class = None

    def get_queryset(self):
        qs = super().get_queryset()
        if not self.request.user.is_responsable:
            qs = qs.filter(active=True)
        return qs


class PermitFilter(df.FilterSet):
    date_from = df.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = df.DateFilter(field_name="created_at", lookup_expr="date__lte")
    status = df.MultipleChoiceFilter(choices=Permit.Status.choices)

    class Meta:
        model = Permit
        fields = ["site", "supervisor", "activity", "status", "risk_level"]


class PermitViewSet(TouchMixin, viewsets.ModelViewSet):
    permission_classes = [IsContributor]
    filterset_class = PermitFilter
    search_fields = ["number", "location", "description", "works_manager", "supervisor__last_name",
                     "supervisor__first_name", "site__name", "activity__name"]
    ordering_fields = ["created_at", "start_at", "risk_level"]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        qs = Permit.objects.select_related("activity", "site", "zone", "supervisor", "company")
        u = self.request.user
        # Un superviseur ne voit que ses propres permis ; responsable et mission de contrôle voient tout
        if not u.can_oversee:
            qs = qs.filter(supervisor=u)
        if self.action == "retrieve":
            qs = qs.prefetch_related("risks", "photos", "sign_offs", "events__actor", "events__reply_to__actor")
        return qs

    def get_serializer_class(self):
        return PermitListSerializer if self.action == "list" else PermitSerializer

    def perform_update(self, serializer):
        p = serializer.instance
        if p.supervisor_id != self.request.user.id:
            raise PermissionDenied("Vous ne pouvez modifier que vos permis.")
        if p.status not in Permit.EDITABLE_STATUSES:
            raise ValidationError({"status": f"Un permis « {p.get_status_display().lower()} » ne peut plus être modifié."})
        serializer.save()

    @action(detail=True, methods=["post"])
    def act(self, request, pk=None):
        ser = ActionSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)
        signature = data.pop("signature", "")
        with transaction.atomic():
            permit = apply_action(self.get_object(), request.user, **data)
            slot = SIGNED_ACTIONS.get(data["action"])
            if slot == "approbation" and request.user.role == "CONTROLEUR":
                slot = "visa"
            if signature and slot:
                u = request.user
                save_signature(permit, slot, signature, u.display_name, org_display_name(u), u.get_role_display(), u)
        permit = self.get_queryset().get(pk=permit.pk)
        return Response(PermitSerializer(permit, context={"request": request}).data)

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        """Fiche du permis au format PDF."""
        permit = self.get_object()
        resp = HttpResponse(build_permit_pdf(permit), content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="permis-{permit.number}.pdf"'
        return resp

    @action(detail=False, methods=["get"], permission_classes=[CanOversee])
    def export(self, request):
        """Registre des permis au format CSV (ouvrable dans Excel)."""
        qs = self.filter_queryset(self.get_queryset())
        resp = HttpResponse(content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = 'attachment; filename="registre-permis.csv"'
        resp.write("﻿")
        w = csv.writer(resp, delimiter=";")
        w.writerow(["N°", "Activité", "Chantier", "Site", "Localisation", "Superviseur", "Entreprise",
                    "Effectif", "Début", "Fin prévue", "Statut", "Risque", "Créé le"])
        for p in qs:
            w.writerow([p.number, p.activity.name, p.site.name, p.zone.name if p.zone else "", p.location, p.supervisor.display_name,
                        p.company.name if p.company else "", p.headcount,
                        timezone.localtime(p.start_at).strftime("%d/%m/%Y %H:%M"),
                        timezone.localtime(p.end_at).strftime("%d/%m/%Y %H:%M"),
                        p.get_status_display(), p.risk_level,
                        timezone.localtime(p.created_at).strftime("%d/%m/%Y %H:%M")])
        return resp


class JournalViewSet(TouchMixin, mixins.CreateModelMixin, mixins.ListModelMixin,
                     mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = JournalEntrySerializer
    permission_classes = [IsContributor]
    filterset_fields = ["kind", "site", "treated", "author"]
    search_fields = ["title", "description"]

    def get_queryset(self):
        qs = JournalEntry.objects.select_related("author", "site", "treated_by").prefetch_related("photos")
        if not self.request.user.can_oversee:
            qs = qs.filter(author=self.request.user)
        return qs

    def perform_create(self, serializer):
        e = serializer.save()
        lvl = "danger" if e.kind == "INCIDENT" else "warning" if e.kind == "NON_CONFORMITE" else "info"
        notify(responsables(), f"{e.get_kind_display()} — {e.site}", e.title, "/main-courante", lvl)

    @action(detail=True, methods=["post"], permission_classes=[IsResponsable])
    def treat(self, request, pk=None):
        e = self.get_object()
        e.treated = True
        e.treated_by = request.user
        e.treated_at = timezone.now()
        e.treated_comment = request.data.get("comment", "")
        e.save()
        notify([e.author], f"{e.get_kind_display()} traité", e.title, "/main-courante", "success")
        return Response(self.get_serializer(e).data)


class NotificationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = NotificationSerializer
    pagination_class = None

    def get_queryset(self):
        return Notification.objects.filter(recipient=self.request.user)[:50]

    @action(detail=False, methods=["get"])
    def unread(self, request):
        touch_last_seen(request.user)
        qs = Notification.objects.filter(recipient=request.user, read=False)
        since = request.query_params.get("since")
        new = qs.filter(id__gt=since) if since else qs.none()
        return Response({"count": qs.count(), "new": NotificationSerializer(new[:5], many=True).data})

    @action(detail=False, methods=["post"])
    def read_all(self, request):
        Notification.objects.filter(recipient=request.user, read=False).update(read=True)
        return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["GET"])
@permission_classes([IsContributor])
def reference(request):
    """Données de référence pour les formulaires."""
    return Response({
        "common_ppe": COMMON_PPE,
        "gas_limits": GAS_LIMITS,
        "statuses": [{"value": v, "label": l} for v, l in Permit.Status.choices],
        "journal_kinds": [{"value": v, "label": l} for v, l in JournalEntry.Kind.choices],
    })


@api_view(["GET"])
@permission_classes([CanOversee])
def dashboard(request):
    now = timezone.now()
    today = timezone.localdate()
    permits = Permit.objects.select_related("activity", "site", "supervisor")
    f = PermitFilter(request.query_params, queryset=permits)
    filtered = f.qs if f.is_valid() else permits

    active = filtered.filter(status__in=Permit.ACTIVE_STATUSES, start_at__lte=now + timedelta(hours=1))
    online = tenant_users().filter(last_seen__gte=now - timedelta(minutes=5))

    kpis = {
        "online": online.count(),
        "submitted_today": filtered.filter(created_at__date=today).count(),
        "pending": filtered.filter(status=Permit.Status.EN_ATTENTE).count(),
        "to_control": filtered.filter(status=Permit.Status.A_CONTROLER).count(),
        "validated": filtered.filter(status__in=Permit.ACTIVE_STATUSES).count(),
        "suspended": filtered.filter(status=Permit.Status.SUSPENDU).count(),
        "closed_today": filtered.filter(closed_at__date=today).count(),
        "critical_active": active.filter(risk_level="CRITIQUE").count(),
        "open_issues": JournalEntry.objects.filter(
            kind__in=["INCIDENT", "NON_CONFORMITE"], treated=False).count(),
    }

    field = {}
    for p in active.order_by("site__name"):
        field.setdefault(p.site.name, []).append({
            "id": p.id, "number": p.number, "activity": p.activity.name,
            "supervisor": p.supervisor.display_name, "headcount": p.headcount,
            "materials": p.materials, "risk_level": p.risk_level, "status": p.status,
            "end_at": p.end_at,
        })
    on_field = [
        {"site": s, "headcount": sum(i["headcount"] for i in items), "permits": items}
        for s, items in field.items()
    ]

    by_activity = list(filtered.values("activity__name").annotate(n=Count("id")).order_by("-n"))
    by_site = list(filtered.values("site__name").annotate(n=Count("id")).order_by("-n"))
    by_status = list(filtered.values("status").annotate(n=Count("id")))

    # Tendance sur 14 jours
    start = today - timedelta(days=13)
    trend_qs = (filtered.filter(created_at__date__gte=start)
                .values("created_at__date").annotate(n=Count("id")))
    trend_map = {r["created_at__date"]: r["n"] for r in trend_qs}
    trend = [{"date": start + timedelta(days=i), "n": trend_map.get(start + timedelta(days=i), 0)}
             for i in range(14)]

    recent_journal = JournalEntrySerializer(
        JournalEntry.objects.select_related("author", "site").prefetch_related("photos")[:6],
        many=True, context={"request": request}).data

    return Response({
        "kpis": kpis,
        "on_field": on_field,
        "online_users": [{"id": u.id, "name": u.display_name, "role": u.role} for u in online],
        "by_activity": [{"label": r["activity__name"], "n": r["n"]} for r in by_activity],
        "by_site": [{"label": r["site__name"], "n": r["n"]} for r in by_site],
        "by_status": by_status,
        "trend": trend,
        "recent_journal": recent_journal,
        "headcount_on_field": active.aggregate(n=Sum("headcount"))["n"] or 0,
    })
