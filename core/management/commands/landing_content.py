"""Перенести тексты лендинга с одной машины на другую.

На новом сервере лендинг пустой, а набирать его в админке второй раз — лишняя
работа. Команда складывает тексты в JSON и читает их обратно:

    landing_content save > landing-content.json
    landing_content load < landing-content.json

Фотографии и репетитора не переносит: файлы лежат в media, а аккаунт на
каждой машине свой. Ученики, заявки и отзывы в файл не попадают.
"""

import json
import sys

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models, transaction

from core.models import CredentialItem, Direction, FaqItem, SiteSettings

LISTS = {"credentials": CredentialItem, "directions": Direction, "faq": FaqItem}


def text_fields(model):
    """Поля, которые переносим: без ключей, связей и файлов."""
    skip = (models.AutoField, models.ForeignKey, models.FileField)
    return [f.name for f in model._meta.fields if not isinstance(f, skip)]


def dump(item):
    return {name: getattr(item, name) for name in text_fields(type(item))}


def save_landing():
    content = {"settings": dump(SiteSettings.load())}
    for key, model in LISTS.items():
        content[key] = [dump(item) for item in model.objects.all()]
    # Вопрос помнит направление по адресу страницы: номера в базах разные.
    for row, item in zip(content["faq"], FaqItem.objects.select_related("direction")):
        row["direction"] = item.direction.slug if item.direction else None
    return content


def fill(item, row):
    for name in text_fields(type(item)):
        if name in row:
            setattr(item, name, row[name])
    item.full_clean()
    item.save()


@transaction.atomic
def load_landing(content):
    """Заменить тексты целиком. Ошибка в данных — в базе ничего не меняется."""
    fill(SiteSettings.load(), content["settings"])

    FaqItem.objects.all().delete()
    CredentialItem.objects.all().delete()
    # Направления с адресом обновляем на месте: на них ссылаются заявки.
    slugs = [row["slug"] for row in content["directions"] if row.get("slug")]
    Direction.objects.exclude(slug__in=slugs).delete()

    pages = {item.slug: item for item in Direction.objects.all()}
    for row in content["directions"]:
        item = pages.get(row.get("slug")) or Direction()
        fill(item, row)
        if item.slug:
            pages[item.slug] = item
    for row in content["credentials"]:
        fill(CredentialItem(), row)
    for row in content["faq"]:
        slug = row.get("direction")
        fill(FaqItem(direction=pages[slug] if slug else None), row)


class Command(BaseCommand):
    help = "Сохраняет тексты лендинга в JSON или загружает их из JSON"

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["save", "load"])

    def handle(self, *args, **options):
        if options["action"] == "save":
            self.stdout.write(
                json.dumps(
                    save_landing(), cls=DjangoJSONEncoder, ensure_ascii=False, indent=2
                )
            )
            return
        try:
            load_landing(json.load(sys.stdin))
        except (KeyError, TypeError, AttributeError, ValueError, ValidationError) as error:
            raise CommandError(f"Файл не подходит, база не изменилась: {error!r}")
        self.stdout.write(self.style.SUCCESS("Тексты лендинга загружены."))
