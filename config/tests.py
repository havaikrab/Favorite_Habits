import os
import subprocess
import sys
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase
from dotenv import dotenv_values

from .celery import app as celery_app
from .settings import BASE_DIR, env, env_list


class EnvTestCase(SimpleTestCase):
    """Группа тестов для функции чтения значений из переменных окружения"""

    def test_empty_value_means_default(self) -> None:
        """Тест того, что пустое, состоящее из пробелов или незаданное значение заменяется значением по умолчанию"""

        with mock.patch.dict(os.environ, {"SOME_VALUE": "", "SPACES_VALUE": "   "}):
            os.environ.pop("MISSING_VALUE", None)
            self.assertEqual(env("SOME_VALUE", "default"), "default")
            self.assertEqual(env("SPACES_VALUE", "default"), "default")
            self.assertEqual(env("MISSING_VALUE", "default"), "default")
            self.assertEqual(env("SOME_VALUE", 63), "63")
            self.assertEqual(int(env("SOME_VALUE", 63)), 63)

    def test_value_is_returned_as_is(self) -> None:
        """Тест того, что заданное значение возвращается без изменений, кроме пробелов по краям"""

        with mock.patch.dict(os.environ, {"SOME_VALUE": " 120 "}):
            self.assertEqual(env("SOME_VALUE", 63), "120")


class EnvTemplateTestCase(SimpleTestCase):
    """Тест файла-шаблона .env_template"""

    def test_settings_load_with_unfilled_template(self) -> None:
        """Тест того, что настройки загружаются, если в окружении все переменные из шаблона пусты
        (файл скопирован как есть), и принимают значения по умолчанию"""

        template = dotenv_values(BASE_DIR / ".env_template")
        self.assertIn("CELERY_TASK_TIME_LIMIT", template)
        blank_env = {**os.environ, **{name: "" for name in template}, "SECRET_KEY": "secret"}
        code = (
            "import config.settings as s;"
            "print(s.CELERY_TASK_TIME_LIMIT, s.EMAIL_PORT, s.EMAIL_TIMEOUT, s.TIME_ZONE, s.DEBUG, s.TEST_MODE, "
            "s.ALLOWED_HOSTS, s.USE_TELEGRAM_INTEGRATION, s.CACHES['default']['LOCATION'])"
        )
        result = subprocess.run(
            [sys.executable, "-c", code], env=blank_env, cwd=BASE_DIR, capture_output=True, text=True, timeout=60
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "63 587 10 UTC False False ['*'] True redis://redis:6379/1")


class CeleryScheduleTestCase(SimpleTestCase):
    """Группа тестов расписания периодических задач Celery"""

    def test_scheduled_tasks_are_registered(self) -> None:
        """Тест того, что каждая задача из CELERY_BEAT_SCHEDULE существует и зарегистрирована в Celery.
        Расписание ссылается на задачи по строковым именам: при опечатке или переименовании функции celery beat
        продолжит отправлять сообщения, а воркер будет отклонять их как неизвестные, и задача не выполнится."""

        celery_app.loader.import_default_modules()
        self.assertTrue(settings.CELERY_BEAT_SCHEDULE)
        for schedule_name, entry in settings.CELERY_BEAT_SCHEDULE.items():
            with self.subTest(schedule=schedule_name):
                self.assertIn(entry["task"], celery_app.tasks)


class EnvListTestCase(SimpleTestCase):
    """Группа тестов для функции чтения списков из переменных окружения"""

    def test_unset_variable_gives_empty_list(self) -> None:
        """Тест того, что незаданная или пустая переменная дает пустой список, а не список из пустой строки"""

        with mock.patch.dict(os.environ, {"SOME_LIST": ""}):
            self.assertEqual(env_list("SOME_LIST"), [])
        with mock.patch.dict(os.environ):
            os.environ.pop("SOME_LIST", None)
            self.assertEqual(env_list("SOME_LIST"), [])

    def test_default_is_used_when_variable_is_unset(self) -> None:
        """Тест использования значения по умолчанию"""

        with mock.patch.dict(os.environ):
            os.environ.pop("SOME_LIST", None)
            self.assertEqual(env_list("SOME_LIST", "*"), ["*"])

    def test_spaces_and_empty_items_are_dropped(self) -> None:
        """Тест удаления пробелов и пустых элементов"""

        with mock.patch.dict(os.environ, {"SOME_LIST": " https://a.com , ,http://b.com,"}):
            self.assertEqual(env_list("SOME_LIST"), ["https://a.com", "http://b.com"])
