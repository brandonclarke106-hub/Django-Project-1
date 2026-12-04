from django.contrib import admin

from .models import ActivityLog, League, Match, Player, Team, Week


@admin.register(Player)
class PlayerAdmin(admin.ModelAdmin):
    list_display = ('last_name', 'first_name', 'gender', 'level', 'email')
    list_filter = ('level', 'gender')
    search_fields = ('first_name', 'last_name', 'email')


class TeamInline(admin.TabularInline):
    model = Team
    extra = 0
    fields = ('name',)


@admin.register(League)
class LeagueAdmin(admin.ModelAdmin):
    list_display = ('name', 'level', 'division', 'courts', 'games_per_night', 'num_weeks', 'season_start')
    list_filter = ('level', 'division')
    inlines = [TeamInline]


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ('name', 'league')
    list_filter = ('league',)
    filter_horizontal = ('players',)


@admin.register(Match)
class MatchAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'league', 'week', 'stage', 'slot', 'court', 'score1', 'score2')
    list_filter = ('league', 'stage')


admin.site.register(Week)


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'user', 'league', 'message')
    list_filter = ('user', 'league')
