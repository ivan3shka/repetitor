from django.urls import path

from core import views

urlpatterns = [
    path("", views.index, name="index"),
    path("zayavka/", views.lead_create, name="lead_create"),
    path("privacy/", views.privacy, name="privacy"),
    path("language/", views.set_language, name="set_language"),
    # Вход и пароль
    path("login/", views.LoginView.as_view(), name="login"),
    path("logout/", views.LogoutView.as_view(), name="logout"),
    path(
        "password/change/",
        views.PasswordChangeView.as_view(),
        name="password_change",
    ),
    path(
        "password/reset/<uidb64>/<token>/",
        views.PasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    # Кабинет
    path("cabinet/", views.CabinetHomeView.as_view(), name="cabinet"),
    path("cabinet/schedule/", views.ScheduleView.as_view(), name="schedule"),
    path("cabinet/schedule/past/", views.past_lessons_page, name="past_lessons"),
    path("cabinet/lesson/<int:pk>/", views.LessonView.as_view(), name="lesson"),
    path(
        "cabinet/lesson/<int:pk>/reschedule/",
        views.RescheduleView.as_view(),
        name="reschedule",
    ),
    path("cabinet/lesson/<int:pk>/cancel/", views.lesson_cancel, name="lesson_cancel"),
    path(
        "cabinet/lesson/<int:pk>/undo/",
        views.lesson_undo_cancel,
        name="lesson_undo_cancel",
    ),
    path("cabinet/homework/", views.HomeworkListView.as_view(), name="homework_list"),
    path("cabinet/homework/<int:pk>/", views.HomeworkView.as_view(), name="homework"),
    path("cabinet/feedback/", views.FeedbackView.as_view(), name="feedback"),
    path("cabinet/file/<int:pk>/", views.attachment_download, name="attachment"),
    path("cabinet/review/", views.ReviewView.as_view(), name="review"),
    path("cabinet/profile/", views.ProfileView.as_view(), name="profile"),
    path("cabinet/timezone/", views.detect_timezone, name="detect_timezone"),
    path("cabinet/telegram/", views.telegram_connect, name="telegram_connect"),
    # Кабинет репетитора (§16 ТЗ). Отдельная ветка адресов, а не флаг внутри
    # кабинета ученика: у них не совпадает ни одна страница.
    path("cabinet/tutor/", views.TutorHomeView.as_view(), name="tutor_home"),
    path(
        "cabinet/tutor/students/",
        views.TutorStudentsView.as_view(),
        name="tutor_students",
    ),
    path(
        "cabinet/tutor/students/<int:pk>/",
        views.TutorStudentView.as_view(),
        name="tutor_student",
    ),
    path(
        "cabinet/tutor/students/<int:pk>/password/",
        views.TutorStudentPasswordView.as_view(),
        name="tutor_student_password",
    ),
    path(
        "cabinet/tutor/students/<int:student_pk>/subscription/new/",
        views.TutorSubscriptionView.as_view(),
        name="tutor_subscription_new",
    ),
    path(
        "cabinet/tutor/subscription/<int:pk>/",
        views.TutorSubscriptionView.as_view(),
        name="tutor_subscription",
    ),
    path(
        "cabinet/tutor/subscription/<int:pk>/delete/",
        views.TutorSubscriptionDeleteView.as_view(),
        name="tutor_subscription_delete",
    ),
    path(
        "cabinet/tutor/calendar/",
        views.TutorCalendarView.as_view(),
        name="tutor_calendar",
    ),
    # Уроки глазами репетитора: карточка, перенос, отмена, отметка «проведён»
    # и новый урок по клику на пустое место в календаре (§16 ТЗ). «new» стоит
    # раньше номера нарочно — хотя <int:pk> слово и не поймает, читать так
    # понятнее.
    path(
        "cabinet/tutor/lesson/new/",
        views.TutorLessonCreateView.as_view(),
        name="tutor_lesson_new",
    ),
    path(
        "cabinet/tutor/lesson/<int:pk>/",
        views.TutorLessonView.as_view(),
        name="tutor_lesson",
    ),
    path(
        "cabinet/tutor/lesson/<int:pk>/move/",
        views.TutorLessonMoveView.as_view(),
        name="tutor_lesson_move",
    ),
    path(
        "cabinet/tutor/lesson/<int:pk>/cancel/",
        views.TutorLessonCancelView.as_view(),
        name="tutor_lesson_cancel",
    ),
    path(
        "cabinet/tutor/lesson/<int:pk>/done/",
        views.TutorLessonDoneView.as_view(),
        name="tutor_lesson_done",
    ),
    path(
        "cabinet/tutor/lesson/<int:pk>/undone/",
        views.TutorLessonUndoDoneView.as_view(),
        name="tutor_lesson_undone",
    ),
    # Серии занятий: главное действие при новом ученике (§16 ТЗ). «new»
    # раньше номера — как и у уроков, ради читаемости.
    path(
        "cabinet/tutor/series/new/",
        views.TutorSeriesView.as_view(),
        name="tutor_series_new",
    ),
    path(
        "cabinet/tutor/series/<int:pk>/",
        views.TutorSeriesView.as_view(),
        name="tutor_series",
    ),
    path(
        "cabinet/tutor/series/<int:pk>/stop/",
        views.TutorSeriesStopView.as_view(),
        name="tutor_series_stop",
    ),
    path("cabinet/tutor/chats/", views.TutorChatsView.as_view(), name="tutor_chats"),
    path(
        "cabinet/tutor/chats/<int:pk>/",
        views.TutorChatView.as_view(),
        name="tutor_chat",
    ),
    # Домашки: очередь, новое задание к уроку ученика и карточка задания.
    path(
        "cabinet/tutor/homework/",
        views.TutorHomeworkQueueView.as_view(),
        name="tutor_homework",
    ),
    path(
        "cabinet/tutor/homework/new/<int:pk>/",
        views.TutorHomeworkCreateView.as_view(),
        name="tutor_homework_new",
    ),
    path(
        "cabinet/tutor/homework/<int:pk>/",
        views.TutorHomeworkView.as_view(),
        name="tutor_homework_card",
    ),
    # Расписание: окна недели, исключения и то, что из них получается (§16 ТЗ).
    path(
        "cabinet/tutor/availability/",
        views.TutorAvailabilityView.as_view(),
        name="tutor_availability",
    ),
    path(
        "cabinet/tutor/availability/window/new/",
        views.TutorWindowView.as_view(),
        name="tutor_window_new",
    ),
    path(
        "cabinet/tutor/availability/window/<int:pk>/",
        views.TutorWindowView.as_view(),
        name="tutor_window",
    ),
    path(
        "cabinet/tutor/availability/window/<int:pk>/delete/",
        views.TutorWindowDeleteView.as_view(),
        name="tutor_window_delete",
    ),
    path(
        "cabinet/tutor/availability/exception/new/",
        views.TutorExceptionView.as_view(),
        name="tutor_exception_new",
    ),
    path(
        "cabinet/tutor/availability/exception/<int:pk>/",
        views.TutorExceptionView.as_view(),
        name="tutor_exception",
    ),
    path(
        "cabinet/tutor/availability/exception/<int:pk>/delete/",
        views.TutorExceptionDeleteView.as_view(),
        name="tutor_exception_delete",
    ),
    path(
        "cabinet/tutor/request/<int:pk>/",
        views.TutorResolveView.as_view(),
        name="tutor_resolve",
    ),
    # Страницы направлений: /ru/oge/. Последней строкой, чтобы адрес из админки
    # не мог перекрыть вход или кабинет.
    path("<slug:slug>/", views.direction_page, name="direction"),
]
