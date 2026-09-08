"""Отзывы: форма в кабинете, автопредложение, публикация и вывод на сайт. §7 ТЗ."""

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from core import services
from core.choices import AuthorRole, Language, NotificationKind
from core.models import Notification, Review
from core.tests.base import TestCase
from core.tests.factories import make_lesson, make_student, make_tutor


class AnonymousVisitorTests(TestCase):
    def test_review_page_sends_to_login(self):
        url = reverse("review")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")


class CabinetFormTests(TestCase):
    def setUp(self):
        self.tutor = make_tutor()
        self.student = make_student(email="anna@test.local", full_name="Анна Соколова")
        self.client.force_login(self.student)

    def post(self, **overrides):
        data = {
            "rating": 5,
            "text": "Стало понятно, спасибо!",
            "author_role": AuthorRole.STUDENT,
        }
        data.update(overrides)
        return self.client.post(reverse("review"), data)

    def test_page_opens(self):
        response = self.client.get(reverse("review"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "★★★★★")

    def test_form_saves_the_review_unpublished(self):
        response = self.post()

        self.assertRedirects(response, reverse("review"))
        review = Review.objects.get()
        self.assertEqual(review.student, self.student)
        self.assertEqual(review.rating, 5)
        self.assertEqual(review.text, "Стало понятно, спасибо!")
        self.assertEqual(review.author_role, AuthorRole.STUDENT)
        self.assertFalse(review.is_anonymous)
        self.assertFalse(review.is_published, "публикует репетитор, не ученик")

    def test_anonymity_and_parent_are_saved(self):
        self.post(author_role=AuthorRole.PARENT, is_anonymous="on")

        review = Review.objects.get()
        self.assertEqual(review.author_role, AuthorRole.PARENT)
        self.assertTrue(review.is_anonymous)

    def test_language_comes_from_the_profile(self):
        """Язык отзыва — тот, на котором человек им пользуется (§3 ТЗ)."""
        self.student.language = Language.ES
        self.student.save(update_fields=["language"])

        self.post()

        self.assertEqual(Review.objects.get().language, Language.ES)

    def test_empty_text_is_rejected(self):
        response = self.post(text="   ")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Review.objects.exists())

    def test_rating_is_required(self):
        response = self.post(rating="")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(Review.objects.exists())

    def test_tutor_gets_notified(self):
        self.post()

        notification = Notification.objects.get(kind=NotificationKind.NEW_REVIEW)
        self.assertEqual(notification.user, self.tutor)

    def test_page_shows_own_reviews_and_not_others(self):
        services.create_review(self.student, rating=5, text="Мой отзыв")
        other = make_student(email="pedro@test.local", full_name="Pedro")
        services.create_review(other, rating=4, text="Чужой отзыв")

        response = self.client.get(reverse("review"))
        self.assertContains(response, "Мой отзыв")
        self.assertNotContains(response, "Чужой отзыв")


class InviteTests(TestCase):
    """Предложение оставить отзыв после пятого урока — один раз (§7 и §10 ТЗ)."""

    def setUp(self):
        self.tutor = make_tutor()
        self.student = make_student()

    def mark_lessons_done(self, count):
        for number in range(count):
            lesson = make_lesson(
                self.student, starts_at_utc=timezone.now() - timedelta(days=number + 1)
            )
            services.mark_lesson_done(lesson)

    def test_invite_leads_to_the_review_page(self):
        self.mark_lessons_done(services.REVIEW_AFTER_LESSONS)

        notification = Notification.objects.get(kind=NotificationKind.REVIEW_INVITE)
        self.assertEqual(notification.link, reverse("review"))

    def test_no_invite_before_the_fifth_lesson(self):
        self.mark_lessons_done(services.REVIEW_AFTER_LESSONS - 1)

        self.assertFalse(
            Notification.objects.filter(kind=NotificationKind.REVIEW_INVITE).exists()
        )

    def test_no_invite_when_a_review_already_exists(self):
        services.create_review(self.student, rating=5, text="Уже написала")

        self.mark_lessons_done(services.REVIEW_AFTER_LESSONS)

        self.assertFalse(
            Notification.objects.filter(kind=NotificationKind.REVIEW_INVITE).exists()
        )


class AdminTests(TestCase):
    def setUp(self):
        self.tutor = make_tutor(is_staff=True, is_superuser=True)
        self.student = make_student(full_name="Анна Соколова")
        self.client.force_login(self.tutor)

    def test_changelist_opens(self):
        services.create_review(self.student, rating=5, text="Спасибо!")
        response = self.client.get(reverse("admin:core_review_changelist"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Анна Соколова")

    def test_publish_action_puts_the_review_on_the_site(self):
        review = services.create_review(self.student, rating=5, text="Видно на сайте")

        self.client.post(
            reverse("admin:core_review_changelist"),
            {"action": "publish", "_selected_action": [review.pk]},
            follow=True,
        )

        review.refresh_from_db()
        self.assertTrue(review.is_published)
        self.assertContains(self.client.get("/ru/"), "Видно на сайте")

    def test_signature_is_editable_and_shown_instead_of_the_name(self):
        review = services.create_review(self.student, rating=5, text="С подписью")
        review.is_published = True
        review.display_signature = "Мама Ани, 9 класс"
        review.save()

        response = self.client.get("/ru/")
        self.assertContains(response, "Мама Ани, 9 класс")
        self.assertNotContains(response, "Анна Соколова")

    def test_tutor_cannot_write_a_review_himself(self):
        response = self.client.get(reverse("admin:core_review_add"))
        self.assertEqual(response.status_code, 403)


class LandingTests(TestCase):
    """Показываем опубликованные, без звёзд и независимо от языка (§6 и §12 ТЗ)."""

    def setUp(self):
        make_tutor()
        self.student = make_student(full_name="Анна Соколова")

    def test_reviews_of_both_languages_are_shown(self):
        russian = services.create_review(self.student, rating=5, text="По-русски")
        spanish = services.create_review(
            self.student, rating=4, text="En español", language=Language.ES
        )
        Review.objects.update(is_published=True)

        for page in ["/ru/", "/es/"]:
            with self.subTest(page=page):
                response = self.client.get(page)
                self.assertContains(response, russian.text)
                self.assertContains(response, spanish.text)

    def test_rating_never_reaches_the_page(self):
        services.create_review(self.student, rating=3, text="Оценку не показываем")
        Review.objects.update(is_published=True)

        response = self.client.get("/ru/")
        self.assertContains(response, "Оценку не показываем")
        self.assertNotContains(response, "3/5")
        self.assertNotContains(response, "★")

    def test_anonymous_review_hides_the_name(self):
        services.create_review(
            self.student, rating=5, text="Без имени", is_anonymous=True
        )
        Review.objects.update(is_published=True)

        response = self.client.get("/ru/")
        self.assertContains(response, "Без имени")
        self.assertNotContains(response, "Анна Соколова")
