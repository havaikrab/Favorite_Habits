import os
from unittest import mock

from django.test import SimpleTestCase

from .settings import env_list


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
