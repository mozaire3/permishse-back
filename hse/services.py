"""Règles métier : transitions de statut et notifications."""
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import Notification, Permit, PermitEvent

S = Permit.Status
A = PermitEvent.Action

# action -> (rôle, statuts de départ autorisés, statut d'arrivée, motif obligatoire)
TRANSITIONS = {
    "validate": ("resp", [S.EN_ATTENTE], S.VALIDE, False),
    "request_correction": ("resp", [S.EN_ATTENTE, S.TRANSMIS], S.A_CORRIGER, True),
    "observe": ("resp", list(S.values), None, True),
    "refuse": ("resp", [S.EN_ATTENTE, S.A_CORRIGER, S.TRANSMIS], S.REFUSE, True),
    "suspend": ("resp", [S.VALIDE, S.TRANSMIS], S.SUSPENDU, True),
    "resume": ("resp", [S.SUSPENDU], None, False),  # retour au statut actif précédent
    "close": ("resp", [S.VALIDE, S.TRANSMIS, S.TERMINE, S.SUSPENDU], S.CLOTURE, False),
    "finish": ("owner", [S.VALIDE, S.TRANSMIS], S.TERMINE, False),
}

ACTION_EVENT = {
    "validate": A.VALIDE, "request_correction": A.CORRECTION, "observe": A.OBSERVATION,
    "refuse": A.REFUSE, "suspend": A.SUSPENDU, "resume": A.REPRIS, "close": A.CLOTURE,
    "finish": A.TERMINE,
}

LEVEL = {
    "validate": "success", "request_correction": "warning", "observe": "info",
    "refuse": "danger", "suspend": "danger", "resume": "success", "close": "info", "finish": "info",
}


def tenant_users():
    """Comptes de l'entreprise dont le schéma est actif."""
    return get_user_model().objects.filter(organization__schema_name=connection.schema_name, is_active=True)


def responsables():
    return tenant_users().filter(role=get_user_model().Role.RESPONSABLE)


def notify(users, title, body="", link="", level="info"):
    Notification.objects.bulk_create(
        [Notification(recipient=u, title=title, body=body, link=link, level=level) for u in users]
    )


def initial_status(permit):
    if permit.activity.circuit == permit.activity.Circuit.INFORMATION:
        return S.TRANSMIS
    return S.EN_ATTENTE


def on_submitted(permit, resubmitted=False, event=None, comment=""):
    PermitEvent.objects.create(
        permit=permit, actor=permit.supervisor, comment=comment,
        action=event or (A.RESOUMIS if resubmitted else A.SOUMIS),
    )
    alerts = []
    if permit.failed_checks:
        alerts.append(f"{len(permit.failed_checks)} contrôle(s) « Non »")
    if permit.gas_alerts:
        alerts.append("atmosphère hors limite")
    if permit.risk_level == "CRITIQUE":
        alerts.append("risque critique")
    body = f"{permit.activity} · {permit.site} · {permit.supervisor.display_name}"
    if alerts:
        body += " — ⚠ " + ", ".join(alerts)
    verb = {A.MODIFIE: "modifié"}.get(event, "renvoyé" if resubmitted else "soumis")
    notify(
        responsables(), f"Permis {permit.number} {verb}", body, f"/permis/{permit.id}",
        "danger" if alerts else "info",
    )


@transaction.atomic
def apply_action(permit, user, action, comment=""):
    if action not in TRANSITIONS:
        raise ValidationError({"action": "Action inconnue."})
    role, sources, target, needs_comment = TRANSITIONS[action]

    if role == "resp" and not user.is_responsable:
        raise PermissionDenied("Seul le responsable HSE peut faire cette action.")
    if role == "owner" and permit.supervisor_id != user.id and not user.is_responsable:
        raise PermissionDenied("Seul le superviseur du permis peut faire cette action.")
    if permit.status not in sources:
        raise ValidationError({"action": f"Impossible depuis le statut « {permit.get_status_display()} »."})
    if needs_comment and not comment.strip():
        raise ValidationError({"comment": "Un motif est obligatoire."})

    if action == "resume":
        target = S.TRANSMIS if permit.activity.circuit == "INFORMATION" else S.VALIDE

    if target:
        permit.status = target
        now = timezone.now()
        if action in ("validate", "refuse", "request_correction"):
            permit.decided_at = now
        if target == S.CLOTURE:
            permit.closed_at = now
        permit.save(update_fields=["status", "decided_at", "closed_at", "updated_at"])

    PermitEvent.objects.create(permit=permit, actor=user, action=ACTION_EVENT[action], comment=comment)

    label = dict(A.choices)[ACTION_EVENT[action]]
    link = f"/permis/{permit.id}"
    if role == "resp":
        notify([permit.supervisor], f"Permis {permit.number} : {label.lower()}", comment, link, LEVEL[action])
    else:
        notify(responsables(), f"Permis {permit.number} : {label.lower()}",
               f"{permit.activity} · {permit.site}", link, LEVEL[action])
    return permit
