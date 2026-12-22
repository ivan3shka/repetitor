"""Ограничение частоты входа: 5 неудач с IP за 15 минут. §13 ТЗ."""

from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core import services
from core.ip import client_ip
from core.models import LoginAttempt
from core.tests.base import TestCase
from core.tests.factories import PASSWORD, make_student, make_tutor

MY_IP = "203.0.113.10"
OTHER_IP = "203.0.113.99"


class LoginThrottleTests(TestCase):
    def setUp(self):
        super().setUp()
        self.student = make_student(email="anna@test.local")

    def _try_login(self, password="не тот пароль", ip=MY_IP):
        return self.client.post(
            reverse("login"),
            {"username": "anna@test.local", "password": password},
            REMOTE_ADDR=ip,
        )

    def _fail_n_times(self, count, ip=MY_IP):
        for _ in range(count):
            self._try_login(ip=ip)

    def test_failed_attempt_is_recorded(self):
        self._try_login()
        attempt = LoginAttempt.objects.get()
        self.assertEqual(attempt.ip, MY_IP)
        self.assertEqual(attempt.email, "anna@test.local")

    def test_five_failures_still_allow_the_right_password(self):
        """Отказ начинается после пятой неудачи, а не на пятой."""
        self._fail_n_times(4)
        response = self._try_login(password=PASSWORD)
        self.assertRedirects(response, reverse("cabinet"))

    def test_sixth_attempt_is_refused_even_with_the_right_password(self):
        self._fail_n_times(5)
        response = self._try_login(password=PASSWORD)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_refusal_says_when_to_come_back(self):
        self._fail_n_times(5)
        response = self._try_login()
        self.assertContains(response, "Слишком много неудачных попыток")
        self.assertContains(response, "минут")

    def test_blocked_attempts_do_not_extend_the_block(self):
        """Иначе тот, кто долбится в дверь, запер бы её себе навсегда."""
        self._fail_n_times(5)
        self._fail_n_times(10)
        self.assertEqual(LoginAttempt.objects.count(), 5)

    def test_another_ip_is_not_affected(self):
        self._fail_n_times(5)
        response = self._try_login(password=PASSWORD, ip=OTHER_IP)
        self.assertRedirects(response, reverse("cabinet"))

    def test_successful_login_resets_the_counter(self):
        self._fail_n_times(4)
        self._try_login(password=PASSWORD)
        self.assertEqual(LoginAttempt.objects.count(), 0)

        self.client.post(reverse("logout"))
        self._fail_n_times(4)
        response = self._try_login(password=PASSWORD)
        self.assertRedirects(response, reverse("cabinet"))

    def test_block_expires_after_the_window(self):
        self._fail_n_times(5)
        self.assertTrue(services.is_login_blocked(MY_IP))

        # Отодвигаем попытки за пятнадцать минут. update() идёт мимо
        # auto_now_add, поэтому переписать время можно только так.
        long_ago = timezone.now() - timedelta(minutes=16)
        LoginAttempt.objects.update(created_at=long_ago)

        self.assertFalse(services.is_login_blocked(MY_IP))
        self.assertRedirects(self._try_login(password=PASSWORD), reverse("cabinet"))

    def test_old_attempts_do_not_count_towards_the_limit(self):
        self._fail_n_times(4)
        LoginAttempt.objects.update(created_at=timezone.now() - timedelta(minutes=16))
        self._fail_n_times(4)
        self.assertFalse(services.is_login_blocked(MY_IP))

    def test_archived_user_attempts_count_too(self):
        """Иначе перебор по архивным адресам шёл бы без ограничения."""
        self.student.is_archived = True
        self.student.save()
        self._fail_n_times(1, ip=OTHER_IP)
        self.assertEqual(LoginAttempt.objects.filter(ip=OTHER_IP).count(), 1)


class AdminThrottleTests(TestCase):
    """У админки та же дверь с тем же счётчиком, а не своя без замка."""

    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(email="tutor@test.local", is_staff=True)
        self.tutor.set_password(PASSWORD)
        self.tutor.save()

    def _try(self, url="admin:login", email="tutor@test.local", password="не тот"):
        return self.client.post(
            reverse(url), {"username": email, "password": password}, REMOTE_ADDR=MY_IP
        )

    def test_right_password_opens_the_admin_and_clears_failures(self):
        self._try()
        self.assertEqual(LoginAttempt.objects.count(), 1)
        self.assertEqual(self._try(password=PASSWORD).status_code, 302)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
        self.assertEqual(LoginAttempt.objects.count(), 0)

    def test_guessing_through_the_admin_is_blocked(self):
        for _ in range(5):
            self._try()
        self.assertContains(
            self._try(password=PASSWORD), "Слишком много неудачных попыток"
        )
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_both_doors_share_one_counter(self):
        for _ in range(3):
            self._try()
        for _ in range(2):
            self._try(url="login")
        self._try(password=PASSWORD)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_student_does_not_get_in(self):
        make_student(email="anna@test.local")
        response = self._try(email="anna@test.local", password=PASSWORD)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)


class BlockCountdownTests(TestCase):
    def test_countdown_runs_from_the_oldest_attempt(self):
        for _ in range(5):
            services.register_failed_login(MY_IP, "anna@test.local")
        LoginAttempt.objects.update(created_at=timezone.now() - timedelta(minutes=10))

        left = services.login_block_seconds_left(MY_IP)
        # Осталось около пяти минут: окно 15, прошло 10.
        self.assertGreater(left, 4 * 60)
        self.assertLessEqual(left, 5 * 60)

    def test_free_ip_has_nothing_to_wait_for(self):
        self.assertEqual(services.login_block_seconds_left(OTHER_IP), 0)


class ClientIpTests(TestCase):
    """За nginx REMOTE_ADDR — это сам nginx, один на всех посетителей."""

    def _request(self, **meta):
        from django.test import RequestFactory

        return RequestFactory().get("/", **meta)

    def test_remote_addr_by_default(self):
        request = self._request(REMOTE_ADDR=MY_IP, HTTP_X_FORWARDED_FOR="1.2.3.4")
        self.assertEqual(client_ip(request), MY_IP)

    @override_settings(TRUST_PROXY_IP=True)
    def test_forwarded_header_is_used_behind_a_proxy(self):
        request = self._request(REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR=MY_IP)
        self.assertEqual(client_ip(request), MY_IP)

    @override_settings(TRUST_PROXY_IP=True)
    def test_only_the_last_forwarded_value_is_trusted(self):
        """Всё левее посетитель дописывает сам — верить можно только правому."""
        request = self._request(
            REMOTE_ADDR="10.0.0.1",
            HTTP_X_FORWARDED_FOR=f"1.1.1.1, 2.2.2.2, {MY_IP}",
        )
        self.assertEqual(client_ip(request), MY_IP)

    @override_settings(TRUST_PROXY_IP=True)
    def test_missing_header_falls_back_to_remote_addr(self):
        self.assertEqual(client_ip(self._request(REMOTE_ADDR=MY_IP)), MY_IP)


class PurgeCommandTests(TestCase):
    def setUp(self):
        super().setUp()
        services.register_failed_login(MY_IP, "anna@test.local")
        self.fresh = LoginAttempt.objects.get()
        self.old = LoginAttempt.objects.create(ip=OTHER_IP, email="boris@test.local")
        LoginAttempt.objects.filter(pk=self.old.pk).update(
            created_at=timezone.now() - timedelta(days=2)
        )

    def _run(self, *args):
        out = StringIO()
        call_command("purge_login_attempts", *args, stdout=out)
        return out.getvalue()

    def test_old_records_go_fresh_ones_stay(self):
        output = self._run()
        self.assertIn("1", output)
        self.assertEqual(list(LoginAttempt.objects.all()), [self.fresh])

    def test_hours_option_is_respected(self):
        self._run("--hours", "72")
        self.assertEqual(LoginAttempt.objects.count(), 2)

    def test_purge_does_not_unlock_an_active_block(self):
        """Чистка трогает историю, а не последние пятнадцать минут."""
        for _ in range(5):
            services.register_failed_login(OTHER_IP, "anna@test.local")
        self._run()
        self.assertTrue(services.is_login_blocked(OTHER_IP))


class ResetScopeTests(TestCase):
    """Успешный вход обнуляет свои попытки, а не всё, что было с адреса.

    Пока стиралось всё по IP, замок обходился в два шага: четыре попытки по
    чужому логину, один вход под своим — и счётчик снова нулевой. С одного
    адреса так перебиралось сколько угодно паролей.
    """

    def setUp(self):
        super().setUp()
        self.victim = make_student(email="anna@test.local")
        self.attacker = make_student(email="petr@test.local")

    def _guess(self, email="anna@test.local"):
        return self.client.post(
            reverse("login"),
            {"username": email, "password": "не тот пароль"},
            REMOTE_ADDR=MY_IP,
        )

    def _login_as_attacker(self):
        response = self.client.post(
            reverse("login"),
            {"username": "petr@test.local", "password": PASSWORD},
            REMOTE_ADDR=MY_IP,
        )
        self.client.post(reverse("logout"))
        return response

    def test_own_login_does_not_erase_someone_elses_attempts(self):
        for _ in range(4):
            self._guess()
        # fetch_redirect_response=False: _login_as_attacker сразу разлогинивается,
        # и дозагрузить кабинет клиент уже не сможет. Нам важно, что вход прошёл.
        self.assertRedirects(
            self._login_as_attacker(), reverse("cabinet"), fetch_redirect_response=False
        )
        self.assertEqual(
            LoginAttempt.objects.filter(email="anna@test.local").count(),
            4,
            "чужие попытки с этого адреса — это чей-то перебор, их не стираем",
        )

    def test_the_block_still_closes_after_the_reset_trick(self):
        for _ in range(4):
            self._guess()
        self._login_as_attacker()
        self._guess()
        self.assertTrue(services.is_login_blocked(MY_IP))
        self.assertContains(self._guess(), "Слишком много неудачных попыток")

    def test_own_attempts_are_cleared(self):
        """Своё всё-таки стираем: иначе вспомнивший пароль запрёт сам себя."""
        for _ in range(3):
            self._guess(email="petr@test.local")
        self._login_as_attacker()
        self.assertEqual(LoginAttempt.objects.filter(email="petr@test.local").count(), 0)


class EmailThrottleTests(TestCase):
    """Счётчик по логину: перебор с меняющихся адресов в счётчик по IP не упирается."""

    def setUp(self):
        super().setUp()
        self.student = make_student(email="anna@test.local")

    def _guess(self, ip):
        return self.client.post(
            reverse("login"),
            {"username": "anna@test.local", "password": "не тот пароль"},
            REMOTE_ADDR=ip,
        )

    def _guess_from_many_ips(self, count):
        for number in range(count):
            self._guess(f"198.51.100.{number}")

    def test_ten_failures_from_ten_addresses_lock_the_login(self):
        self._guess_from_many_ips(services.LOGIN_EMAIL_ATTEMPT_LIMIT)
        response = self.client.post(
            reverse("login"),
            {"username": "anna@test.local", "password": PASSWORD},
            REMOTE_ADDR="198.51.100.200",
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_the_right_password_still_works_below_the_limit(self):
        self._guess_from_many_ips(services.LOGIN_EMAIL_ATTEMPT_LIMIT - 1)
        response = self.client.post(
            reverse("login"),
            {"username": "anna@test.local", "password": PASSWORD},
            REMOTE_ADDR="198.51.100.200",
        )
        self.assertRedirects(response, reverse("cabinet"))

    def test_another_login_from_the_same_addresses_is_not_affected(self):
        make_student(email="boris@test.local")
        self._guess_from_many_ips(services.LOGIN_EMAIL_ATTEMPT_LIMIT)
        response = self.client.post(
            reverse("login"),
            {"username": "boris@test.local", "password": PASSWORD},
            REMOTE_ADDR="198.51.100.201",
        )
        self.assertRedirects(response, reverse("cabinet"))

    def test_changing_the_case_does_not_start_a_new_counter(self):
        """«Anna@…» и «anna@…» — один аккаунт, значит и счётчик один."""
        for number in range(services.LOGIN_EMAIL_ATTEMPT_LIMIT):
            self.client.post(
                reverse("login"),
                {"username": "AnNa@Test.Local", "password": "не тот пароль"},
                REMOTE_ADDR=f"198.51.100.{number}",
            )
        self.assertTrue(services.is_login_blocked("198.51.100.200", "anna@test.local"))

    def test_a_successful_login_unlocks_the_owner(self):
        """Замок по логину не должен запирать хозяина насовсем."""
        self._guess_from_many_ips(services.LOGIN_EMAIL_ATTEMPT_LIMIT)
        services.reset_login_attempts("anna@test.local")
        self.assertFalse(services.is_login_blocked("198.51.100.200", "anna@test.local"))
