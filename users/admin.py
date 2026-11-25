from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm

from .models import CustomUser


class CustomUserCreationForm(AdminUserCreationForm):
    """Форма создания пользователя в админ-панели: пароль принимается дважды и сохраняется в виде хеша"""

    class Meta(AdminUserCreationForm.Meta):
        """Параметры формы"""

        model = CustomUser
        fields = ("username", "email", "first_name", "last_name")


class CustomUserChangeForm(UserChangeForm):
    """Форма изменения пользователя в админ-панели: хеш пароля отображается только для чтения"""

    class Meta(UserChangeForm.Meta):
        """Параметры формы"""

        model = CustomUser


@admin.register(CustomUser)
class CustomUserAdmin(UserAdmin):
    """Класс представления модели пользователя в админ-панели Django.
    Наследуется от UserAdmin, который обеспечивает хеширование паролей и отдельную форму их смены,
    обычная ModelAdmin сохраняла бы введенный пароль в базе данных без шифрования."""

    form = CustomUserChangeForm
    add_form = CustomUserCreationForm
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "username",
                    "email",
                    "first_name",
                    "last_name",
                    "usable_password",
                    "password1",
                    "password2",
                ),
            },
        ),
    )
    fieldsets = (*(UserAdmin.fieldsets or ()), ("Telegram", {"fields": ("tg_chat_id", "tg_secret")}))
    # Эти значения формирует само приложение (ключ - при регистрации, ID чата - при подключении к боту)
    readonly_fields = ("tg_chat_id", "tg_secret")
    list_display = ("email", "username", "first_name", "last_name", "tg_chat_id", "tg_secret")
    search_fields = ("email", "username", "first_name", "last_name", "tg_secret")
    ordering = ("email",)
