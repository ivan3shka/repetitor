"""Кто такой «репетитор», когда их в базе несколько. §10 и §15 ТЗ.

Оба бага, ради которых написан этот файл, были невидимы ровно потому, что
в тестах репетитор всегда ровно один: get_tutor() не мог ошибиться, а
tutor_timezone() всегда возвращал единственный возможный пояс. На живом
сервере после seed_demo репетиторов стало двое — демо-аккаунт без
telegram_id и настоящий, — и старый order_by("pk").first() выбирал
демо-аккаунт. Уведомления оседали в очереди со статусом «в кабинете», а
окна доступности считались в поясе демо-аккаунта.
"""

from django.conf import settings

from core import services
from core.choices import ContactType, NotificationKind, NotificationStatus
from core.models import Notification, SiteSettings
from core.tests.base import TestCase
from core.tests.factories import make_student, make_tutor

BUENOS_AIRES = "America/Argentina/Buenos_Aires"
MOSCOW = "Europe/Moscow"
REAL_CHAT = 755550103


class GetTutorTests(TestCase):
    """Выбор репетитора: явная ссылка, единственный, громкая ошибка."""

    def test_single_tutor_is_taken_without_any_setup(self):
        # Обычный случай проекта из одного человека: настраивать нечего.
        tutor = make_tutor()
        self.assertEqual(services.get_tutor(), tutor)

    def test_explicit_link_wins_over_pk_order(self):
        # Демо-аккаунт заведён первым и по старому правилу победил бы.
        make_tutor(email="demo@test.local")
        real = make_tutor(email="real@test.local", telegram_id=REAL_CHAT)
        settings_row = SiteSettings.load()
        settings_row.tutor = real
        settings_row.save()

        self.assertEqual(services.get_tutor(), real)

    def test_two_tutors_without_a_link_is_a_loud_error(self):
        make_tutor(email="demo@test.local")
        make_tutor(email="real@test.local", telegram_id=REAL_CHAT)

        with self.assertLogs("core.services", level="ERROR") as logs:
            self.assertIsNone(services.get_tutor())
        self.assertIn("несколько", "\n".join(logs.output))

    def test_no_tutor_at_all_is_a_loud_error(self):
        make_student()

        with self.assertLogs("core.services", level="ERROR") as logs:
            self.assertIsNone(services.get_tutor())
        self.assertIn("нет ни одного", "\n".join(logs.output))

    def test_link_survives_when_another_tutor_appears(self):
        real = make_tutor(email="real@test.local", telegram_id=REAL_CHAT)
        settings_row = SiteSettings.load()
        settings_row.tutor = real
        settings_row.save()

        make_tutor(email="demo@test.local")

        self.assertEqual(services.get_tutor(), real)

    def test_deleting_the_linked_tutor_does_not_break_settings(self):
        # on_delete=SET_NULL: строка настроек переживает удаление аккаунта.
        doomed = make_tutor(email="doomed@test.local")
        settings_row = SiteSettings.load()
        settings_row.tutor = doomed
        settings_row.save()

        doomed.delete()

        self.assertIsNone(SiteSettings.load().tutor)


class TutorTimezoneTests(TestCase):
    """Пояс окон доступности зависит от того же выбора. §15 ТЗ."""

    def test_timezone_comes_from_the_linked_tutor(self):
        make_tutor(email="demo@test.local", timezone=BUENOS_AIRES)
        real = make_tutor(email="real@test.local", timezone=MOSCOW)
        settings_row = SiteSettings.load()
        settings_row.tutor = real
        settings_row.save()

        # Без явной ссылки здесь вернулся бы пояс демо-аккаунта, и все окна
        # разъехались бы на несколько часов.
        self.assertEqual(services.tutor_timezone(), MOSCOW)

    def test_ambiguous_tutor_falls_back_to_project_timezone_loudly(self):
        make_tutor(email="demo@test.local", timezone=BUENOS_AIRES)
        make_tutor(email="real@test.local", timezone=MOSCOW)

        with self.assertLogs("core.services", level="ERROR") as logs:
            self.assertEqual(services.tutor_timezone(), settings.TIME_ZONE)
        self.assertIn("Пояс окон доступности", "\n".join(logs.output))


class TutorNotificationRoutingTests(TestCase):
    """То самое, из-за чего уведомления не доходили."""

    def setUp(self):
        super().setUp()
        # Порядок важен: демо-аккаунт заводится первым, как на сервере.
        self.demo = make_tutor(email="demo@test.local")
        self.real = make_tutor(email="real@test.local", telegram_id=REAL_CHAT)
        settings_row = SiteSettings.load()
        settings_row.tutor = self.real
        settings_row.save()
        self.student = make_student(timezone=BUENOS_AIRES)

    def test_lead_goes_to_the_linked_tutor_not_the_oldest(self):
        services.create_lead(
            name="Мария",
            contact="@maria",
            contact_type=ContactType.TELEGRAM,
            language="ru",
            consent=True,
        )

        notification = Notification.objects.get(kind=NotificationKind.NEW_LEAD)
        self.assertEqual(notification.user, self.real)
        self.assertNotEqual(notification.user, self.demo)

    def test_student_message_reaches_the_tutor_with_telegram(self):
        services.post_message(
            student=self.student, author=self.student, text="не поняла как решать"
        )

        notification = Notification.objects.get(kind=NotificationKind.NEW_MESSAGE)
        self.assertEqual(notification.user, self.real)
        # Главное: адресат с привязанным телеграмом, значит уведомление
        # уйдёт в чат, а не осядет плашкой в кабинете.
        self.assertEqual(notification.user.telegram_id, REAL_CHAT)
        self.assertEqual(notification.status, NotificationStatus.PENDING)

    def test_tutor_reply_reaches_the_student_without_any_link(self):
        # Ученику уведомление адресуется напрямую, get_tutor тут не при чём:
        # неоднозначность не должна ронять ленту в обратную сторону.
        SiteSettings.objects.filter(pk=1).update(tutor=None)

        services.post_message(student=self.student, author=self.real, text="вот так")

        notification = Notification.objects.get(kind=NotificationKind.THREAD_REPLY)
        self.assertEqual(notification.user, self.student)

    def test_student_message_survives_when_the_tutor_is_ambiguous(self):
        """Сообщение важнее уведомления и теряться не должно.

        post_message работает в транзакции: исключение на постановке
        уведомления откатило бы и саму запись в ленте, то есть работа
        ученика пропала бы молча.
        """
        SiteSettings.objects.filter(pk=1).update(tutor=None)

        with self.assertLogs("core.services", level="ERROR") as logs:
            message = services.post_message(
                student=self.student, author=self.student, text="не поняла"
            )

        message.refresh_from_db()
        self.assertEqual(message.text, "не поняла")
        self.assertEqual(services.thread_messages(self.student).count(), 1)
        self.assertFalse(
            Notification.objects.filter(kind=NotificationKind.NEW_MESSAGE).exists()
        )
        self.assertIn("уведомить репетитора некому", "\n".join(logs.output))
