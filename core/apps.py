from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"

    def ready(self):
        # Импорт ради побочного эффекта: он подписывает обработчики.
        from core import signals  # noqa: F401
