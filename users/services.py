import hashlib
import logging
import secrets
from typing import Any

import requests
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist
from django.core.mail import send_mail

from config.settings import (
    EMAIL_HOST_USER,
    TG_BOT_ACCESS,
    TG_BOT_LINK_HEAD,
    TG_WEBHOOK_SECRET,
    WEBHOOK_PATH,
)
from users.models import CustomUser

logger = logging.getLogger(__name__)

GREETING = "Привет! Я твой бот-помощник, буду напоминать тебе о твоих привычках."

# Ключ кеша, по которому запоминается, что адрес вебхука уже передан в API Telegram, и срок хранения в секундах
WEBHOOK_FLAG_KEY = "tg_webhook_is_set"
WEBHOOK_FLAG_TTL = 3600

TG_API_TIMEOUT = 10


def hide_tg_token(text: str) -> str:
    """Скрывает ключ доступа бота в тексте, например, в сообщении об ошибке, содержащем url запроса"""

    if TG_BOT_ACCESS:
        return text.replace(TG_BOT_ACCESS, "_key_was_hidden_see_env_file")
    return text


def set_tg_webhook() -> None:
    """Передает в API телеграма адрес и секретный токен для взаимодействия с приложением.
    После успешной передачи факт запоминается в кеше, и пока не истек срок хранения или не изменились
    параметры вебхука, повторные запросы к API телеграма не выполняются."""

    signature = hashlib.sha256(f"{WEBHOOK_PATH}\n{TG_WEBHOOK_SECRET}".encode()).hexdigest()
    if cache.get(WEBHOOK_FLAG_KEY) == signature:
        return
    url = f"https://api.telegram.org/bot{TG_BOT_ACCESS}/setWebhook"
    payload = {"url": WEBHOOK_PATH}
    if TG_WEBHOOK_SECRET:
        payload["secret_token"] = TG_WEBHOOK_SECRET
    try:
        response = requests.post(url, json=payload, timeout=TG_API_TIMEOUT)
    except Exception as exc:
        log_msg = hide_tg_token(str(exc))
        logger.error("Ошибка при попытке передать в API Telegram адрес для обратной связи: %s.", log_msg)
        return
    if response.ok:
        cache.set(WEBHOOK_FLAG_KEY, signature, WEBHOOK_FLAG_TTL)
        logger.info("Адрес для обратной связи передан в API Telegram")
    else:
        logger.error("API Telegram не принял адрес для обратной связи, статус ответа: %s", response.status_code)


def send_tg_bot_link(user: CustomUser, secret: str) -> None:
    """Отправляет зарегистрировавшемуся пользователю ссылку на телеграм-бота приложения"""

    user_link = TG_BOT_LINK_HEAD + f"?start={secret}"
    try:
        send_mail(
            subject="Регистрация в Favorite Habits.",
            message=f"""
Привет, {user.username}, добро пожаловать в Favorite Habits!
Чтобы наш телеграм-бот мог напоминать тебе о твоих любимый привычках,
перейди по ссылке ниже и отправь "/start"
{user_link}
""",
            from_email=EMAIL_HOST_USER,
            recipient_list=[user.email],
            fail_silently=False,
        )
    except Exception as exc:
        logger.error("Ошибка при обращении к SMTP-серверу: %r.", exc)


def send_telegram_message(chat_id: int, message: str) -> None:
    """Отправляет сообщение пользователю в Telegram"""

    url = f"https://api.telegram.org/bot{TG_BOT_ACCESS}/sendMessage"
    payload = {"chat_id": chat_id, "text": message}
    try:
        requests.post(url, json=payload, timeout=TG_API_TIMEOUT)  # type: ignore
    except Exception as exc:
        # Текст исключения requests может содержать url запроса, а значит и ключ доступа бота
        logger.error("Ошибка при отправке сообщения через api.telegram: %s.", hide_tg_token(repr(exc)))


def complete_registration(user: CustomUser) -> None:
    """Сохраняет в БД секретный ключ для идентификации телеграмм-аккаунта пользователя
    и отправляет зарегистрировавшемуся пользователю ссылку на подключение к телеграм-боту"""

    user_secret = secrets.token_urlsafe(12)
    send_tg_bot_link(user, user_secret)
    user.tg_secret = user_secret
    user.save()


def try_add_telegram_chat_id(chat_id: int, message: str) -> None:
    """Совершает попытку добавить объекту пользователя идентификатор телеграм-чата"""

    secret_key = message.replace("/start ", "")
    if len(secret_key) == 16:
        try:
            user = CustomUser.objects.get(tg_secret=secret_key)
        except ObjectDoesNotExist:
            logger.error("Пользователь не найден по секретному ключу")
            respond = "Аккаунт Favorite Habits не обнаружен"
        else:
            if user.tg_chat_id is None:
                user.tg_chat_id = chat_id
                user.save()
            respond = GREETING
        send_telegram_message(chat_id, respond)


def tg_message_handler(data: Any) -> None:
    """Обрабатывает телеграм-сообщения от пользователя.
    Данные приходят извне, поэтому их структура не предполагается заранее: все, что не является
    текстовым сообщением в чате (стикеры, фото, правки сообщений и т.п.), молча игнорируется."""

    if not isinstance(data, dict):
        return
    message = data.get("message")
    if not isinstance(message, dict):
        return
    chat = message.get("chat")
    chat_id = chat.get("id") if isinstance(chat, dict) else None
    text = message.get("text")
    if not isinstance(chat_id, int) or not isinstance(text, str):
        return
    if text.startswith("/start "):
        try_add_telegram_chat_id(chat_id, text)
    elif text == "/start":
        send_telegram_message(chat_id, GREETING)
