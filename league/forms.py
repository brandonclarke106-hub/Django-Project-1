from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import Division, Gender, League, Level, Player, Team
from .scheduling import MAX_COURTS


class LeagueForm(forms.ModelForm):
    class Meta:
        model = League
        fields = [
            'name', 'level', 'division', 'season_start', 'num_weeks', 'courts',
            'games_per_night', 'start_time', 'minutes_per_game', 'scoring_format', 'playoff_teams',
        ]
        widgets = {
            'season_start': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'start_time': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
        }


class PlayerForm(forms.ModelForm):
    class Meta:
        model = Player
        fields = ['first_name', 'last_name', 'gender', 'level', 'email', 'phone']


class BulkPlayerForm(forms.Form):
    level = forms.ChoiceField(choices=Level.choices)
    names = forms.CharField(
        label='Players',
        widget=forms.Textarea(attrs={'rows': 8, 'placeholder': 'Jamie Smith, M\nAlex Jones, F\n...'}),
        help_text='One player per line: full name, then M or F.',
    )

    def clean_names(self):
        players, errors = [], []
        for n, line in enumerate(self.cleaned_data['names'].splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            name, _, gender = line.rpartition(',')
            gender = gender.strip().upper()[:1]
            parts = name.split()
            if gender not in ('M', 'F') or not parts:
                errors.append(f'Line {n} ("{line}") should look like "First Last, M".')
                continue
            players.append((parts[0], ' '.join(parts[1:]), gender))
        if errors:
            raise forms.ValidationError(errors)
        if not players:
            raise forms.ValidationError('Enter at least one player.')
        return players


def team_composition_errors(league, players):
    """Check a team against the league's level and division rules."""
    errors = []
    wrong_level = [p.full_name for p in players if p.level != league.level]
    if wrong_level:
        errors.append(f'Not {league.get_level_display()} level: {", ".join(wrong_level)}.')
    genders = {p.gender for p in players}
    if league.division == Division.MENS and genders - {Gender.MALE}:
        errors.append("Men's division teams can only have male players.")
    elif league.division == Division.WOMENS and genders - {Gender.FEMALE}:
        errors.append("Women's division teams can only have female players.")
    elif league.division == Division.MIXED and genders != {Gender.MALE, Gender.FEMALE}:
        errors.append('Mixed division teams need at least one man and one woman.')
    if league.division != Division.SCRAMBLE and len(players) < 2:
        errors.append('Doubles teams need at least 2 players.')
    return errors


class TeamForm(forms.ModelForm):
    class Meta:
        model = Team
        fields = ['name', 'players']
        widgets = {'players': forms.CheckboxSelectMultiple}

    def __init__(self, *args, league, **kwargs):
        super().__init__(*args, **kwargs)
        self.league = league
        qs = Player.objects.filter(level=league.level)
        if league.division == Division.MENS:
            qs = qs.filter(gender=Gender.MALE)
        elif league.division == Division.WOMENS:
            qs = qs.filter(gender=Gender.FEMALE)
        taken = Team.players.through.objects.filter(team__league=league)
        if self.instance.pk:
            taken = taken.exclude(team=self.instance)
        self.fields['players'].queryset = qs.exclude(pk__in=taken.values('player_id'))
        self.fields['players'].help_text = (
            f'Only {league.get_level_display()} players not already on a team in this league are listed.'
        )

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        clash = Team.objects.filter(league=self.league, name__iexact=name).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError('Another team in this league already has that name.')
        return name

    def clean_players(self):
        players = list(self.cleaned_data['players'])
        errors = team_composition_errors(self.league, players)
        if errors:
            raise forms.ValidationError(errors)
        return self.cleaned_data['players']


class PlannerForm(forms.Form):
    players = forms.IntegerField(min_value=2, max_value=400, initial=16, label='Number of players')
    players_per_team = forms.IntegerField(min_value=1, max_value=8, initial=2, label='Players per team')
    courts = forms.IntegerField(min_value=1, max_value=MAX_COURTS, initial=4, label=f'Courts (max {MAX_COURTS})')
    games = forms.IntegerField(min_value=1, max_value=100, initial=16, label='Games per night')
    minutes_per_game = forms.IntegerField(min_value=5, max_value=90, initial=20, label='Minutes per game')
    start_time = forms.TimeField(
        initial='18:00', widget=forms.TimeInput(attrs={'type': 'time'}, format='%H:%M')
    )


class CoAdminForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        fields = ('username', 'first_name', 'last_name', 'email')
