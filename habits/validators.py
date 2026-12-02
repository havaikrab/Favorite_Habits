import re
from datetime import datetime

from rest_framework.exceptions import ValidationError


def is_minute_value(value: object, max_value: int) -> bool:
    """Проверяет, что значение является целым числом (не логическим) в диапазоне от 1 до max_value"""

    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= max_value


def validate_month_minutes_list(minutes_list: list) -> list:
    """Принимает список значений "минута в месяце" и проверяет разницу между значениями.
    Также проверяется разница между последним значением в "текущем месяце" и первым значением в "следующем месяце".
    Разница не может превышать значение 10080, соответствующее продолжительности одной недели"""

    # Типы значений проверяются до поиска повторов, иначе set() падает на неизменяемых элементах, например, списках
    for i in minutes_list:
        if not is_minute_value(i, 44640):
            raise ValidationError("Все значения в списке times_in_month должны быть целыми числами от 1 до 44640")
    if len(minutes_list) != len(set(minutes_list)):
        raise ValidationError("Значения в списке times_in_month не должны повторяться")
    elif len(minutes_list) < 5:
        raise ValidationError("Список times_in_month не может содержать меньше пяти значений")
    sorted_minutes = sorted(minutes_list)
    if sorted_minutes[0] > 5760:
        raise ValidationError("Минимальное значение в списке times_in_month не может быть больше 5760")
    last_steady_value = None
    for j in range(len(sorted_minutes) - 1):
        if sorted_minutes[j + 1] - sorted_minutes[j] > 10080:
            raise ValidationError(
                f"Разница между {sorted_minutes[j]} и {sorted_minutes[j + 1]} превышает значение 10080"
            )
        if sorted_minutes[j + 1] > 40320 and last_steady_value is None:
            last_steady_value = sorted_minutes[j]
    if last_steady_value is None:
        last_steady_value = sorted_minutes[-1]
    if 34560 + sorted_minutes[0] > last_steady_value:
        raise ValidationError(
            f"""При наименьшем значении {sorted_minutes[0]} в списке times_in_month также обязательно
        должно быть указано значение, удовлетворяющее условию {34560 + sorted_minutes[0]} <= required_value <= 40320"""
        )
    return minutes_list


def validate_iso_date_string(value: str) -> None:
    """Проверяет, что строка соответствует формату ISO 8601 с часовым поясом и без миллисекунд.
    Например: 2026-07-18T10:00:00+01:00"""

    pattern = r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d{1,6})?([+-]\d{2}:\d{2}|Z)$"

    error_message = """Некорректный формат ISO-строки. Примеры ожидаемых форматов:
        2026-07-18T10:00:00+01:00,
        2026-07-18 10:00:00.123456-08:00,
        2026-07-18T10:00:00Z"""
    if not re.match(pattern, value):
        raise ValidationError(error_message)
    # Регулярное выражение проверяет только вид строки, но не допускает ли календарь такую дату,
    # например, 2026-13-45T25:61:61Z соответствует шаблону, но не является датой
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ValidationError(error_message)
