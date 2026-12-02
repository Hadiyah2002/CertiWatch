from django.contrib.auth import password_validation
from rest_framework import serializers

from .models import User


def clean_unique_email(value, instance=None):
    """Trim + lowercase, and reject an email already used by another user
    (case-insensitive)."""
    email = (value or '').strip().lower()
    existing = User.objects.filter(email__iexact=email)
    if instance is not None:
        existing = existing.exclude(pk=instance.pk)
    if existing.exists():
        raise serializers.ValidationError('A user with this email address already exists.')
    return email


class UserSerializer(serializers.ModelSerializer):
    """Lightweight representation used for the logged-in profile and for
    'renewed_by' on a RenewalRecord."""

    email = serializers.EmailField(max_length=254)

    class Meta:
        model = User
        fields = ['id', 'name', 'email', 'is_active', 'date_joined']
        read_only_fields = ['id', 'is_active', 'date_joined']

    def validate_email(self, value):
        return clean_unique_email(value, self.instance)


class UserCreateSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(write_only=True)

    class Meta:
        model = User
        fields = ['id', 'name', 'email', 'password']

    def validate_email(self, value):
        return clean_unique_email(value)

    def validate_password(self, value):
        password_validation.validate_password(value)
        return value

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)


class ChangePasswordSerializer(serializers.Serializer):
    """Used only for a user changing their OWN password on the Profile
    page — requires the current password as proof of identity, separate
    from Manage Users (which can't set/reset another person's password)."""

    current_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True)
    confirm_password = serializers.CharField(write_only=True)

    def validate_current_password(self, value):
        user = self.context['request'].user
        if not user.check_password(value):
            raise serializers.ValidationError('Current password is incorrect.')
        return value

    def validate_new_password(self, value):
        password_validation.validate_password(value, user=self.context['request'].user)
        return value

    def validate(self, attrs):
        if attrs['new_password'] != attrs['confirm_password']:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})
        return attrs
