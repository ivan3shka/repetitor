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
    # Кабинет
    path("cabinet/", views.CabinetHomeView.as_view(), name="cabinet"),
    path("cabinet/schedule/", views.ScheduleView.as_view(), name="schedule"),
    path("cabinet/lesson/<int:pk>/", views.LessonView.as_view(), name="lesson"),
    path("cabinet/profile/", views.ProfileView.as_view(), name="profile"),
    path("cabinet/timezone/", views.detect_timezone, name="detect_timezone"),
]
