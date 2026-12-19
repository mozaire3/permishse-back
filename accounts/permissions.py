from rest_framework.permissions import SAFE_METHODS, BasePermission


class IsResponsable(BasePermission):
    message = "Réservé au responsable HSE."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_responsable)


class IsResponsableOrReadOnly(BasePermission):
    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        return request.method in SAFE_METHODS or request.user.is_responsable


class CanOversee(BasePermission):
    """Responsable HSE ou mission de contrôle."""

    message = "Réservé au responsable HSE et à la mission de contrôle."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.can_oversee)


class IsResponsableOrOverseerRead(BasePermission):
    """Lecture : responsable ou mission de contrôle. Écriture : responsable seulement."""

    def has_permission(self, request, view):
        u = request.user
        if not (u and u.is_authenticated):
            return False
        return u.is_responsable or (request.method in SAFE_METHODS and u.can_oversee)


class IsContributor(BasePermission):
    """Superviseur, responsable ou mission de contrôle : un lecteur ne voit aucune donnée."""

    message = "Votre compte n'a pas accès aux données."

    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and (u.can_oversee or u.role == "SUPERVISEUR"))
