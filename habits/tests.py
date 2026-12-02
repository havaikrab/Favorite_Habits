import json
from datetime import datetime, timezone
from unittest import mock

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import RestrictedError
from django.test import override_settings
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

    def post_habit(self, **fields: object) -> dict:
        """Отправляет запрос на создание привычки пользователем user_5, возвращает код ответа и тело"""

        data = {"place": "place", "action": "action", "time_needed": 10, **fields}
        response = self.client.post("/habits/", data=data, format="json")
        return {"status": response.status_code, "body": response.json()}

    def test_related_habit_must_be_pleasant(self) -> None:
        """Тест запрета указывать в качестве связанной привычку, не являющуюся приятной"""

        useful = Habit.objects.get(pk=7)
        self.assertFalse(useful.is_pleasant)
        self.assertEqual(self.post_habit(related_habit=useful.pk)["status"], status.HTTP_400_BAD_REQUEST)

    def test_pleasant_habit_cannot_have_related_habit(self) -> None:
        """Тест запрета связанной привычки у приятной привычки"""

        pleasant = Habit.objects.get(action="action_8")
        result = self.post_habit(is_pleasant=True, related_habit=pleasant.pk)
        self.assertEqual(result["status"], status.HTTP_400_BAD_REQUEST)

    def test_habit_cannot_be_related_to_itself(self) -> None:
        """Тест запрета связи привычки с самой собой при одновременной смене признака приятной привычки"""

        pleasant = Habit.objects.get(action="action_8")
        pleasant.required_habits.all().delete()
        response = self.client.patch(
            f"/habits/{pleasant.pk}/", data={"is_pleasant": False, "related_habit": pleasant.pk}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("сама с собой", str(response.json()))
        pleasant.refresh_from_db()
        self.assertTrue(pleasant.is_pleasant)

    def test_pleasant_habit_in_use_cannot_become_useful(self) -> None:
        """Тест запрета превращения в полезную привычку, на которую ссылаются другие привычки"""

        pleasant = Habit.objects.get(action="action_8")
        self.assertTrue(pleasant.required_habits.exists())
        response = self.client.patch(
            f"/habits/{pleasant.pk}/", data={"is_pleasant": False, "reward": "reward"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        pleasant.refresh_from_db()
        self.assertTrue(pleasant.is_pleasant)

    def test_unused_pleasant_habit_can_become_useful(self) -> None:
        """Тест возможности превратить приятную привычку, на которую никто не ссылается, в полезную"""

        created = self.post_habit(is_pleasant=True)
        self.assertEqual(created["status"], status.HTTP_201_CREATED)
        response = self.client.patch(
            f"/habits/{created['body']['id']}/", data={"is_pleasant": False, "reward": "reward"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_not_own_private_habit_cannot_be_assigned_as_related(self) -> None:
        """Тест запрета назначения чужой непубличной привычки в качестве связанной"""

        private = Habit.objects.get(action="action_1")
        self.assertFalse(private.is_public)
        self.assertEqual(self.post_habit(related_habit=private.pk)["status"], status.HTTP_403_FORBIDDEN)

    def test_unchanged_related_habit_is_not_rechecked(self) -> None:
        """Тест возможности изменить привычку, если владелец ее связанной привычки сделал ее непубличной"""

        user = CustomUser.objects.get(email="user_4@mail.py")
        self.client.force_authenticate(user=user)
        habit = Habit.objects.get(action="action_6")
        self.assertEqual(habit.related_habit.action, "action_3")
        Habit.objects.filter(pk=habit.related_habit.pk).update(is_public=False)
        response = self.client.patch(f"/habits/{habit.pk}/", data={"place": "new_place"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_habit_with_dependants_cannot_be_deleted(self) -> None:
        """Тест запрета удаления приятной привычки, на которую ссылаются другие привычки"""

        pleasant = Habit.objects.get(action="action_8")
        response = self.client.delete(f"/habits/{pleasant.pk}/")
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertTrue(Habit.objects.filter(pk=pleasant.pk).exists())
        self.assertEqual(Habit.objects.filter(related_habit=pleasant).count(), 2)

    def test_habits_list_does_not_query_schedule_for_each_habit(self) -> None:
        """Тест того, что число запросов к БД при отображении списка привычек не зависит от их количества"""

        with self.assertNumQueries(2):
            response = self.client.get("/habits/?page_size=10")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreater(len(response.json()["results"]), 5)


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
                "related_habit": 3,
                "reward": None,
                "time_needed": 60,
                "is_public": True,
                "schedule": "Каждые 2 часа",
            },
        )

    def post_schedule(self, **fields: object) -> int:
        """Отправляет запрос на создание расписания для привычки 6, возвращает код ответа"""

        data = {"name": "name", "habit": 6, "start_at": "2026-07-19T00:00:00+07:00", **fields}
        return self.client.post("/schedule/", data=data, format="json").status_code

    def test_schedule_invalid_values_are_rejected(self) -> None:
        """Тест того, что некорректные значения расписания приводят к ошибке валидации, а не к ошибке сервера"""

        bad_requests = [
            {"type": "constant_interval", "constant_interval": 60, "start_at": "2026-13-45T25:61:61Z"},
            {"type": "constant_interval", "constant_interval": 60, "start_at": "2026-02-30T10:00:00Z"},
            {"type": "constant_interval", "constant_interval": 60, "start_at": "2026-07-19T00:00:00"},
            {"type": "constant_interval", "constant_interval": 0},
            {"type": "constant_interval", "constant_interval": True},
            {"type": "times_in_week", "times_in_week": []},
            {"type": "times_in_week", "times_in_week": [[1], [2]]},
            {"type": "times_in_week", "times_in_week": [True, 2]},
            {"type": "times_in_week", "times_in_week": [5, 5]},
            {"type": "times_in_month", "times_in_month": [[1]] * 5},
            {"type": "times_in_month", "times_in_month": [{"a": 1}, 2, 3, 4, 5]},
        ]
        for fields in bad_requests:
            with self.subTest(fields=fields):
                self.assertEqual(self.post_schedule(**fields), status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Schedule.objects.filter(habit__pk=6).exists())

    def test_schedule_extreme_dates_do_not_break_server(self) -> None:
        """Тест того, что предельные даты начала отсчета не приводят к ошибке сервера"""

        types = [
            {"type": "constant_interval", "constant_interval": 60},
            {"type": "times_in_week", "times_in_week": [100, 5000]},
            {"type": "times_in_month", "times_in_month": [1000, 12000, 21000, 30000, 38000, 43600]},
        ]
        for start_at in ("0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z", "2026-07-19T00:00:00+23:59"):
            for fields in types:
                with self.subTest(start_at=start_at, type=fields["type"]):
                    Schedule.objects.filter(habit__pk=6).delete()
                    code = self.post_schedule(start_at=start_at, **fields)
                    self.assertIn(code, (status.HTTP_201_CREATED, status.HTTP_400_BAD_REQUEST))

    def test_schedule_of_not_own_habit_is_forbidden(self) -> None:
        """Тест запрета создания расписания для чужой привычки"""

        # Привычка другого пользователя, у которой еще нет расписания
        other_habit = Habit.objects.get(pk=8)
        self.assertNotEqual(other_habit.owner, self.user)
        self.assertFalse(Schedule.objects.filter(habit=other_habit).exists())
        data = {
            "name": "name",
            "habit": other_habit.pk,
            "type": "constant_interval",
            "constant_interval": 60,
            "start_at": "2026-07-19T00:00:00+07:00",
        }
        response = self.client.post("/schedule/", data=data, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_next_event_is_recalculated_only_when_time_parameters_change(self) -> None:
        """Тест пересчета следующего события только при изменении параметров времени расписания"""

        schedule = Schedule.objects.get(name="Каждые 2 часа")
        Schedule.objects.filter(pk=schedule.pk).update(next_event=12345)
        url = f"/schedule/{schedule.pk}/"
        response = self.client.patch(url, data={"name": "Новое название"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response = self.client.patch(url, data={"constant_interval": 120}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        schedule.refresh_from_db()
        self.assertEqual(schedule.name, "Новое название")
        self.assertEqual(schedule.next_event, 12345)
        response = self.client.patch(url, data={"constant_interval": 180}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        schedule.refresh_from_db()
        self.assertNotEqual(schedule.next_event, 12345)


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

    def test_times_in_week_does_not_start_before_start_at(self) -> None:
        """Тест того, что событие недельного расписания не наступает раньше начала отсчета"""

        start_at = "2026-07-22T12:00:00+00:00"  # среда
        start = self.stamp(start_at)
        monday = self.stamp("2026-07-20T00:00:00+00:00")
        before_start = self.stamp("2026-07-15T00:00:00+00:00")
        minutes = [100, 3 * 1440]  # понедельник 01:40 и четверг 00:00
        thursday = monday + 3 * 1440 * 60
        # Понедельник начала отсчета предшествует start_at, поэтому первым событием будет четверг
        self.assertEqual(get_next_with_times_in_week(start_at, minutes, after=before_start), thursday)
        # Событие, совпадающее с началом отсчета, допускается
        self.assertEqual(get_next_with_times_in_week(start_at, [2 * 1440 + 720], after=before_start), start)
        # После начала отсчета расписание работает как обычно
        self.assertEqual(get_next_with_times_in_week(start_at, minutes, after=start + 3600), thursday)
        self.assertEqual(get_next_with_times_in_week(start_at, minutes, after=thursday), monday + 604800 + 100 * 60)

    def test_times_in_month_february_2100_has_28_days(self) -> None:
        """Тест длины февраля 2100 года: год делится на 4, но не является високосным"""

        start_at = "2100-02-01T00:00:00+00:00"
        february = self.stamp(start_at)
        march = self.stamp("2100-03-01T00:00:00+00:00")
        # 41000 минут от начала месяца - это уже март: в феврале 2100 года всего 40320 минут
        after = february + 100 * 60
        self.assertEqual(get_next_with_times_in_month(start_at, [100, 41000], after=after), march + 100 * 60)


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

    def test_message_continues_with_reward_or_related_habit(self) -> None:
        """Тест того, что сообщение о полезной привычке содержит вознаграждение или связанную привычку"""

        pleasant = self.make_habit("pleasant", is_pleasant=True, reward=None)
        with_reward = self.make_habit("useful_1")
        with_related = self.make_habit("useful_2", reward=None, related_habit=pleasant)
        self.assertEqual(
            create_message(with_reward),
            'Пора отправиться в "place" и сделать "useful_1"! Не забудь про награду "reward"!',
        )
        self.assertEqual(
            create_message(with_related),
            'Пора отправиться в "place" и сделать "useful_2"! Не забудь порадовать себя, сделав "pleasant".',
        )
        self.make_schedule(pleasant)
        with_related = Habit.objects.get(pk=with_related.pk)
        self.assertEqual(
            create_message(with_related),
            'Пора отправиться в "place" и сделать "useful_2"! Я напомню тебе, когда придет время для "pleasant".',
        )

    def test_habit_in_use_cannot_be_deleted(self) -> None:
        """Тест запрета удаления привычки, на которую ссылается другая привычка"""

        pleasant = self.make_habit("pleasant", is_pleasant=True, reward=None)
        self.make_habit("useful", reward=None, related_habit=pleasant)
        with self.assertRaises(RestrictedError):
            pleasant.delete()
        # Удаление владельца разрешено, так как зависимая привычка принадлежит ему же и удаляется вместе с ним
        self.user.delete()
        self.assertFalse(Habit.objects.exists())

    def test_habit_constraint(self) -> None:
        """Тест ограничения БД: приятная привычка не имеет вознаграждения и связи, у полезной - что-то одно из двух"""

        pleasant = self.make_habit("pleasant", is_pleasant=True, reward=None)
        valid = [
            {"is_pleasant": True, "reward": None},
            {"is_pleasant": False, "reward": "reward"},
            {"is_pleasant": False, "reward": None, "related_habit": pleasant},
        ]
        invalid = [
            {"is_pleasant": True, "reward": "reward"},
            {"is_pleasant": True, "reward": None, "related_habit": pleasant},
            {"is_pleasant": False, "reward": None},
            {"is_pleasant": False, "reward": ""},
            {"is_pleasant": False, "reward": "reward", "related_habit": pleasant},
        ]
        for i, fields in enumerate(valid):
            with self.subTest(fields=fields):
                self.make_habit(f"valid_{i}", **fields)
        for i, fields in enumerate(invalid):
            with self.subTest(fields=fields):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    self.make_habit(f"invalid_{i}", **fields)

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

    @override_settings(USE_TELEGRAM_INTEGRATION=True)
    def test_sending_late_messages_once(self) -> None:
        """Тест отправки сообщений при опоздании задачи в пределах допуска и отсутствия повторной отправки"""

        late_key = f"messages_at_{self.now_stamp - 2}"
        too_late_key = f"messages_at_{self.now_stamp - 6}"
        self.addCleanup(cache.delete_many, [late_key, too_late_key])
        cache.set(late_key, {self.chat_id: ["first", "second"]}, 60)
        cache.set(too_late_key, {self.chat_id: ["expired"]}, 60)
        with (
            mock.patch("habits.tasks.time", return_value=self.now_stamp),
            mock.patch("habits.tasks.send_telegram_message") as send,
        ):
            execute_tg_messages_sending()
            execute_tg_messages_sending()
        self.assertEqual(send.call_args_list, [mock.call(self.chat_id, "first"), mock.call(self.chat_id, "second")])

    @override_settings(USE_TELEGRAM_INTEGRATION=True)
    def test_webhook_is_set_after_events_preparation(self) -> None:
        """Тест того, что передача адреса вебхука выполняется после подготовки событий"""

        calls = mock.Mock()
        with (
            mock.patch("habits.tasks.prepare_events", calls.prepare_events),
            mock.patch("habits.tasks.set_tg_webhook", calls.set_tg_webhook),
        ):
            scheduled_prepare_events()
        self.assertEqual([c[0] for c in calls.mock_calls], ["prepare_events", "set_tg_webhook"])


class HabitsAdminTestCase(APITestCase):
    """Группа тестов страниц объектов приложения habits в админ-панели"""

    fixtures = ["customuser_fixture.json", "habits_fixture.json", "schedule_fixture.json"]

    def setUp(self) -> None:
        """Создание и авторизация суперпользователя"""

        admin = CustomUser.objects.create_superuser(username="admin", email="admin@mail.py", password="AdminPass-123")
        self.client.force_login(admin)

    def found(self, url: str) -> int:
        """Возвращает число объектов, найденных на странице списка админ-панели"""

        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return int(response.context["cl"].result_count)

    def test_habit_search(self) -> None:
        """Тест поиска привычек по электронной почте владельца и названию действия"""

        self.assertEqual(self.found("/admin/habits/habit/"), 10)
        self.assertEqual(self.found("/admin/habits/habit/?q=user_5"), 4)
        self.assertEqual(self.found("/admin/habits/habit/?q=action_1"), 2)

    def test_schedule_search(self) -> None:
        """Тест поиска расписаний по названию и действию связанной привычки"""

        self.assertEqual(self.found("/admin/habits/schedule/"), 6)
        self.assertEqual(self.found("/admin/habits/schedule/?q=action_4"), 1)
        self.assertEqual(self.found("/admin/habits/schedule/?q=вечером"), 1)
