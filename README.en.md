<div align="center">

<img src="core/static/core/mark.svg" width="72" alt="">

# Math and computer science tutor website

Landing page, student area, tutor area and a Telegram bot sharing one set of rules.

[![Checks](https://github.com/ivan3shka/repetitor/actions/workflows/check.yml/badge.svg)](https://github.com/ivan3shka/repetitor/actions/workflows/check.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-1F3FC4)
![Django 5.2](https://img.shields.io/badge/Django-5.2-1F3FC4)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-1F3FC4)
![aiogram 3](https://img.shields.io/badge/aiogram-3-1F3FC4)

[Русский](README.md) · **English**

</div>

![Landing page](docs/images/landing.png)

The tutor teaches students in different countries: two languages, different time
zones, rescheduling, homework and chat. This project keeps it all in one place.
Students use the browser or Telegram and see the same data.

## Features

- **Landing page** in Russian and Spanish. All content is edited in the admin, and
  new enquiries go straight to the tutor's Telegram.
- **Student area:** schedule in the student's own time zone, rescheduling and
  cancelling, homework with files, chat, reviews.
- **Tutor area:** a "Today" screen, calendar, chats, students, availability.
- **Telegram bot:** homework photos, schedule, rescheduling inside the chat, replies
  to students, reminders and a morning summary.

| Student area | Tutor area |
|---|---|
| ![Student home](docs/images/student.png) | ![Tutor's "Today" screen](docs/images/tutor.png) |

<sub>Screenshots use demo data. All people are fictional.</sub>

## How it is built

Django 5.2, PostgreSQL 16, HTMX, Tailwind and aiogram 3 in Docker Compose. `web`,
`bot` and `cron` run from one image. Views and bot handlers only call functions in
`core/services.py`, so the site and the chat follow the same rules.

- **Slot races.** Availability is checked again inside a locking transaction, with a
  [two-thread test](core/tests/test_reschedule.py) to prove it.
- **Durable notifications.** Events go to a queue table. If Telegram is down, delivery
  is retried for about a day, then the message is shown in the student area.
- **Time zones.** The database stores UTC only; a weekly lesson keeps its time in the
  student's zone.
- **Student files.** Served only after a permission check. Location data is stripped
  from photos.
- **Security.** Strict Content Security Policy, rate limits, and 404 for anything that
  belongs to someone else.
- **Backups.** Encrypted daily, with a weekly trial restore.

## Run it

You only need Docker.

```bash
git clone https://github.com/ivan3shka/repetitor.git
cd repetitor
cp .env.example .env
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py seed_demo
```

Open <http://localhost:8000>. Demo logins, created only with `DEBUG=1`:
`tutor@example.com` and `anna@example.com`, password `demo12345`.

`./scripts/check.sh` builds everything and runs about 900 tests. GitHub Actions runs
the same script on every change.

Code comments, commit messages and the [documents](docs) are in Russian.
