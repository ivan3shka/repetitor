"""Абонементы: одна новая таблица, существующие не меняются. §17 ТЗ."""

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0015_academic_hour'),
    ]

    operations = [
        migrations.CreateModel(
            name='Subscription',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('lessons', models.PositiveSmallIntegerField(validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(200)], verbose_name='Оплачено занятий')),
                ('starts_on', models.DateField(help_text='Дата в календаре репетитора', verbose_name='Считать уроки с')),
                ('next_payment_on', models.DateField(blank=True, null=True, verbose_name='Следующая оплата')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Создан')),
                ('student', models.ForeignKey(limit_choices_to={'role': 'student'}, on_delete=django.db.models.deletion.CASCADE, related_name='subscriptions', to=settings.AUTH_USER_MODEL, verbose_name='Ученик')),
            ],
            options={
                'verbose_name': 'Абонемент',
                'verbose_name_plural': 'Абонементы',
                'ordering': ['student', 'starts_on'],
                'constraints': [models.UniqueConstraint(fields=('student', 'starts_on'), name='subscription_unique_start'), models.CheckConstraint(condition=models.Q(('lessons__gte', 1)), name='subscription_has_lessons')],
            },
        ),
    ]
