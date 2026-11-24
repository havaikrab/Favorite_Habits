from time import time

from celery import shared_task
from django.core.cache import cache

from config.settings import USE_TELEGRAM_INTEGRATION
from users.services import send_telegram_message, set_tg_webhook

from .services import prepare_events

# Сколько секунд назад могло быть запланировано сообщение, которое еще можно отправить,
# если задача отправки запустилась с опозданием
LATE_SENDING_TOLERANCE = 5


@shared_task
def scheduled_prepare_events() -> None:
    """Задача по расписанию. Ежеминутно формирует в кеше структуру данных для оповещения пользователей
    о наступлении запланированного события. Передача адреса вебхука в API телеграма выполняется после подготовки
    событий, чтобы возможные задержки или сбои этого запроса не влияли на оповещения пользователей."""

    prepare_events()
    if USE_TELEGRAM_INTEGRATION:
        set_tg_webhook()


@shared_task
def execute_tg_messages_sending() -> None:
    """Задача по расписанию. Выполняет отправку сообщений пользователям через API-telegram.
    Обрабатываются сообщения, запланированные на текущую секунду и на несколько предыдущих, поэтому
    задержка запуска задачи не приводит к потере сообщений. Забранный из кеша набор сообщений удаляется,
    что исключает повторную отправку при пересекающихся запусках."""

    if USE_TELEGRAM_INTEGRATION:
        now_stamp = int(time())
        keys = [f"messages_at_{stamp}" for stamp in range(now_stamp - LATE_SENDING_TOLERANCE, now_stamp + 1)]
        for key, messages in cache.get_many(keys).items():
            # Удалить ключ удается только одному из параллельно работающих исполнителей
            if not isinstance(messages, dict) or not cache.delete(key):
                continue
            for chat_id, texts in messages.items():
                for text in texts:
                    send_telegram_message(chat_id, text)
