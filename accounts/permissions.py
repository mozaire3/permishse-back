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


class IsContributor(BasePermission):
    """Superviseur ou responsable : un lecteur ne voit aucune donnée."""

    message = "Votre compte n'a pas accès aux données."

    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and (u.is_responsable or u.role == "SUPERVISEUR"))
