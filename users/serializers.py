from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import CustomUser
from .services import complete_registration


class CustomUserRegisterSerializer(serializers.ModelSerializer):
    """Сериализатор данных для регистрации нового пользователя"""

    password = serializers.CharField(write_only=True, min_length=8)
    password_confirm = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        """Параметры сериализатора"""

        model = CustomUser
        fields = (
            "username",
            "email",
            "first_name",
            "last_name",
            "password",
            "password_confirm",
        )

    def validate(self, attrs: dict) -> dict:
        """Проверка совпадения передаваемых значений password и password_confirm
        и соответствия пароля требованиям, заданным в настройках AUTH_PASSWORD_VALIDATORS"""

        if attrs["password"] != attrs["password_confirm"]:
            raise serializers.ValidationError("Пароли не совпадают")
        # Объект пользователя нужен валидатору, чтобы отклонить пароль, похожий на имя или почту
        user_data = {key: value for key, value in attrs.items() if key not in ("password", "password_confirm")}
        try:
            validate_password(attrs["password"], CustomUser(**user_data))
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)})
        return attrs

    def create(self, validated_data: dict) -> CustomUser:
        """Создание объекта пользователя с хешированием пароля"""

        validated_data.pop("password_confirm")
        user = CustomUser(**validated_data)
        user.set_password(validated_data["password"])
        complete_registration(user)
        return user


class CustomUserSerializer(serializers.ModelSerializer):
    """Сериализатор модели пользователя"""

    class Meta:
        """Параметры сериализатора"""

        model = CustomUser
        fields = ("username", "email", "first_name", "last_name")
