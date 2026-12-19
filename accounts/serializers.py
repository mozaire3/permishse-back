from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .models import User


class UserSerializer(serializers.ModelSerializer):
    display_name = serializers.CharField(read_only=True)
    is_responsable = serializers.BooleanField(read_only=True)
    is_controleur = serializers.BooleanField(read_only=True)
    can_oversee = serializers.BooleanField(read_only=True)
    role_label = serializers.CharField(source="get_role_display", read_only=True)
    organization_name = serializers.CharField(source="organization.name", read_only=True, default="")
    password = serializers.CharField(write_only=True, required=False, min_length=8)

    class Meta:
        model = User
        fields = [
            "id", "username", "first_name", "last_name", "email", "phone", "role",
            "is_active", "display_name", "is_responsable", "is_controleur", "can_oversee", "role_label", "last_seen", "organization_name", "password",
        ]
        read_only_fields = ["last_seen"]

    def create(self, validated_data):
        password = validated_data.pop("password", None)
        user = User(**validated_data)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save()
        return user

    def update(self, instance, validated_data):
        password = validated_data.pop("password", None)
        user = super().update(instance, validated_data)
        if password:
            user.set_password(password)
            user.save()
        return user


class LoginSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        data = super().validate(attrs)
        org = self.user.organization
        if org is None or not org.is_active:
            raise serializers.ValidationError(
                {"detail": "Ce compte n'est rattaché à aucune entreprise active."})
        data["user"] = UserSerializer(self.user).data
        return data


class SignupSerializer(serializers.Serializer):
    organization = serializers.CharField(max_length=150)
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    password = serializers.CharField(min_length=8, write_only=True)

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("Un compte existe déjà avec cette adresse.")
        return value
