"""Defines URL patterns for MainApp."""
from django.urls import path

from . import views

app_name = 'MainApp'
urlpatterns = [
    # Home page
    path('', views.index, name='index'),
]
