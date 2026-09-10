"""Сигналы приложения.

Здесь только проводка: сама логика живёт в services.py. Сигнал нужен потому,
что учеников заводят из разных мест — админка, шелл, тесты, — и полагаться
на то, что каждое из них не забудет позвать нужную функцию, нельзя.
"""

from django.db.models.signals import post_save
from django.dispatch import receiver

from core import services
from core.models import User


@receiver(post_save, sender=User, dispatch_uid="core.ensure_student_profile")
def ensure_student_profile(sender, instance, **kwargs):
    """У каждого ученика должен быть профиль, кто бы его ни создал."""
    services.ensure_student_profile(instance)
