import logging
from unittest import mock

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from habits.models import Habit

from . import services
from .models import CustomUser


class CustomUserSpecialTestCase(APITestCase):
    """Тест процессов регистрации и авторизации пользователя"""

    def setUp(self) -> None:
        """Наполнение БД тестовыми данными"""

        pass

    def test_customuser_register(self) -> None:
        """Тест процессов регистрации и авторизации пользователя"""

        list_users_url = "/users/"
        unauthorized_response = self.client.get(list_users_url)
        self.assertEqual(unauthorized_response.status_code, status.HTTP_401_UNAUTHORIZED)

        register_url = "/users/register/"
        register_response = self.client.post(
            register_url,
            data={
                "username": "test_user",
                "email": "test@user.py",
                "first_name": "first_name",
                "last_name": "last_name",
                "password": "unusual_123",
                "password_confirm": "unusual_123",
            },
        )
        data = register_response.json()
        self.assertEqual(register_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            data,
            {
                "username": "test_user",
                "email": "test@user.py",
                "first_name": "first_name",
                "last_name": "last_name",
            },
        )

        login_url = "/users/login/"
        login_response = self.client.post(login_url, data={"email": "test@user.py", "password": "unusual_123"})
        authorized_user = CustomUser.objects.get(email="test@user.py")
        user_access_token = login_response.data.get("access")
        authorized_response = self.client.get(list_users_url, headers={"Authorization": f"Bearer {user_access_token}"})
        self.assertEqual(authorized_response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            authorized_response.data,
            [{"username": "test_user", "email": "test@user.py", "first_name": "first_name", "last_name": "last_name"}],
        )
        self.assertEqual(authorized_user.tg_chat_id, None)
        self.assertEqual(len(authorized_user.tg_secret), 16)

    def test_weak_passwords_are_rejected(self) -> None:
        """Тест отклонения слишком простых паролей при регистрации"""

        for password in ("12345678", "password", "test_user", "test@user.py"):
            with self.subTest(password=password):
                response = self.client.post(
                    "/users/register/",
                    data={
                        "username": "test_user",
                        "email": "test@user.py",
                        "first_name": "first_name",
                        "last_name": "last_name",
                        "password": password,
                        "password_confirm": password,
                    },
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("password", response.json())
        self.assertFalse(CustomUser.objects.exists())


class CustomUserTestCase(APITestCase):
    """Группа тестов связанных с обработкой объектов модели CustomUser"""

    fixtures = ["customuser_fixture.json"]

    def setUp(self) -> None:
        """Наполнение БД тестовыми данными"""

        self.user = CustomUser.objects.get(email="user_5@mail.py")
        self.user.set_password("password")
        self.client.force_authenticate(user=self.user)

    def test_getting_users_list(self) -> None:
        """Тест запроса на получение списка пользователей: отображается только собственный аккаунт"""

        url = "/users/"
        response = self.client.get(url)
        data = response.json()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            data,
            [{"username": "user_5", "email": "user_5@mail.py", "first_name": "Petr", "last_name": "Petrov"}],
        )

    def test_getting_other_user_is_not_found(self) -> None:
        """Тест запроса на получение, изменение и удаление аккаунта другого пользователя"""

        other_user = CustomUser.objects.get(email="user_1@mail.py")
        url = f"/users/{other_user.pk}/"
        self.assertEqual(self.client.get(url).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.patch(url, data={"first_name": "Arnold"}).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_404_NOT_FOUND)
        other_user.refresh_from_db()
        self.assertEqual(other_user.first_name, "Anton")

    def test_user_updating(self) -> None:
        """Тест запроса на изменение данных пользователя"""

        url = f"/users/{self.user.pk}/"
        response = self.client.patch(url, data={"first_name": "Arnold"})
        data = response.json()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            data, {"username": "user_5", "email": "user_5@mail.py", "first_name": "Arnold", "last_name": "Petrov"}
        )


class CustomUserAdminTestCase(APITestCase):
    """Группа тестов страниц пользователей в админ-панели"""

    fixtures = ["customuser_fixture.json"]

    def setUp(self) -> None:
        """Создание и авторизация суперпользователя"""

        self.admin = CustomUser.objects.create_superuser(
            username="admin", email="admin@mail.py", password="AdminPass-123"
        )
        self.client.force_login(self.admin)

    def test_user_created_in_admin_has_hashed_password(self) -> None:
        """Тест того, что пароль пользователя, созданного в админ-панели, хранится в виде хеша
        и позволяет авторизоваться"""

        password = "Str0ng-Passw0rd"
        response = self.client.post(
            "/admin/users/customuser/add/",
            data={
                "username": "newbie",
                "email": "newbie@mail.py",
                "first_name": "New",
                "last_name": "Bie",
                "usable_password": "true",
                "password1": password,
                "password2": password,
            },
        )
        self.assertEqual(response.status_code, status.HTTP_302_FOUND)
        user = CustomUser.objects.get(email="newbie@mail.py")
        self.assertNotEqual(user.password, password)
        self.assertTrue(user.password.startswith("pbkdf2_sha256$"))
        self.assertTrue(user.check_password(password))
        self.client.logout()
        login_response = self.client.post("/users/login/", data={"email": "newbie@mail.py", "password": password})
        self.assertEqual(login_response.status_code, status.HTTP_200_OK)

    def test_admin_user_pages(self) -> None:
        """Тест страниц списка, поиска и изменения пользователей, включая суперпользователя без ключа телеграма"""

        user = CustomUser.objects.get(email="user_1@mail.py")
        self.assertEqual(self.admin.tg_secret, "")
        urls = [
            "/admin/users/customuser/",
            "/admin/users/customuser/?q=user_1",
            f"/admin/users/customuser/{user.pk}/change/",
            f"/admin/users/customuser/{self.admin.pk}/change/",
            "/admin/users/customuser/add/",
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, status.HTTP_200_OK)

    def test_superuser_can_be_saved_without_telegram_secret(self) -> None:
        """Тест того, что сохранение пользователя в админ-панели не требует заполнения служебных полей телеграма"""

        url = f"/admin/users/customuser/{self.admin.pk}/change/"
        joined = timezone.localtime(self.admin.date_joined)
        data = {
            "username": self.admin.username,
            "email": self.admin.email,
            "first_name": "Changed",
            "last_name": "Admin",
            "is_active": "on",
            "is_staff": "on",
            "is_superuser": "on",
            "date_joined_0": joined.strftime("%Y-%m-%d"),
            "date_joined_1": joined.strftime("%H:%M:%S"),
        }
        response = self.client.post(url, data=data)
        self.assertEqual(response.status_code, status.HTTP_302_FOUND)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.first_name, "Changed")
        self.assertEqual(self.admin.tg_secret, "")


class CustomUserDeletingTestCase(APITestCase):
    """Группа тестов удаления аккаунта пользователя, привычки которого связаны с другими привычками"""

    fixtures = ["customuser_fixture.json", "habits_fixture.json", "schedule_fixture.json"]

    def test_user_with_own_linked_habits_can_be_deleted(self) -> None:
        """Тест удаления аккаунта, если на его приятную привычку ссылаются только его же привычки"""

        user = CustomUser.objects.get(email="user_5@mail.py")
        self.assertTrue(Habit.objects.filter(owner=user, required_habits__isnull=False).exists())
        self.client.force_authenticate(user=user)
        response = self.client.delete(f"/users/{user.pk}/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Habit.objects.filter(owner=user).exists())

    def test_user_with_habit_used_by_other_user_cannot_be_deleted(self) -> None:
        """Тест запрета удаления аккаунта, если на его приятную привычку ссылается привычка другого пользователя"""

        user = CustomUser.objects.get(email="user_3@mail.py")
        self.assertTrue(Habit.objects.filter(related_habit__owner=user).exclude(owner=user).exists())
        self.client.force_authenticate(user=user)
        response = self.client.delete(f"/users/{user.pk}/")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertTrue(CustomUser.objects.filter(pk=user.pk).exists())
        self.assertTrue(Habit.objects.filter(owner=user).exists())


class TelegramWebhookTestCase(APITestCase):
    """Группа тестов для обработчика вебхука телеграма"""

    fixtures = ["customuser_fixture.json"]
    url = "/users/webhook/"
    secret_header = "HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN"

    def setUp(self) -> None:
        """Подготовка пользователя, ожидающего подключения к телеграм-чату"""

        self.user = CustomUser.objects.get(email="user_1@mail.py")
        self.user.tg_secret = "abcdefghijklmnop"
        self.user.save()
        patcher = mock.patch("users.services.send_telegram_message")
        self.send = patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def update(text: str, chat_id: int = 777) -> dict:
        """Формирует тело запроса вебхука с текстовым сообщением"""

        return {"message": {"chat": {"id": chat_id}, "text": text}}

    def test_start_with_secret_saves_chat_id(self) -> None:
        """Тест привязки телеграм-чата к пользователю по секретному ключу"""

        response = self.client.post(self.url, self.update("/start abcdefghijklmnop"), format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertEqual(self.user.tg_chat_id, 777)
        self.send.assert_called_once_with(777, services.GREETING)

    def test_plain_start_greets(self) -> None:
        """Тест приветствия в ответ на команду /start без ключа"""

        response = self.client.post(self.url, self.update("/start"), format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.send.assert_called_once_with(777, services.GREETING)

    def test_unexpected_payloads_are_ignored(self) -> None:
        """Тест того, что сообщения без текста и данные неожиданной структуры не вызывают ошибок"""

        payloads: list = [
            {"message": {"chat": {"id": 777}, "sticker": {"file_id": "x"}}},
            {"message": {"chat": {"id": 777}, "text": None}},
            {"message": {"text": "/start"}},
            {"message": {"chat": 5, "text": "/start"}},
            {"message": "text"},
            {"edited_message": {"chat": {"id": 777}, "text": "/start"}},
            {},
            [],
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                response = self.client.post(self.url, payload, format="json")
                self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.send.assert_not_called()

    @override_settings(TG_WEBHOOK_SECRET="top_secret-1")
    def test_secret_token_is_checked(self) -> None:
        """Тест проверки секретного токена вебхука"""

        data = self.update("/start abcdefghijklmnop")
        for headers in ({}, {self.secret_header: "wrong"}, {self.secret_header: "тайна"}):
            with self.subTest(headers=headers):
                response = self.client.post(self.url, data, format="json", **headers)
                self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.tg_chat_id)
        response = self.client.post(self.url, data, format="json", **{self.secret_header: "top_secret-1"})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertEqual(self.user.tg_chat_id, 777)


TEST_TOKEN = "123456:SECRET_BOT_TOKEN"


@override_settings(TG_BOT_ACCESS=TEST_TOKEN, TG_WEBHOOK_SECRET="hook_secret", WEBHOOK_PATH="https://site/hook/")
class TelegramServicesTestCase(APITestCase):
    """Группа тестов для функций обращения к API телеграма"""

    TOKEN = TEST_TOKEN

    def setUp(self) -> None:
        """Очистка признака установки вебхука"""

        cache.delete(services.WEBHOOK_FLAG_KEY)
        self.addCleanup(cache.delete, services.WEBHOOK_FLAG_KEY)

    def test_set_webhook_sends_secret_with_timeout_and_runs_once(self) -> None:
        """Тест передачи адреса и секрета вебхука с таймаутом и отсутствия повторных запросов"""

        with mock.patch("users.services.requests.post", return_value=mock.Mock(ok=True)) as post:
            services.set_tg_webhook()
            services.set_tg_webhook()
        post.assert_called_once_with(
            f"https://api.telegram.org/bot{self.TOKEN}/setWebhook",
            json={"url": "https://site/hook/", "secret_token": "hook_secret"},
            timeout=services.TG_API_TIMEOUT,
        )

    def test_set_webhook_repeats_after_settings_change(self) -> None:
        """Тест повторной передачи вебхука при изменении его параметров"""

        with mock.patch("users.services.requests.post", return_value=mock.Mock(ok=True)) as post:
            services.set_tg_webhook()
            with override_settings(WEBHOOK_PATH="https://other-site/hook/"):
                services.set_tg_webhook()
        self.assertEqual(post.call_count, 2)

    def test_set_webhook_failure_is_retried_and_token_hidden(self) -> None:
        """Тест повторной попытки после неудачи и отсутствия ключа бота в логах"""

        error = ConnectionError(f"Max retries exceeded with url: /bot{self.TOKEN}/setWebhook")
        with mock.patch("users.services.requests.post", side_effect=error) as post:
            with self.assertLogs("users.services", level=logging.ERROR) as logs:
                services.set_tg_webhook()
                services.set_tg_webhook()
        self.assertEqual(post.call_count, 2)
        self.assertNotIn(self.TOKEN, "".join(logs.output))
        with mock.patch("users.services.requests.post", return_value=mock.Mock(ok=False, status_code=401)) as post:
            with self.assertLogs("users.services", level=logging.ERROR):
                services.set_tg_webhook()
                services.set_tg_webhook()
        self.assertEqual(post.call_count, 2)

    def test_send_message_error_hides_token(self) -> None:
        """Тест отсутствия ключа бота в логе ошибки отправки сообщения"""

        error = ConnectionError(f"Max retries exceeded with url: /bot{self.TOKEN}/sendMessage")
        with mock.patch("users.services.requests.post", side_effect=error):
            with self.assertLogs("users.services", level=logging.ERROR) as logs:
                services.send_telegram_message(1, "text")
        self.assertNotIn(self.TOKEN, "".join(logs.output))
        self.assertIn("_key_was_hidden_see_env_file", "".join(logs.output))

    def test_hide_token_with_empty_token(self) -> None:
        """Тест того, что при пустом ключе бота текст ошибки не искажается"""

        with override_settings(TG_BOT_ACCESS=""):
            self.assertEqual(services.hide_tg_token("some error"), "some error")
