import json
from datetime import datetime, timezone
from unittest import mock

from django.core.cache import cache
from freezegun import freeze_time
from rest_framework import status
from rest_framework.test import APITestCase

from users.models import CustomUser

from .models import Habit, Schedule
from .services import (
    create_message,
    get_next_with_constant_interval,
    get_next_with_times_in_month,
    get_next_with_times_in_week,
    prepare_events,
)
from .tasks import execute_tg_messages_sending, scheduled_prepare_events


class HabitTestCase(APITestCase):
    """Группа тестов связанных с обработкой объектов модели Habit"""

    fixtures = ["customuser_fixture.json", "habits_fixture.json", "schedule_fixture.json"]

    def setUp(self) -> None:
        """Наполнение БД тестовыми данными"""

        self.user = CustomUser.objects.get(email="user_5@mail.py")
        self.client.force_authenticate(user=self.user)

    def test_habit_creating(self) -> None:
        """Тест запроса на создание объекта модели Habit"""

        self.assertEqual(len(Habit.objects.all()), 10)
        url = "/habits/"
        response = self.client.post(
            url,
            data={
                "place": "new_place",
                "action": "new_action",
                "is_pleasant": True,
                "time_needed": 100,
                "is_public": False,
            },
        )
        data = response.json()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(Habit.objects.all()), 11)
        self.assertEqual(
            data,
            {
                "id": 11,
                "place": "new_place",
                "action": "new_action",
                "is_pleasant": True,
                "time_needed": 100,
                "is_public": False,
                "related_habit": None,
                "reward": None,
                "schedule": None,
            },
        )

    def test_habit_invalid_creating(self) -> None:
        """Тест запроса с невалидными данными на создание объекта модели Habit"""

        url = "/habits/"
        response = self.client.post(
            url,
            data={
                "place": "new_place",
                "action": "new_action",
                "is_pleasant": True,
                "time_needed": 100,
                "is_public": False,
                "reward": "new_reward",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_getting_own_habits_list(self) -> None:
        """Тест запроса на отображение списка объектов модели Habit их владельцу"""

        url = "/habits/?owner=True"
        response = self.client.get(url)
        data = response.json()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(data["results"]), 4)
        self.assertEqual(data["next"], None)

    def test_getting_public_habits_list(self) -> None:
        """Тест запроса на отображение списка объектов модели Habit с положительным признаком публичности"""

        url = "/habits/?public=True&page_size=10"
        response = self.client.get(url)
        data = response.json()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(data["results"]), 7)
        self.assertEqual(data["next"], None)

    def test_not_own_public_habit_retrieve(self) -> None:
        """Тест запроса на отображение объекта модели Habit с положительным признаком публичности
        пользователю, не являющемуся его владельцем"""

        habit = Habit.objects.get(action="action_4")
        url = f"/habits/{habit.pk}/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.json(),
            {
                "id": habit.pk,
                "place": "place_4",
                "action": "action_4",
                "is_pleasant": True,
                "related_habit": None,
                "reward": None,
                "time_needed": 40,
                "is_public": True,
                "schedule": "Каждые 2 часа",
            },
        )

    def test_habit_destroy(self) -> None:
        """Тест успешного запроса на удаление объекта модели Habit его владельцем"""

        self.assertEqual(len(Habit.objects.all()), 10)
        habit = Habit.objects.get(action="action_10")
        self.assertEqual(len(Schedule.objects.all()), 6)
        url = f"/habits/{habit.pk}/"
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(len(Habit.objects.all()), 9)
        self.assertEqual(len(Schedule.objects.all()), 5)


class ScheduleTestCase(APITestCase):
    """Группа тестов связанных с обработкой объектов модели Schedule"""

    fixtures = ["customuser_fixture.json", "habits_fixture.json", "schedule_fixture.json"]

    def setUp(self) -> None:
        """Наполнение БД тестовыми данными"""

        self.user = CustomUser.objects.get(email="user_4@mail.py")
        self.client.force_authenticate(user=self.user)

    @freeze_time("2026-07-20T07:06:33+05:00")
    def test_schedule_creating(self) -> None:
        """Тест запроса на создание объекта модели Schedule"""

        self.assertEqual(len(Schedule.objects.all()), 6)
        url = "/schedule/"
        response = self.client.post(
            url,
            data={
                "name": "Произвольное время",
                "habit": 6,
                "type": "times_in_month",
                "times_in_month": json.dumps([5000, 1000, 10000, 40000, 14900, 43000, 37888, 19999, 31500, 25111]),
                "start_at": "2026-07-19T00:00:00+07:00",
            },
        )
        data = response.json()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(Schedule.objects.all()), 7)
        new_schedule = Schedule.objects.get(habit__pk=6)
        self.assertEqual(
            data,
            {
                "id": new_schedule.pk,
                "name": "Произвольное время",
                "habit": 6,
                "type": "times_in_month",
                "times_in_month": [5000, 1000, 10000, 40000, 14900, 43000, 37888, 19999, 31500, 25111],
                "constant_interval": None,
                "times_in_week": None,
                "start_at": "2026-07-19T00:00:00+07:00",
            },
        )
        self.assertEqual(new_schedule.next_event, 1784728800)
        time_zone = datetime.fromisoformat(new_schedule.start_at).tzinfo
        date_of_next_event = datetime.isoformat(datetime.fromtimestamp(new_schedule.next_event, tz=time_zone))
        self.assertEqual(date_of_next_event, "2026-07-22T21:00:00+07:00")

    def test_schedule_invalid_creating(self) -> None:
        """Тест запроса с невалидными данными на создание объекта модели Schedule"""

        url = "/schedule/"
        response = self.client.post(
            url,
            data={
                "name": "Произвольное время",
                "habit": 6,
                "type": "times_in_month",
                "times_in_month": [5500, 10000, 40000, 14900, 43000, 37888, 19999, 25111, 31500],
                "start_at": "2026-07-19T00:00:00+07:00",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual("40060 <= required_value <= 40320" in str(response.json()), True)

    def test_getting_filtered_by_type_schedule_list(self) -> None:
        """Тест запроса на отображение списка объектов модели Schedule отсортированных по типу расписания"""

        url = "/schedule/?type=times_in_week"
        response = self.client.get(url)
        data = response.json()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["next"], None)
        self.assertEqual(
            data["results"][0],
            {
                "id": 5,
                "name": "По будням вечером",
                "habit": 5,
                "type": "times_in_week",
                "constant_interval": None,
                "times_in_week": [1320, 2760, 4200, 5640, 7080],
                "times_in_month": None,
                "start_at": "2026-07-19 09:06:44.242575+07:00",
            },
        )

    def test_schedule_update(self) -> None:
        """Тест успешного запроса на обновление объекта модели Schedule"""

        habit = Habit.objects.get(action="action_6")
        self.assertEqual(len(Schedule.objects.filter(habit=habit)), 0)
        schedule = Schedule.objects.get(name="Каждые 2 часа")
        url = f"/schedule/{schedule.pk}/"
        response = self.client.patch(
            url,
            data={
                "habit": habit.pk,
                "type": "times_in_week",
                "times_in_week": [120, 240, 360],
                "constant_interval": None,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        habit_url = f"/habits/{habit.pk}/"
        response = self.client.get(habit_url)
        self.assertEqual(
            response.json(),
            {
                "id": habit.pk,
                "place": "place_6",
                "action": "action_6",
                "is_pleasant": False,
                "related_habit": 2,
                "reward": None,
                "time_needed": 60,
                "is_public": True,
                "schedule": "Каждые 2 часа",
            },
        )


class ServiceFuncsTestCase(APITestCase):
    """Группа тестов для функций сервисного слоя"""

    fixtures = ["customuser_fixture.json", "habits_fixture.json", "schedule_fixture.json"]

    def setUp(self) -> None:
        """Наполнение БД тестовыми данными"""

        pass

    @freeze_time("2026-07-20T07:06:33+05:00")
    def test_updating_schedule_next_event(self) -> None:
        """Тест автоматического обновления поля next_event у объектов модели schedule"""

        prepare_events()
        freezed_time_obj = datetime.fromisoformat("2026-07-20T07:06:33+05:00")
        schedule_1 = Schedule.objects.get(habit__pk=10)
        next_event_date_1 = datetime.isoformat(
            datetime.fromtimestamp(schedule_1.next_event, tz=freezed_time_obj.tzinfo)
        )
        self.assertEqual(next_event_date_1, "2026-07-25T12:00:00+05:00")
        schedule_2 = Schedule.objects.get(habit__pk=4)
        next_event_date_2 = datetime.isoformat(
            datetime.fromtimestamp(schedule_2.next_event, tz=freezed_time_obj.tzinfo)
        )
        self.assertEqual(next_event_date_2, "2026-07-20T09:00:01+05:00")


class NextEventAfterTestCase(APITestCase):
    """Группа тестов расчета следующего события относительно заданной метки времени"""

    @staticmethod
    def stamp(date: str) -> int:
        """Преобразует ISO-строку в метку времени"""

        return int(datetime.fromisoformat(date).timestamp())

    def test_constant_interval_after(self) -> None:
        """Тест расчета следующего события строго после указанной метки для constant_interval"""

        start_at = "2026-07-01T00:00:00+00:00"
        event = self.stamp("2026-07-20T10:00:00+00:00")
        self.assertEqual(get_next_with_constant_interval(start_at, 60, after=event), event + 3600)
        self.assertEqual(get_next_with_constant_interval(start_at, 60, after=event - 1), event)
        self.assertEqual(get_next_with_constant_interval(start_at, 60, after=event + 1), event + 3600)

    def test_times_in_week_after(self) -> None:
        """Тест расчета следующего события строго после указанной метки для times_in_week"""

        start_at = "2026-07-20T00:00:00+00:00"  # понедельник
        monday = self.stamp(start_at)
        minutes = [1000, 2000]
        self.assertEqual(get_next_with_times_in_week(start_at, minutes, after=monday + 1000 * 60), monday + 2000 * 60)
        self.assertEqual(
            get_next_with_times_in_week(start_at, minutes, after=monday + 2000 * 60), monday + 604800 + 1000 * 60
        )

    def test_times_in_month_after(self) -> None:
        """Тест расчета следующего события строго после указанной метки для times_in_month"""

        start_at = "2026-07-01T00:00:00+00:00"
        minutes = [2000, 12000, 21000, 30000, 38000, 43600]
        july = self.stamp(start_at)
        august = self.stamp("2026-08-01T00:00:00+00:00")
        self.assertEqual(get_next_with_times_in_month(start_at, minutes, after=july + 2000 * 60), july + 12000 * 60)
        self.assertEqual(get_next_with_times_in_month(start_at, minutes, after=july + 43600 * 60), august + 2000 * 60)


class EventsPipelineTestCase(APITestCase):
    """Группа тестов подготовки и отправки сообщений о наступлении событий"""

    fixtures = ["customuser_fixture.json"]
    NOW = "2026-07-20T07:06:33+05:00"

    def setUp(self) -> None:
        """Подготовка пользователя с подключенным телеграм-чатом"""

        self.user = CustomUser.objects.get(email="user_2@mail.py")
        self.chat_id = self.user.tg_chat_id
        self.now_stamp = int(datetime.fromisoformat(self.NOW).timestamp())
        self.event_stamp = self.now_stamp + 10
        self.key = f"messages_at_{self.event_stamp}"
        self.addCleanup(cache.delete, self.key)

    def make_schedule(self, habit: Habit, next_event: int | None = None, **kwargs: object) -> Schedule:
        """Создает ежечасное расписание для привычки"""

        fields: dict = {
            "name": f"schedule for {habit.action}",
            "habit": habit,
            "type": "constant_interval",
            "constant_interval": 60,
            # Начало отсчета совпадает с событием, поэтому следующее событие наступает ровно через час
            "start_at": datetime.fromtimestamp(self.event_stamp, tz=timezone.utc).isoformat(),
            "next_event": next_event or self.event_stamp,
        }
        fields.update(kwargs)
        return Schedule.objects.create(**fields)

    def make_habit(self, action: str, **kwargs: object) -> Habit:
        """Создает полезную привычку с вознаграждением"""

        fields: dict = {
            "owner": self.user,
            "place": "place",
            "action": action,
            "reward": "reward",
            "time_needed": 60,
        }
        fields.update(kwargs)
        return Habit.objects.create(**fields)

    def test_message_without_related_habit(self) -> None:
        """Тест формирования сообщения для привычки, у которой удалена связанная привычка"""

        pleasant = self.make_habit("pleasant", is_pleasant=True, reward=None)
        habit = self.make_habit("useful", reward=None, related_habit=pleasant)
        pleasant.delete()
        habit.refresh_from_db()
        self.assertIsNone(habit.related_habit)
        self.assertEqual(create_message(habit), 'Пора отправиться в "place" и сделать "useful"!')

    @freeze_time(NOW)
    def test_prepare_events_queues_message_and_moves_next_event(self) -> None:
        """Тест постановки сообщения в очередь и сдвига следующего события без ожидания в задаче"""

        schedule = self.make_schedule(self.make_habit("run"))
        with mock.patch("time.sleep") as sleep:
            prepare_events()
        sleep.assert_not_called()
        message = 'Пора отправиться в "place" и сделать "run"! Не забудь про награду "reward"!'
        self.assertEqual(cache.get(self.key), {self.chat_id: [message]})
        schedule.refresh_from_db()
        self.assertEqual(schedule.next_event, self.event_stamp + 3600)
        # Повторный запуск не должен приводить к повторной постановке сообщения в очередь
        cache.delete(self.key)
        prepare_events()
        self.assertIsNone(cache.get(self.key))

    @freeze_time(NOW)
    def test_prepare_events_keeps_all_messages_of_one_user(self) -> None:
        """Тест сохранения сообщений нескольких привычек пользователя, запланированных на одну секунду"""

        self.make_schedule(self.make_habit("run"))
        self.make_schedule(self.make_habit("read"))
        prepare_events()
        self.assertEqual(len(cache.get(self.key)[self.chat_id]), 2)

    @freeze_time(NOW)
    def test_prepare_events_repeated_event_is_not_duplicated(self) -> None:
        """Тест того, что повторная обработка того же события (например, после сбоя записи в БД)
        не приводит к дублированию сообщения"""

        schedule = self.make_schedule(self.make_habit("run"))
        prepare_events()
        # Имитация сбоя: next_event в БД остался прежним, и событие будет обработано повторно
        Schedule.objects.filter(pk=schedule.pk).update(next_event=self.event_stamp)
        prepare_events()
        self.assertEqual(len(cache.get(self.key)[self.chat_id]), 1)

    @freeze_time(NOW)
    def test_prepare_events_skips_broken_schedule(self) -> None:
        """Тест того, что ошибка в одном расписании не мешает обработке остальных"""

        broken = self.make_schedule(self.make_habit("broken"), type="unknown_type")
        valid = self.make_schedule(self.make_habit("valid"))
        with self.assertLogs("habits.services", level="ERROR"):
            prepare_events()
        self.assertEqual(len(cache.get(self.key)[self.chat_id]), 1)
        broken.refresh_from_db()
        valid.refresh_from_db()
        self.assertEqual(broken.next_event, self.event_stamp)
        self.assertEqual(valid.next_event, self.event_stamp + 3600)

    def test_sending_late_messages_once(self) -> None:
        """Тест отправки сообщений при опоздании задачи в пределах допуска и отсутствия повторной отправки"""

        late_key = f"messages_at_{self.now_stamp - 2}"
        too_late_key = f"messages_at_{self.now_stamp - 6}"
        self.addCleanup(cache.delete_many, [late_key, too_late_key])
        cache.set(late_key, {self.chat_id: ["first", "second"]}, 60)
        cache.set(too_late_key, {self.chat_id: ["expired"]}, 60)
        with (
            mock.patch("habits.tasks.time", return_value=self.now_stamp),
            mock.patch("habits.tasks.USE_TELEGRAM_INTEGRATION", True),
            mock.patch("habits.tasks.send_telegram_message") as send,
        ):
            execute_tg_messages_sending()
            execute_tg_messages_sending()
        self.assertEqual(send.call_args_list, [mock.call(self.chat_id, "first"), mock.call(self.chat_id, "second")])

    def test_webhook_is_set_after_events_preparation(self) -> None:
        """Тест того, что передача адреса вебхука выполняется после подготовки событий"""

        calls = mock.Mock()
        with (
            mock.patch("habits.tasks.USE_TELEGRAM_INTEGRATION", True),
            mock.patch("habits.tasks.prepare_events", calls.prepare_events),
            mock.patch("habits.tasks.set_tg_webhook", calls.set_tg_webhook),
        ):
            scheduled_prepare_events()
        self.assertEqual([c[0] for c in calls.mock_calls], ["prepare_events", "set_tg_webhook"])
