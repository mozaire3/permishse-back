"""Règles métier : transitions de statut et notifications."""
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import Notification, Permit, PermitEvent

S = Permit.Status
A = PermitEvent.Action

# action -> {rôle: statuts de départ autorisés}
#   resp  = responsable HSE · ctrl = mission de contrôle · owner = superviseur du permis
# Circuit « validation préalable » : superviseur → responsable (EN_ATTENTE) → mission de contrôle
# (A_CONTROLER) → VALIDE. Sans mission de contrôle active, la validation du responsable est finale.
ALL = list(S.values)
RULES = {
    "validate": {"resp": [S.EN_ATTENTE], "ctrl": [S.A_CONTROLER]},
    "request_correction": {"resp": [S.EN_ATTENTE, S.TRANSMIS], "ctrl": [S.A_CONTROLER]},
    "observe": {"resp": ALL, "ctrl": ALL},
    "refuse": {"resp": [S.EN_ATTENTE, S.A_CORRIGER, S.TRANSMIS], "ctrl": [S.A_CONTROLER]},
    "suspend": {"resp": [S.VALIDE, S.TRANSMIS], "ctrl": [S.VALIDE, S.TRANSMIS]},
    "resume": {"resp": [S.SUSPENDU], "ctrl": [S.SUSPENDU]},
    "close": {"resp": [S.VALIDE, S.TRANSMIS, S.TERMINE, S.SUSPENDU]},
    "finish": {"owner": [S.VALIDE, S.TRANSMIS]},
    # Échange de messages sur le permis (répondre à une observation…), sans changer le statut
    "message": {"owner": ALL, "resp": ALL, "ctrl": ALL},
}
TARGET = {
    "request_correction": S.A_CORRIGER, "refuse": S.REFUSE, "suspend": S.SUSPENDU,
    "close": S.CLOTURE, "finish": S.TERMINE,
}
NEEDS_COMMENT = {"request_correction", "observe", "refuse", "suspend", "message"}

ACTION_EVENT = {
    "validate": A.VALIDE, "request_correction": A.CORRECTION, "observe": A.OBSERVATION,
    "refuse": A.REFUSE, "suspend": A.SUSPENDU, "resume": A.REPRIS, "close": A.CLOTURE,
    "finish": A.TERMINE, "message": A.MESSAGE,
}

LEVEL = {
    "validate": "success", "request_correction": "warning", "observe": "info",
    "refuse": "danger", "suspend": "danger", "resume": "success", "close": "info", "finish": "info", "message": "info",
}


def tenant_users():
    """Comptes de l'entreprise dont le schéma est actif."""
    return get_user_model().objects.filter(organization__schema_name=connection.schema_name, is_active=True)


def responsables():
    return tenant_users().filter(role=get_user_model().Role.RESPONSABLE)


def controleurs():
    return tenant_users().filter(role=get_user_model().Role.CONTROLEUR)


def user_roles(user, permit):
    roles = set()
    if user.is_responsable:
        roles.add("resp")
    if user.is_controleur:
        roles.add("ctrl")
    if permit.supervisor_id == user.id or user.is_responsable:
        roles.add("owner")
    return roles


def allowed_actions(permit, user):
    """Actions que cet utilisateur peut faire sur ce permis maintenant (utilisé par l'interface)."""
    roles = user_roles(user, permit)
    return [a for a, by_role in RULES.items() if any(permit.status in by_role.get(r, []) for r in roles)]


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


def notify_discussion(permit, author, text):
    """Prévient les autres intervenants du permis d'un nouveau message."""
    people = {permit.supervisor_id: permit.supervisor}
    people.update({u.id: u for u in responsables()})
    reached_control = permit.status == S.A_CONTROLER or permit.events.filter(action=A.VALIDE_RESP).exists()
    if reached_control:
        people.update({u.id: u for u in controleurs()})
    people.pop(author.id, None)
    excerpt = text if len(text) <= 140 else text[:137] + "…"
    notify(people.values(), f"Permis {permit.number} : message de {author.display_name}", excerpt,
           f"/permis/{permit.id}", "info")


@transaction.atomic
def apply_action(permit, user, action, comment="", reply_to=None, closure=None):
    if action not in RULES:
        raise ValidationError({"action": "Action inconnue."})
    roles = user_roles(user, permit) & set(RULES[action])
    if not roles:
        raise PermissionDenied("Vous ne pouvez pas faire cette action sur ce permis.")
    acting = next((r for r in ("ctrl", "resp", "owner") if r in roles and permit.status in RULES[action][r]), None)
    if acting is None:
        raise ValidationError({"action": f"Impossible depuis le statut « {permit.get_status_display()} »."})
    if action in NEEDS_COMMENT and not comment.strip():
        raise ValidationError({"comment": "Un motif est obligatoire."})

    event = ACTION_EVENT[action]
    target = TARGET.get(action)
    if action == "validate":
        if acting == "resp" and controleurs().exists():
            target, event = S.A_CONTROLER, A.VALIDE_RESP  # visa final par la mission de contrôle
        else:
            target = S.VALIDE
    elif action == "resume":
        target = S.TRANSMIS if permit.activity.circuit == "INFORMATION" else S.VALIDE

    if closure and action in ("finish", "close"):
        # Fin des travaux et clôture : vérifications de la section « Fermeture » du permis
        permit.form_data = {**(permit.form_data or {}), "closure": {**(permit.form_data or {}).get("closure", {}),
                                                                    **closure}}
        permit.save(update_fields=["form_data", "updated_at"])

    if target:
        permit.status = target
        now = timezone.now()
        if action in ("validate", "refuse", "request_correction"):
            permit.decided_at = now
        if target == S.CLOTURE:
            permit.closed_at = now
        permit.save(update_fields=["status", "decided_at", "closed_at", "updated_at"])

    parent = None
    if reply_to:
        parent = permit.events.filter(pk=reply_to).first()
        if parent is None:
            raise ValidationError({"reply_to": "Message introuvable sur ce permis."})
    PermitEvent.objects.create(permit=permit, actor=user, action=event, comment=comment, reply_to=parent)

    if action == "message":
        notify_discussion(permit, user, comment)
        return permit

    label = dict(A.choices)[event].lower()
    link = f"/permis/{permit.id}"
    title = f"Permis {permit.number} : {label}"
    where = f"{permit.activity} · {permit.site}"
    if event == A.VALIDE_RESP:
        notify([permit.supervisor], title, "En attente du visa de la mission de contrôle.", link, "info")
        notify(controleurs(), f"Permis {permit.number} à contrôler",
               f"{where} · validé par {user.display_name}", link, "warning")
    elif acting == "ctrl":
        by = f"Mission de contrôle ({user.display_name})"
        notify([permit.supervisor], title, comment or by, link, LEVEL[action])
        notify(responsables(), title, f"{by} — {comment}" if comment else by, link, LEVEL[action])
    elif acting == "resp":
        notify([permit.supervisor], title, comment, link, LEVEL[action])
    else:
        notify(responsables(), title, where, link, LEVEL[action])
        if action == "finish":
            notify(controleurs(), title, where, link, LEVEL[action])
    return permit
