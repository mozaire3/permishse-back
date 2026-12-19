from django.db import transaction
from django_tenants.utils import schema_context
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

from hse.reference import load_reference_data
from tenants.models import Organization

from .middleware import touch_last_seen
from .models import User
from .permissions import IsResponsable, IsResponsableOrOverseerRead
from .serializers import LoginSerializer, SignupSerializer, UserSerializer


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


class SignupThrottle(AnonRateThrottle):
    rate = "10/hour"


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
@throttle_classes([SignupThrottle])
def signup(request):
    """Crée une entreprise (avec son schéma PostgreSQL) et son premier responsable HSE."""
    ser = SignupSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    d = ser.validated_data
    with transaction.atomic():
        org = Organization(name=d["organization"].strip(),
                           schema_name=Organization.make_schema_name(d["organization"]))
        org.save()  # crée et migre le schéma
        with schema_context(org.schema_name):
            load_reference_data()
        user = User(username=d["email"], email=d["email"], first_name=d["first_name"].strip(),
                    last_name=d["last_name"].strip(), role=User.Role.RESPONSABLE, organization=org)
        user.set_password(d["password"])
        user.save()
    refresh = RefreshToken.for_user(user)
    return Response({"access": str(refresh.access_token), "refresh": str(refresh),
                     "user": UserSerializer(user).data}, status=status.HTTP_201_CREATED)


class UserViewSet(viewsets.ModelViewSet):
    """Gestion des comptes de l'entreprise par le responsable HSE."""

    queryset = User.objects.none()
    serializer_class = UserSerializer
    permission_classes = [IsResponsableOrOverseerRead]
    search_fields = ["username", "first_name", "last_name", "email"]
    filterset_fields = ["role", "is_active"]
    pagination_class = None

    def get_queryset(self):
        return User.objects.filter(organization=self.request.user.organization).order_by(
            "last_name", "first_name", "username")

    def perform_create(self, serializer):
        serializer.save(organization=self.request.user.organization)
