import hmac
from typing import Any, Sequence

from django.conf import settings
from django.db.models import QuerySet
from django.utils.decorators import method_decorator
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.generics import CreateAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet

from .models import CustomUser
from .permissions import IsOwner
from .serializers import CustomUserRegisterSerializer, CustomUserSerializer
from .services import tg_message_handler


@method_decorator(
    name="post",
    decorator=extend_schema(
        summary="Регистрация нового пользователя",
        responses={
            201: OpenApiResponse(description="""
{"username": "test_user", "email": "test@user.py", "first_name": "Test", "last_name": "User"}
"""),
            400: OpenApiResponse(description="""
- Не указано одно или несколько обязательных полей:
  "username", "email", "first_name", "last_name", "password", "password_confirm".
- Пароли не совпадают.
- Пароль не соответствует требованиям безопасности: слишком короткий, слишком простой, состоит только из цифр
  или слишком похож на другие данные пользователя.
- Пользователь с таким "username" или "email" уже существует.
"""),
        },
    ),
)
class CustomUserRegisterAPIView(CreateAPIView):
    """Контроллер регистрации нового пользователя"""

    serializer_class = CustomUserRegisterSerializer
    permission_classes = [AllowAny]


@method_decorator(
    name="post",
    decorator=extend_schema(
        summary="Обработчик Telegram-вебхуков",
        description="""
Данный контроллер не предназначен для взаимодействия с пользователем.
На данном этапе разработки, контроллер предназначен для автоматического заполнения поля tg_chat_id
у объекта пользователя. После получения данного идентификатора телеграм-бот начнет отправлять пользователю уведомления
о наступлении запланированных событий.
Если в настройках указан TG_WEBHOOK_SECRET, запрос должен содержать заголовок X-Telegram-Bot-Api-Secret-Token
с тем же значением, иначе будет возвращена ошибка со статус-кодом 403.""",
        request=OpenApiTypes.OBJECT,
        responses={
            200: OpenApiResponse(description='Возвращается "пустой" объект response.'),
            403: OpenApiResponse(description="Неверный секретный токен вебхука."),
        },
    ),
)
class TGChatWebhookAPIView(APIView):
    """Контроллер активации телеграм-чата с пользователем"""

    authentication_classes = []
    permission_classes = []

    def post(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """Получение из тела запроса ID чата с пользователем и сохранение его в БД"""

        secret = settings.TG_WEBHOOK_SECRET
        if secret:
            received = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
            if not hmac.compare_digest(received.encode(), secret.encode()):
                raise PermissionDenied("Неверный секретный токен вебхука")
        tg_message_handler(request.data)
        return Response(status=status.HTTP_200_OK)


@extend_schema_view(
    create=extend_schema(
        summary="Метод не поддерживается",
        description="""
Для создания новой учетной записи используется адрес /users/register/
- Неавторизованный пользователь получит сообщение о необходимости авторизоваться.
- Авторизованному пользователю будет возвращена ошибка со статусом 405 - метод не поддерживается
""",
    ),
    list=extend_schema(
        summary="Отображение собственного аккаунта в виде списка",
        description="""
Необходима авторизация.
Авторизованному пользователю отображается только его собственный аккаунт.
Персональные данные других пользователей недоступны.
""",
    ),
    retrieve=extend_schema(
        summary="Отображение деталей аккаунта",
        description="""
Необходима авторизация.
Авторизованному пользователю отображается вся имеющаяся информация о его собственном аккаунте.
При обращении к аккаунту другого пользователя возвращается ошибка со статус-кодом 404.
""",
    ),
    update=extend_schema(
        summary="Полное обновление аккаунта пользователя",
        description="""
Необходима авторизация и права владельца.
В теле запроса необходимо передать обязательные ключи "username", "email", "first_name" и "last_name"
с соответствующими значениями.
""",
    ),
    partial_update=extend_schema(
        summary="Частичное обновление аккаунта пользователя",
        description="""
Необходима авторизация и права владельца.
В теле запроса нужно указать новые значения для одного или нескольких полей "username", "email", "first_name",
"last_name".""",
    ),
    destroy=extend_schema(
        summary="Удаление аккаунта пользователя со всеми собственными привычками и расписаниями.",
        description="""
Необходима авторизация и права владельца.
Если на приятные привычки пользователя ссылаются привычки других пользователей, возвращается ошибка
со статус-кодом 409, и аккаунт не удаляется.""",
    ),
)
class CustomUserViewSet(ModelViewSet):
    """Вьюсет для модели пользователя"""

    queryset = CustomUser.objects.all()
    serializer_class = CustomUserSerializer
    http_method_names = ["get", "put", "patch", "delete"]

    def get_queryset(self) -> QuerySet:
        """Разрешение для работы только с собственным аккаунтом пользователя,
        персональные данные других пользователей недоступны"""

        return super().get_queryset().filter(pk=self.request.user.pk)

    def get_permissions(self) -> Sequence:
        """Указание необходимых разрешений для соответствующих действий контроллера"""

        if self.action in ["destroy", "update", "partial_update"]:
            self.permission_classes = [IsAuthenticated & IsOwner]
        else:
            self.permission_classes = [IsAuthenticated]
        return super().get_permissions()
