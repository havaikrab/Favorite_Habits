import calendar
import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import cache

from habits.models import Habit, Schedule

logger = logging.getLogger(__name__)


def get_next_with_constant_interval(start_at: str, interval: int, after: float | None = None) -> int:
    """Определяет метку времени наступления следующего события для "constant_interval"-расписания.
    Если задан параметр after (метка времени), следующее событие ищется строго после него, иначе - после текущего
    момента"""

    after_stamp = datetime.now().timestamp() if after is None else after
    start_stamp = datetime.fromisoformat(start_at).timestamp()
    if start_stamp <= after_stamp:
        intervals_count = (after_stamp - start_stamp) // (interval * 60) + 1
        start_stamp += intervals_count * interval * 60
    return int(start_stamp)


def get_next_with_times_in_week(start_at: str, times_in_week: list[int], after: float | None = None) -> int:
    """Определяет метку времени наступления следующего события для "times_in_week"-расписания.
    Если задан параметр after (метка времени), следующее событие ищется строго после него, иначе - после текущего
    момента"""

    after_stamp = datetime.now().timestamp() if after is None else after
    start_obj = datetime.fromisoformat(start_at)
    monday = start_obj - timedelta(days=start_obj.weekday())
    monday = monday.replace(hour=0, minute=0, second=0, microsecond=0)
    start_stamp = monday.timestamp()
    seconds_delta = after_stamp - start_stamp
    if seconds_delta > 604800:
        intervals_count = seconds_delta // 604800
        seconds_to_add = intervals_count * 604800
        start_stamp += seconds_to_add
    for minute in sorted(times_in_week):
        event_stamp = start_stamp + minute * 60
        # События не могут наступать раньше начала отсчета (start_at), даже если оно приходится на середину недели
        if event_stamp > after_stamp and event_stamp >= start_obj.timestamp():
            return int(event_stamp)
    return int(min(times_in_week) * 60 + start_stamp + 604800)


def get_next_with_times_in_month(start_at: str, times_in_month: list[int], after: float | None = None) -> int:
    """Определяет метку времени наступления следующего события для "times_in_month"-расписания.
    Если задан параметр after (метка времени), следующее событие ищется строго после него, иначе - после текущего
    момента"""

    start_obj = datetime.fromisoformat(start_at)
    base_stamp = start_obj.timestamp()
    after_stamp = datetime.now().timestamp() if after is None else after
    now_obj = datetime.fromtimestamp(after_stamp, tz=start_obj.tzinfo)
    if start_obj < now_obj:
        start_month = now_obj.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        start_month = start_obj.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    start_month_stamp = start_month.timestamp()
    days = calendar.monthrange(start_month.year, start_month.month)[1]
    end_month_stamp = days * 24 * 60 * 60 + start_month_stamp
    for minute in sorted(times_in_month):
        if max(base_stamp, after_stamp) < start_month_stamp + minute * 60 < end_month_stamp:
            return int(start_month_stamp + minute * 60)
    return int(end_month_stamp + min(times_in_month) * 60)


def set_next_event(schedule: Schedule, after: float | None = None) -> Schedule:
    """Обновляет значение поля next_event у объектов модели Schedule !!!без сохранения в базе данных!!!
    Новое событие ищется строго после метки времени after, а если она не указана - после текущего момента"""

    if schedule.type == "constant_interval":
        next_event = get_next_with_constant_interval(schedule.start_at, schedule.constant_interval, after)
    elif schedule.type == "times_in_week":
        next_event = get_next_with_times_in_week(schedule.start_at, schedule.times_in_week, after)
    elif schedule.type == "times_in_month":
        next_event = get_next_with_times_in_month(schedule.start_at, schedule.times_in_month, after)
    else:
        logger.critical("Schedule pk=%d: содержит недопустимое значение поля type", schedule.pk)
        raise ValueError("Некорректное значение в базе данных")
    schedule.next_event = next_event
    return schedule


def create_message(habit: Habit) -> str:
    """Формирует текст сообщения для отправки пользователю в telegram-чат"""

    if habit.is_pleasant:
        message = f'Время порадовать себя! Отправься в "{habit.place}" и сделай "{habit.action}"!'
    else:
        message = f'Пора отправиться в "{habit.place}" и сделать "{habit.action}"!'
        if habit.reward:
            message += f' Не забудь про награду "{habit.reward}"!'
        else:
            # Ограничение в БД гарантирует, что у полезной привычки есть вознаграждение или связанная привычка
            related = habit.related_habit
            if hasattr(related, "schedule"):
                message += f' Я напомню тебе, когда придет время для "{related.action}".'
            else:
                message += f' Не забудь порадовать себя, сделав "{related.action}".'
    return message


def process_schedule(
    schedule: Schedule, now_stamp: float, upper_stamp: float, pending: dict[int, dict[int, list[str]]]
) -> None:
    """Обрабатывает один объект расписания: если событие наступит до upper_stamp, добавляет сообщение в pending
    (метка времени события -> {chat_id: [сообщения]}) и сдвигает next_event на следующее событие.
    Если событие давно пропущено, next_event пересчитывается от текущего момента.
    Изменяет объект schedule !!!без сохранения в базе данных!!!"""

    if schedule.next_event < now_stamp - 60:
        expired_date = datetime.isoformat(datetime.fromtimestamp(schedule.next_event))
        set_next_event(schedule)
        next_date = datetime.isoformat(datetime.fromtimestamp(schedule.next_event))
        logger.warning(
            "Schedule pk=%d: пропущено событие %s, следующее событие %s", schedule.pk, expired_date, next_date
        )
    if schedule.next_event < upper_stamp:
        event_stamp = schedule.next_event
        chat_id = schedule.habit.owner.tg_chat_id
        message = None
        if event_stamp >= now_stamp and isinstance(chat_id, int):
            message = create_message(schedule.habit)
        # Следующее событие ищется строго после текущего, поэтому ожидание его наступления не требуется
        set_next_event(schedule, after=event_stamp)
        if message is not None:
            pending.setdefault(event_stamp, {}).setdefault(chat_id, []).append(message)


def prepare_events() -> None:
    """Извлекает из базы данных объекты расписания,
    связанные привычки которых должны быть выполнены в ближайшую минуту.
    Сохраняет в кеше набор сообщений для рассылки пользователям через telegram.
    Ошибка при обработке одного расписания не влияет на обработку остальных."""

    now_stamp = datetime.now().timestamp()
    upper_stamp = now_stamp + settings.CELERY_TASK_TIME_LIMIT
    queryset = Schedule.objects.filter(next_event__lt=upper_stamp).select_related(
        "habit__owner", "habit__related_habit__schedule"
    )
    pending: dict[int, dict[int, list[str]]] = {}
    processed = []
    for schedule in queryset:
        try:
            process_schedule(schedule, now_stamp, upper_stamp, pending)
        except Exception:
            logger.exception("Schedule pk=%s: не удалось обработать расписание, оно будет пропущено", schedule.pk)
        else:
            processed.append(schedule)
    for event_stamp, new_messages in pending.items():
        key = f"messages_at_{event_stamp}"
        messages = cache.get(key)
        if not isinstance(messages, dict):
            messages = {}
        for chat_id, texts in new_messages.items():
            chat_messages = messages.setdefault(chat_id, [])
            for text in texts:
                # Одно и то же событие может быть поставлено в очередь повторно (например, при сбое записи в БД
                # или пересекающихся запусках задачи), поэтому уже имеющийся текст повторно не добавляется.
                # Побочный эффект: две разные привычки с совпадающим текстом (одинаковые место, действие и
                # вознаграждение), запланированные на одну секунду, дают пользователю одно сообщение
                if text not in chat_messages:
                    chat_messages.append(text)
        cache.set(key, messages, settings.CELERY_TASK_TIME_LIMIT + 10)
    if processed:
        Schedule.objects.bulk_update(processed, ["next_event"])
