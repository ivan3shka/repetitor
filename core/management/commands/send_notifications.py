"""Разбор очереди уведомлений. Раздел 10 ТЗ.

Задача из crontab, раз в пять минут. Делает два дела подряд:

1. ставит в очередь то, чему подошло время, — напоминания об уроках, о сроке
   домашки и утреннюю сводку репетитору;
2. отправляет всё, что в очереди лежит.

Второй запуск ничего не дублирует: у события есть ключ, а у отправленного
уведомления — статус. Если бот в этот момент лежал, уведомление останется
в очереди и уйдёт следующим заходом.
"""

import logging

from django.core.management.base import BaseCommand

from core import services, telegram

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Поставить назревшие уведомления в очередь и разобрать её"

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=services.BATCH,
            help="Сколько уведомлений отправить за один заход",
        )

    def handle(self, *args, **options):
        try:
            queued = services.enqueue_due_reminders()
        except Exception:
            # Не собрались напоминания — уже лежащее в очереди всё равно должно
            # уйти, и в том числе сообщение об этом самом сбое.
            logger.exception("Не удалось поставить напоминания в очередь")
            queued = 0
        stats = services.deliver_pending(
            telegram.send_message, limit=options["limit"]
        )

        # Пишем всегда: cron перенаправляет вывод в логи контейнера, и по нему
        # видно, что задача вообще запускается.
        self.stdout.write(
            "Поставлено в очередь: {queued}. Отправлено: {sent}, "
            "плашкой в кабинете: {cabinet}, ждут повтора: {retry}, "
            "устарело: {failed}, сорвалось: {crashed}, "
            "не успели: {skipped}.".format(
                queued=queued,
                sent=stats["sent"],
                cabinet=stats["cabinet"],
                retry=stats["retry"],
                failed=stats["failed"],
                crashed=stats["crashed"],
                skipped=stats["skipped"],
            )
        )
