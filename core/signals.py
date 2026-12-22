"""Сигналы приложения.

Здесь только проводка: сама логика живёт в services.py. Сигнал нужен потому,
что учеников заводят из разных мест — админка, шелл, тесты, — и полагаться
на то, что каждое из них не забудет позвать нужную функцию, нельзя.
"""

from django.contrib.auth.signals import user_logged_in
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from core import services
from core.models import Attachment, User


@receiver(post_save, sender=User, dispatch_uid="core.ensure_student_profile")
def ensure_student_profile(sender, instance, **kwargs):
    """У каждого ученика должен быть профиль, кто бы его ни создал."""
    services.ensure_student_profile(instance)


@receiver(user_logged_in, dispatch_uid="core.reset_login_attempts")
def reset_login_attempts(sender, request, user, **kwargs):
    """Вошёл — значит это не перебор: обнуляем неудачи по этому логину.

    Иначе человек, вспомнивший пароль с пятой попытки, запирал бы сам себя
    (§13 ТЗ). Сигнал, а не вьюха: дверей две, сайт и админка.
    """
    services.reset_login_attempts(user.email)


@receiver(post_delete, sender=Attachment, dispatch_uid="core.delete_attachment_file")
def delete_attachment_file(sender, instance, **kwargs):
    """Строка удалена — удаляем и файл: сам Django его на диске оставляет.

    Срабатывает и при каскаде: удалили ученика — ушли его лента, домашки и все
    файлы при них (§13 ТЗ, удаление по запросу). Ждём конца транзакции: если
    она откатится, строка вернётся, а стёртый файл уже нет.
    """
    file = instance.file
    if file:
        transaction.on_commit(lambda: file.storage.delete(file.name))
