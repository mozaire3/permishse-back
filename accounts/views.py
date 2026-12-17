from rest_framework import permissions, viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework_simplejwt.views import TokenObtainPairView

from .middleware import touch_last_seen
from .models import User
from .permissions import IsResponsable
from .serializers import LoginSerializer, UserSerializer


class LoginView(TokenObtainPairView):
    serializer_class = LoginSerializer


@api_view(["GET", "PATCH"])
@permission_classes([permissions.IsAuthenticated])
def me(request):
    touch_last_seen(request.user)
    if request.method == "PATCH":
        allowed = {k: v for k, v in request.data.items() if k in ("first_name", "last_name", "email", "phone", "password")}
        ser = UserSerializer(request.user, data=allowed, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
    return Response(UserSerializer(request.user).data)


class UserViewSet(viewsets.ModelViewSet):
    """Gestion des comptes par le responsable HSE."""

    queryset = User.objects.order_by("last_name", "first_name", "username")
    serializer_class = UserSerializer
    permission_classes = [IsResponsable]
    search_fields = ["username", "first_name", "last_name", "email"]
    filterset_fields = ["role", "is_active"]
    pagination_class = None
