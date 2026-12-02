from typing import Any

from django.db.models import RestrictedError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler


def custom_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """Обработчик исключений DRF. Запрет удаления объекта, на который ссылаются другие объекты
    (приятная привычка, указанная в качестве связанной), возвращается пользователю как конфликт, а не как ошибка
    сервера. Остальные исключения обрабатываются стандартным образом."""

    if isinstance(exc, RestrictedError):
        return Response(
            {"detail": "Удаление невозможно: приятная привычка указана в качестве связанной у других привычек."},
            status=status.HTTP_409_CONFLICT,
        )
    return exception_handler(exc, context)
