"""Редактируемый контент лендинга. Раздел 4 ТЗ.

Переводы — явными полями _ru / _es, отдельную библиотеку не подключаем.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.choices import CredentialSection, Currency, Role


class SortableItem(models.Model):
    """Общий порядок сортировки для всех списков лендинга."""

    order = models.PositiveIntegerField(_("Порядок"), default=0, db_index=True)

    class Meta:
        abstract = True
        ordering = ["order", "id"]


class SiteSettings(models.Model):
    """Настройки сайта в единственном экземпляре."""

    owner_name = models.CharField(
        _("Имя в шапке"),
        max_length=100,
        blank=True,
        help_text=_("Показывается в шапке сайта и в футере"),
    )

    hero_title_ru = models.CharField(_("Заголовок обложки (RU)"), max_length=200)
    hero_title_es = models.CharField(
        _("Заголовок обложки (ES)"), max_length=200, blank=True
    )
    hero_subtitle_ru = models.TextField(_("Подзаголовок обложки (RU)"), blank=True)
    hero_subtitle_es = models.TextField(_("Подзаголовок обложки (ES)"), blank=True)
    hero_photo = models.ImageField(
        _("Фото на обложке"), upload_to="site/", blank=True
    )
    hero_cta_text_ru = models.CharField(
        _("Текст кнопки (RU)"), max_length=100, blank=True
    )
    hero_cta_text_es = models.CharField(
        _("Текст кнопки (ES)"), max_length=100, blank=True
    )

    about_title_ru = models.CharField(_("Заголовок «Обо мне» (RU)"), max_length=200, blank=True)
    about_title_es = models.CharField(_("Заголовок «Обо мне» (ES)"), max_length=200, blank=True)
    about_text_ru = models.TextField(_("Текст «Обо мне» (RU)"), blank=True)
    about_text_es = models.TextField(_("Текст «Обо мне» (ES)"), blank=True)
    about_photo = models.ImageField(_("Фото в «Обо мне»"), upload_to="site/", blank=True)

    price_hour_usd = models.DecimalField(
        _("Цена за академический час, USD"), max_digits=8, decimal_places=2, default=0
    )
    price_note_ru = models.CharField(
        _("Примечание к цене (RU)"), max_length=255, blank=True
    )
    price_note_es = models.CharField(
        _("Примечание к цене (ES)"), max_length=255, blank=True
    )

    # Акция: временная цена вместо обычной. Обычная остаётся в направлениях и
    # после срока возвращается на сайт сама, поэтому перечёркнутая цена честная.
    promo_price = models.DecimalField(
        _("Цена по акции, ₽"),
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=_(
            "Заменит на сайте все цены в рублях, которые выше неё. Пусто — акции нет"
        ),
    )
    promo_until = models.DateField(
        _("Последний день акции"),
        null=True,
        blank=True,
        help_text=_(
            "В полночь по Москве сайт сам вернёт обычную цену. "
            "Перечёркнутой показываем только цену, которая потом правда будет"
        ),
    )
    promo_title_ru = models.CharField(
        _("Название акции (RU)"), max_length=60, blank=True
    )
    promo_title_es = models.CharField(
        _("Название акции (ES)"), max_length=60, blank=True
    )
    promo_note_ru = models.CharField(
        _("Условия акции (RU)"), max_length=255, blank=True
    )
    promo_note_es = models.CharField(
        _("Условия акции (ES)"), max_length=255, blank=True
    )

    whatsapp_number = models.CharField(_("WhatsApp"), max_length=32, blank=True)
    telegram_username = models.CharField(_("Telegram"), max_length=64, blank=True)
    instagram_url = models.URLField(_("Instagram"), blank=True)
    # В России WhatsApp и Telegram открываются не у всех, нужен запасной путь.
    vk_url = models.URLField(
        _("ВКонтакте"), blank=True, help_text=_("Ссылка вида https://vk.com/имя")
    )
    contact_email = models.EmailField(
        _("Почта для связи"), blank=True, help_text=_("Видна всем на сайте")
    )

    is_accepting_students = models.BooleanField(
        _("Идёт набор"),
        default=True,
        help_text=_("Снять галочку — формы заявки на сайте спрячутся"),
    )

    tutor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        limit_choices_to={"role": Role.TUTOR},
        related_name="+",
        verbose_name=_("Репетитор"),
        help_text=_(
            "Чей это сайт: кому уходят уведомления и в чьём поясе заданы "
            "окна доступности. Пусто — берётся единственный репетитор в базе."
        ),
    )

    class Meta:
        verbose_name = _("Настройки сайта")
        verbose_name_plural = _("Настройки сайта")

    def __str__(self):
        return "Настройки сайта"

    def clean(self):
        # Скидка без конца — это уже не скидка, а неправда в рекламе.
        if self.promo_price is not None and self.promo_until is None:
            raise ValidationError({"promo_until": _("Укажите, до какого дня акция")})

    def save(self, *args, **kwargs):
        # Запись всегда одна: жёстко держим pk=1, сколько бы раз ни сохраняли.
        self.pk = 1
        # objects.create() требует именно вставки, а строка с pk=1 уже есть —
        # снимаем это требование, чтобы вместо ошибки вышло обновление.
        kwargs["force_insert"] = False
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        # Настройки удалять нечего — без них лендинг не отрисуется.
        raise NotImplementedError("Настройки сайта удалять нельзя")

    @classmethod
    def load(cls):
        """Достать настройки, создав пустые при первом обращении."""
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj


class CredentialItem(SortableItem):
    """Строчка в списке образования и опыта."""

    section = models.CharField(
        _("Раздел"),
        max_length=20,
        choices=CredentialSection.choices,
        default=CredentialSection.EDUCATION,
    )
    text_ru = models.CharField(_("Текст (RU)"), max_length=255)
    text_es = models.CharField(_("Текст (ES)"), max_length=255, blank=True)
    period = models.CharField(
        _("Период"), max_length=50, blank=True, help_text=_("Например «2018–2023»")
    )

    class Meta(SortableItem.Meta):
        verbose_name = _("Образование и опыт")
        verbose_name_plural = _("Образование и опыт")

    def __str__(self):
        return self.text_ru


class Direction(SortableItem):
    """Направление: строка в «С чем помогаю» и, если задан адрес, своя страница.

    Отдельная страница нужна, чтобы родителю девятиклассника дать ссылку только
    про ОГЭ, со своими ценой и вопросами, а не про всё сразу.
    """

    title_ru = models.CharField(_("Заголовок (RU)"), max_length=200)
    title_es = models.CharField(_("Заголовок (ES)"), max_length=200, blank=True)
    text_ru = models.TextField(_("Текст (RU)"), blank=True)
    text_es = models.TextField(_("Текст (ES)"), blank=True)
    icon = models.CharField(
        _("Иконка"), max_length=50, blank=True, help_text=_("Имя иконки или эмодзи")
    )

    # null, а не пустая строка: пустых адресов может быть много, а одинаковых нет.
    slug = models.SlugField(
        _("Адрес страницы"),
        max_length=50,
        unique=True,
        null=True,
        blank=True,
        help_text=_("Например «oge» — страница /ru/oge/. Пусто — страницы нет"),
    )
    page_title_ru = models.CharField(
        _("Заголовок страницы (RU)"), max_length=200, blank=True
    )
    page_title_es = models.CharField(
        _("Заголовок страницы (ES)"), max_length=200, blank=True
    )
    page_subtitle_ru = models.TextField(_("Подзаголовок (RU)"), blank=True)
    page_subtitle_es = models.TextField(_("Подзаголовок (ES)"), blank=True)
    page_text_ru = models.TextField(
        _("Что делаем на занятиях (RU)"),
        blank=True,
        help_text=_("Строки, начатые с дефиса, станут списком"),
    )
    page_text_es = models.TextField(_("Что делаем на занятиях (ES)"), blank=True)

    price_hour = models.DecimalField(
        _("Цена за академический час"),
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=_("Пусто — берётся общая цена из настроек сайта"),
    )
    price_currency = models.CharField(
        _("Валюта"), max_length=3, choices=Currency.choices, default=Currency.USD
    )
    price_note_ru = models.CharField(
        _("Примечание к цене (RU)"), max_length=255, blank=True
    )
    price_note_es = models.CharField(
        _("Примечание к цене (ES)"), max_length=255, blank=True
    )

    class Meta(SortableItem.Meta):
        verbose_name = _("Направление")
        verbose_name_plural = _("Направления")

    def __str__(self):
        return self.title_ru


class FaqItem(SortableItem):
    """Вопрос-ответ в аккордеоне."""

    direction = models.ForeignKey(
        Direction,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="faq_items",
        verbose_name=_("Направление"),
        help_text=_("Вопрос только для страницы направления. Пусто — для всех страниц"),
    )
    question_ru = models.CharField(_("Вопрос (RU)"), max_length=255)
    question_es = models.CharField(_("Вопрос (ES)"), max_length=255, blank=True)
    answer_ru = models.TextField(_("Ответ (RU)"))
    answer_es = models.TextField(_("Ответ (ES)"), blank=True)

    class Meta(SortableItem.Meta):
        verbose_name = _("Вопрос и ответ")
        verbose_name_plural = _("Вопросы и ответы")

    def __str__(self):
        return self.question_ru


class GalleryPhoto(SortableItem):
    """Фото для галереи. Раздел необязательный."""

    image = models.ImageField(_("Изображение"), upload_to="gallery/")
    caption_ru = models.CharField(_("Подпись (RU)"), max_length=255, blank=True)
    caption_es = models.CharField(_("Подпись (ES)"), max_length=255, blank=True)

    class Meta(SortableItem.Meta):
        verbose_name = _("Фото в галерее")
        verbose_name_plural = _("Фото в галерее")

    def __str__(self):
        return self.caption_ru or f"Фото #{self.pk}"
