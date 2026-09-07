
from core.choices import ContactType, Language
from core.models import Direction, FaqItem, Lead, Review, SiteSettings
from core.tests.base import TestCase
from core.tests.factories import make_student


class ReviewTests(TestCase):
    def test_review_links_to_student_and_hides_until_published(self):
        student = make_student()
        review = Review.objects.create(
            student=student, rating=5, text="Спасибо!", language=Language.RU
        )
        self.assertIn(review, student.reviews.all())
        self.assertFalse(review.is_published)
        self.assertIn("не опубликован", str(review))


class SiteSettingsTests(TestCase):
    def test_settings_are_a_singleton(self):
        first = SiteSettings.load()
        first.hero_title_ru = "Математика без зубрёжки"
        first.save()

        second = SiteSettings.objects.create(hero_title_ru="Вторая запись")
        self.assertEqual(SiteSettings.objects.count(), 1)
        self.assertEqual(second.pk, first.pk)

    def test_settings_cannot_be_deleted(self):
        with self.assertRaises(NotImplementedError):
            SiteSettings.load().delete()


class OrderingTests(TestCase):
    def test_content_lists_come_back_in_order(self):
        Direction.objects.create(title_ru="Олимпиады", order=2)
        Direction.objects.create(title_ru="Школа РФ", order=0)
        Direction.objects.create(title_ru="Экзамены", order=1)
        self.assertEqual(
            [item.title_ru for item in Direction.objects.all()],
            ["Школа РФ", "Экзамены", "Олимпиады"],
        )

    def test_faq_uses_the_same_ordering(self):
        FaqItem.objects.create(question_ru="Второй", answer_ru="…", order=1)
        FaqItem.objects.create(question_ru="Первый", answer_ru="…", order=0)
        self.assertEqual(FaqItem.objects.first().question_ru, "Первый")


class LeadTests(TestCase):
    def test_lead_is_saved_unprocessed(self):
        lead = Lead.objects.create(
            name="Мария",
            contact="@maria",
            contact_type=ContactType.TELEGRAM,
            grade="9 класс",
            consent=True,
        )
        self.assertFalse(lead.is_processed)
        self.assertIn("@maria", str(lead))
