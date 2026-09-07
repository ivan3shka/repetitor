from django.urls import path

from core import views

urlpatterns = [
    path("", views.index, name="index"),
    path("zayavka/", views.lead_create, name="lead_create"),
    path("privacy/", views.privacy, name="privacy"),
]
