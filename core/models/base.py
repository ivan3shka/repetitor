"""Общие кусочки, из которых собираются модели."""

from django.db import models
from django.utils import timezone


class UtcDatetimeCheckMixin(models.Model):
    """Отклоняет наивный datetime (без часового пояса) при сохранении.

    В базе всё время в UTC. Django при USE_TZ=True на наивное значение только
    ругается предупреждением в лог и всё равно его сохраняет, домысливая пояс
    из настроек. Нам это не подходит: «17:00 непонятно чьё» — источник самых
    неприятных багов в расписании. Поэтому проверяем сами и падаем сразу.

    Модель перечисляет свои поля времени в ``utc_datetime_fields``.

    Важно: проверка живёт в ``save()``, а мимо него ходят многие,
    и там наивное время пройдёт молча:

    * ``bulk_create()`` и ``bulk_update()`` — пишут в базу напрямую;
    * ``QuerySet.update()`` — тоже минует save();
    * ``loaddata`` и миграции — грузят данные в обход модели.

    В этих местах пояс придётся проверять руками. Обычные ``create()``
    и ``obj.save()`` защищены, а именно ими мы и пользуемся.
    """

    utc_datetime_fields: tuple[str, ...] = ()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        for field_name in self.utc_datetime_fields:
            value = getattr(self, field_name, None)
            if value is not None and timezone.is_naive(value):
                raise ValueError(
                    f"{type(self).__name__}.{field_name}: нужен datetime с часовым "
                    f"поясом (храним UTC), а пришло наивное значение {value!r}. "
                    f"Используй timezone.now() или явно укажи пояс."
                )
        return super().save(*args, **kwargs)
