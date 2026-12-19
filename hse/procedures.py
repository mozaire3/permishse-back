"""Procédures : rédigées par le responsable HSE (texte + photos/vidéos), visées par la mission de contrôle.

Circuit : EN_ATTENTE → (mission de contrôle) VALIDEE | REFUSEE | A_CORRIGER → (responsable corrige) EN_ATTENTE…
Responsable et mission de contrôle peuvent échanger des messages à tout moment.
"""
import os

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.response import Response

from accounts.middleware import touch_last_seen

from .models import Procedure, ProcedureAttachment, ProcedureEvent
from .services import controleurs, notify, responsables

S = Procedure.Status
A = ProcedureEvent.Action

MAX_FILES = 10
MAX_PHOTO = 15 * 1024 * 1024
MAX_VIDEO = 50 * 1024 * 1024
VIDEO_TYPES = {"video/mp4", "video/quicktime", "video/webm", "video/3gpp", "video/x-matroska"}

# action -> (rôle autorisé, statuts de départ, statut d'arrivée, événement, motif obligatoire)
RULES = {
    "validate": ("ctrl", [S.EN_ATTENTE], S.VALIDEE, A.VALIDEE, False),
    "request_correction": ("ctrl", [S.EN_ATTENTE], S.A_CORRIGER, A.CORRECTION, True),
    "refuse": ("ctrl", [S.EN_ATTENTE], S.REFUSEE, A.REFUSEE, True),
    "message": ("any", list(S.values), None, A.MESSAGE, True),
}


class ProcedurePermission(BasePermission):
    """Lecture : responsable HSE et mission de contrôle. Rédaction : responsable HSE."""

    message = "Réservé au responsable HSE et à la mission de contrôle."

    def has_permission(self, request, view):
        u = request.user
        if not (u and u.is_authenticated and u.can_oversee):
            return False
        if request.method in SAFE_METHODS or getattr(view, "action", None) == "act":
            return True
        return u.is_responsable


def allowed_actions(proc, user):
    out = []
    for name, (role, sources, *_rest) in RULES.items():
        ok_role = user.can_oversee if role == "any" else user.is_controleur
        if ok_role and proc.status in sources:
            out.append(name)
    if user.is_responsable and proc.status in Procedure.EDITABLE_STATUSES:
        out.append("edit")
    return out


# --- Sérialiseurs -------------------------------------------------------------
class AttachmentSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = ProcedureAttachment
        fields = ["id", "kind", "name", "size", "url"]

    def get_url(self, obj):
        req = self.context.get("request")
        return req.build_absolute_uri(obj.file.url) if req else obj.file.url


class ProcedureEventSerializer(serializers.ModelSerializer):
    actor_id = serializers.IntegerField(source="actor.id", default=None, read_only=True)
    actor_name = serializers.CharField(source="actor.display_name", default="", read_only=True)
    actor_role = serializers.CharField(source="actor.get_role_display", default="", read_only=True)
    action_label = serializers.CharField(source="get_action_display", read_only=True)
    reply_to_excerpt = serializers.SerializerMethodField()

    class Meta:
        model = ProcedureEvent
        fields = ["id", "action", "action_label", "comment", "actor_id", "actor_name", "actor_role", "created_at",
                  "reply_to", "reply_to_excerpt"]

    def get_reply_to_excerpt(self, obj):
        r = obj.reply_to
        if not r:
            return None
        text = r.comment if len(r.comment) <= 90 else r.comment[:87] + "…"
        return {"actor_name": r.actor.display_name if r.actor else "", "label": r.get_action_display(), "comment": text}


class ProcedureListSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    chantier_name = serializers.CharField(source="chantier.name", default="", read_only=True)
    author_name = serializers.CharField(source="author.display_name", read_only=True)
    photos = serializers.SerializerMethodField()
    videos = serializers.SerializerMethodField()

    class Meta:
        model = Procedure
        fields = ["id", "number", "title", "status", "status_label", "chantier", "chantier_name", "author_name",
                  "created_at", "updated_at", "decided_at", "photos", "videos"]
        read_only_fields = ["number", "status", "decided_at"]

    def get_photos(self, obj):
        return sum(1 for a in obj.attachments.all() if a.kind == "PHOTO")

    def get_videos(self, obj):
        return sum(1 for a in obj.attachments.all() if a.kind == "VIDEO")


class ProcedureSerializer(ProcedureListSerializer):
    attachments = AttachmentSerializer(many=True, read_only=True)
    events = ProcedureEventSerializer(many=True, read_only=True)
    allowed_actions = serializers.SerializerMethodField()

    class Meta(ProcedureListSerializer.Meta):
        fields = ProcedureListSerializer.Meta.fields + ["body", "attachments", "events", "allowed_actions"]

    def get_allowed_actions(self, obj):
        req = self.context.get("request")
        return allowed_actions(obj, req.user) if req else []

    def validate_title(self, v):
        if not v.strip():
            raise serializers.ValidationError("Obligatoire.")
        return v.strip()


class ActSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=list(RULES))
    comment = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)
    reply_to = serializers.IntegerField(required=False, allow_null=True, default=None)


# --- Fichiers -----------------------------------------------------------------
def classify(upload):
    ctype = (upload.content_type or "").lower()
    ext = os.path.splitext(upload.name)[1].lower()
    if ctype.startswith("image/"):
        kind, limit = "PHOTO", MAX_PHOTO
    elif ctype in VIDEO_TYPES or ext in (".mp4", ".mov", ".webm", ".3gp", ".mkv"):
        kind, limit = "VIDEO", MAX_VIDEO
    else:
        raise ValidationError({"files": f"« {upload.name} » : seules les photos et vidéos sont acceptées."})
    if upload.size > limit:
        raise ValidationError({"files": f"« {upload.name} » dépasse {limit // (1024 * 1024)} Mo."})
    return kind


def save_files(proc, request):
    remove = [int(x) for x in request.data.getlist("remove_files", []) if str(x).isdigit()] \
        if hasattr(request.data, "getlist") else request.data.get("remove_files", [])
    for att in proc.attachments.filter(id__in=remove):
        att.file.delete(save=False)
        att.delete()
    uploads = request.FILES.getlist("files")
    if proc.attachments.count() + len(uploads) > MAX_FILES:
        raise ValidationError({"files": f"{MAX_FILES} fichiers maximum par procédure."})
    kinds = [classify(f) for f in uploads]  # tout valider avant d'enregistrer
    for f, kind in zip(uploads, kinds):
        ProcedureAttachment.objects.create(procedure=proc, file=f, kind=kind, name=f.name[:200], size=f.size)


# --- Vues -----------------------------------------------------------------------
class ProcedureViewSet(viewsets.ModelViewSet):
    permission_classes = [ProcedurePermission]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    filterset_fields = ["status", "chantier"]
    search_fields = ["number", "title", "body"]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        touch_last_seen(request.user)

    def get_queryset(self):
        qs = Procedure.objects.select_related("author", "chantier").prefetch_related("attachments")
        if self.action != "list":
            qs = qs.prefetch_related("events__actor", "events__reply_to__actor")
        return qs

    def get_serializer_class(self):
        return ProcedureListSerializer if self.action == "list" else ProcedureSerializer

    def create(self, request, *args, **kwargs):
        ser = ProcedureSerializer(data=request.data, context={"request": request})
        ser.is_valid(raise_exception=True)
        with transaction.atomic():
            proc = ser.save(author=request.user)
            save_files(proc, request)
            ProcedureEvent.objects.create(procedure=proc, actor=request.user, action=A.SOUMISE)
        notify(controleurs(), f"Procédure {proc.number} à valider", proc.title, f"/procedures/{proc.id}", "warning")
        return Response(ProcedureSerializer(self.get_queryset().get(pk=proc.pk), context={"request": request}).data,
                        status=201)

    def partial_update(self, request, *args, **kwargs):
        proc = self.get_object()
        if proc.status not in Procedure.EDITABLE_STATUSES:
            raise ValidationError({"status": "Une procédure validée ou refusée ne peut plus être modifiée."})
        ser = ProcedureSerializer(proc, data=request.data, partial=True, context={"request": request})
        ser.is_valid(raise_exception=True)
        with transaction.atomic():
            resubmit = proc.status == S.A_CORRIGER
            proc = ser.save(status=S.EN_ATTENTE)
            save_files(proc, request)
            ProcedureEvent.objects.create(procedure=proc, actor=request.user,
                                          action=A.RESOUMISE if resubmit else A.MODIFIEE)
        verb = "renvoyée après correction" if resubmit else "modifiée"
        notify(controleurs(), f"Procédure {proc.number} {verb}", proc.title, f"/procedures/{proc.id}", "warning")
        return Response(ProcedureSerializer(self.get_queryset().get(pk=proc.pk), context={"request": request}).data)

    def update(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    def act(self, request, pk=None):
        proc = self.get_object()
        data = ActSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        name, comment, reply_to = (data.validated_data[k] for k in ("action", "comment", "reply_to"))
        role, sources, target, event, needs_comment = RULES[name]
        if role == "ctrl" and not request.user.is_controleur:
            raise PermissionDenied("Seule la mission de contrôle peut décider d'une procédure.")
        if proc.status not in sources:
            raise ValidationError({"action": f"Impossible : procédure « {proc.get_status_display().lower()} »."})
        if needs_comment and not comment.strip():
            raise ValidationError({"comment": "Un motif est obligatoire." if name != "message" else "Message vide."})
        parent = None
        if reply_to:
            parent = proc.events.filter(pk=reply_to).first()
            if parent is None:
                raise ValidationError({"reply_to": "Message introuvable sur cette procédure."})

        with transaction.atomic():
            if target:
                proc.status = target
                proc.decided_at = timezone.now()
                proc.save(update_fields=["status", "decided_at", "updated_at"])
            ProcedureEvent.objects.create(procedure=proc, actor=request.user, action=event, comment=comment,
                                          reply_to=parent)

        link = f"/procedures/{proc.id}"
        if name == "message":
            others = controleurs() if request.user.is_responsable else responsables()
            excerpt = comment if len(comment) <= 140 else comment[:137] + "…"
            notify(others.exclude(pk=request.user.pk), f"Procédure {proc.number} : message de {request.user.display_name}",
                   excerpt, link, "info")
        else:
            level = {"validate": "success", "request_correction": "warning", "refuse": "danger"}[name]
            notify(responsables(), f"Procédure {proc.number} : {event.label.lower()}", comment or proc.title, link, level)
        proc = self.get_queryset().get(pk=proc.pk)
        return Response(ProcedureSerializer(proc, context={"request": request}).data)
