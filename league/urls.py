from django.urls import path

from . import views

app_name = 'league'
urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('planner/', views.planner, name='planner'),
    path('find/', views.player_lookup, name='player_lookup'),
    path('new/', views.league_form, name='league_create'),
    path('<int:pk>/', views.league_detail, name='league_detail'),
    path('<int:pk>/edit/', views.league_form, name='league_edit'),
    path('<int:pk>/delete/', views.league_delete, name='league_delete'),
    path('<int:pk>/generate/', views.generate, name='generate'),
    path('<int:pk>/week/<int:number>/', views.week_detail, name='week_detail'),
    path('<int:pk>/standings/', views.standings, name='standings'),
    path('<int:pk>/bracket/', views.bracket, name='bracket'),
    path('<int:pk>/bracket/seed/', views.bracket_seed, name='bracket_seed'),
    path('<int:league_pk>/teams/new/', views.team_form, name='team_create'),
    path('teams/<int:pk>/edit/', views.team_form, name='team_edit'),
    path('teams/<int:pk>/delete/', views.team_delete, name='team_delete'),
    path('match/<int:pk>/score/', views.match_score, name='match_score'),
    path('players/', views.player_list, name='player_list'),
    path('players/new/', views.player_form, name='player_create'),
    path('players/<int:pk>/edit/', views.player_form, name='player_edit'),
    path('admins/', views.admins, name='admins'),
    path('admins/<int:pk>/toggle/', views.admin_toggle, name='admin_toggle'),
    path('activity/', views.activity, name='activity'),
]
