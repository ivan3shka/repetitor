"""Архив и удаление ученика. §13 ТЗ."""

import os
import time
from datetime import timedelta
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from core import services
from core.choices import LessonStatus, RequestStatus
from core.models import Attachment, Lesson, Notification, TelegramLinkCode, User
from core.tests.base import MediaTestCase, TestCase
from core.tests.factories import (
    PASSWORD,
    make_hold,
    make_homework,
    make_lesson,
    make_series,
    make_student,
    make_tutor,
    make_upload,
)


class ArchiveStudentTests(TestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(is_staff=True, is_superuser=True)
        self.student = make_student(email="anna@test.local", telegram_id=500)

    def test_schedule_is_freed_and_history_stays(self):
        now = timezone.now()
        series = make_series(self.student, active_from=now.date())
        services.extend_schedule()
        past = make_lesson(
            self.student,
            starts_at_utc=now - timedelta(days=3),
            status=LessonStatus.DONE,
        )
        single = make_lesson(self.student, starts_at_utc=now + timedelta(days=3))
        request = make_hold(single, now + timedelta(days=5))

        self.assertTrue(services.archive_student(self.student))

        series.refresh_from_db()
        single.refresh_from_db()
        request.refresh_from_db()
        past.refresh_from_db()
        self.assertFalse(series.is_active)
        self.assertEqual(single.status, LessonStatus.CANCELLED)
        self.assertEqual(request.status, RequestStatus.REJECTED)
        self.assertEqual(past.status, LessonStatus.DONE)
        services.extend_schedule()
        self.assertFalse(Lesson.objects.filter(status=LessonStatus.PLANNED).exists())

    def test_telegram_is_unlinked_and_the_code_is_dead(self):
        code = services.issue_telegram_code(self.student)
        services.archive_student(self.student)
        self.student.refresh_from_db()
        self.assertIsNone(self.student.telegram_id)
        self.assertFalse(TelegramLinkCode.objects.filter(pk=code.pk).exists())

    def test_an_open_session_is_closed(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("cabinet")).status_code, 200)

        services.archive_student(self.student)

        response = self.client.get(reverse("cabinet"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(self.client.get(reverse("index")).status_code, 200)

    def test_the_tutor_is_not_bothered_with_old_debts(self):
        make_homework(self.student, due_at_utc=timezone.now() - timedelta(days=1))
        self.assertEqual(len(services.overdue_homework()), 1)
        services.archive_student(self.student)
        self.assertEqual(services.overdue_homework(), [])
        self.assertEqual(services.homework_queue().debts, [])
        self.assertEqual(len(services.homework_queue(self.student).debts), 1)

    def test_actions_skip_the_tutor_and_bring_the_student_back(self):
        self.client.force_login(self.tutor)
        url = reverse("admin:core_user_changelist")
        both = [str(self.tutor.pk), str(self.student.pk)]
        make_lesson(self.student)

        response = self.client.post(
            url, {"action": "archive", "_selected_action": both}, follow=True
        )
        self.assertContains(response, "Пропущено: 1")
        self.tutor.refresh_from_db()
        self.student.refresh_from_db()
        self.assertFalse(self.tutor.is_archived)
        self.assertTrue(self.student.is_archived)

        self.client.post(url, {"action": "restore", "_selected_action": both})
        self.client.logout()
        self.assertTrue(self.client.login(email="anna@test.local", password=PASSWORD))
        self.assertEqual(self.client.get(reverse("cabinet")).status_code, 200)
        self.assertFalse(
            Notification.objects.filter(
                user=self.student, seen_at__isnull=True
            ).exists(),
            "старые новости вернувшегося не встречают",
        )


class DeletedFilesTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        self.tutor = make_tutor(is_staff=True, is_superuser=True)
        self.student = make_student(email="anna@test.local")
        services.post_message(self.student, self.student, files=[make_upload()])
        services.save_attachments(
            make_homework(self.student), [make_upload()], uploaded_by=self.tutor
        )
        self.other = make_student(email="boris@test.local")
        services.post_message(self.other, self.other, files=[make_upload()])

    def on_disk(self):
        root = Path(settings.MEDIA_ROOT)
        return {
            str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()
        }

    def test_deleting_a_student_in_the_admin_removes_only_their_files(self):
        self.assertEqual(len(self.on_disk()), 3)
        self.client.force_login(self.tutor)

        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("admin:core_user_delete", args=[self.student.pk]),
                {"post": "yes"},
            )

        self.assertFalse(User.objects.filter(pk=self.student.pk).exists())
        self.assertEqual(self.on_disk(), {Attachment.objects.get().file.name})

    def test_a_rolled_back_deletion_keeps_the_files(self):
        with self.captureOnCommitCallbacks(execute=False):
            self.student.delete()
        self.assertEqual(len(self.on_disk()), 3)

    def test_orphans_are_shown_first_and_deleted_on_request(self):
        folder = Path(settings.MEDIA_ROOT, "attachments")
        old, fresh = folder / "old.pdf", folder / "fresh.pdf"
        for path in (old, fresh):
            path.write_bytes(b"x")
        long_ago = time.time() - 2 * 24 * 60 * 60
        os.utime(old, (long_ago, long_ago))

        out = StringIO()
        call_command("purge_orphan_files", stdout=out)
        self.assertIn("old.pdf", out.getvalue())
        self.assertTrue(old.exists(), "без --delete только показываем")

        call_command("purge_orphan_files", "--delete", stdout=out)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists(), "свежий файл могут загружать прямо сейчас")
        self.assertEqual(len(self.on_disk()), 4)
