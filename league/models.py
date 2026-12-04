from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from .scheduling import MAX_COURTS


class Level(models.TextChoices):
    BEGINNER = 'beginner', 'Beginner'
    INTERMEDIATE = 'intermediate', 'Intermediate'
    ADVANCED = 'advanced', 'Advanced'


class Division(models.TextChoices):
    MENS = 'mens', "Men's"
    WOMENS = 'womens', "Women's"
    MIXED = 'mixed', 'Mixed'
    SCRAMBLE = 'scramble', 'Scramble (7 on 7)'


class Gender(models.TextChoices):
    MALE = 'M', 'Male'
    FEMALE = 'F', 'Female'


class ScoringFormat(models.TextChoices):
    TO_11 = '11', 'Play to 11, win by 2'
    TO_15 = '15', 'Play to 15, win by 2'
    TO_21 = '21', 'Play to 21, win by 2'
    TIMED = 'timed', 'Timed game (leader wins when time is called)'


class Player(models.Model):
    first_name = models.CharField(max_length=50)
    last_name = models.CharField(max_length=50)
    gender = models.CharField(max_length=1, choices=Gender.choices)
    level = models.CharField(max_length=20, choices=Level.choices)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['last_name', 'first_name']

    @property
    def full_name(self):
        return f'{self.first_name} {self.last_name}'.strip()

    def __str__(self):
        return self.full_name


class League(models.Model):
    PLAYOFF_CHOICES = [(0, 'No playoffs'), (2, 'Top 2 (final only)'), (4, 'Top 4'), (8, 'Top 8')]

    name = models.CharField(max_length=100)
    level = models.CharField(max_length=20, choices=Level.choices)
    division = models.CharField(max_length=20, choices=Division.choices)
    season_start = models.DateField(default=date.today, help_text='Date of week 1.')
    num_weeks = models.PositiveSmallIntegerField(
        'Weeks', default=4, validators=[MinValueValidator(1), MaxValueValidator(12)],
        help_text='Week 1 is copied to every week: same opponents, shuffled order.',
    )
    courts = models.PositiveSmallIntegerField(
        default=4, validators=[MinValueValidator(1), MaxValueValidator(MAX_COURTS)],
        help_text=f'Maximum {MAX_COURTS}.',
    )
    games_per_night = models.PositiveSmallIntegerField(
        default=16, validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text='Total games played across all courts each night.',
    )
    start_time = models.TimeField(default=time(18, 0))
    minutes_per_game = models.PositiveSmallIntegerField(
        default=20, validators=[MinValueValidator(5), MaxValueValidator(90)],
        help_text='Time block for each game, including changeover.',
    )
    scoring_format = models.CharField(max_length=10, choices=ScoringFormat.choices, default=ScoringFormat.TO_11)
    playoff_teams = models.PositiveSmallIntegerField(choices=PLAYOFF_CHOICES, default=4)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f'{self.name} ({self.get_level_display()} · {self.get_division_display()})'

    def slot_start(self, slot):
        start = datetime.combine(date.today(), self.start_time)
        return (start + timedelta(minutes=self.minutes_per_game * slot)).time()


class Team(models.Model):
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='teams')
    name = models.CharField(max_length=60)
    players = models.ManyToManyField(Player, related_name='teams', blank=True)

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['league', 'name'], name='unique_team_name_per_league')]

    def __str__(self):
        return self.name


class Week(models.Model):
    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='weeks')
    number = models.PositiveSmallIntegerField()
    date = models.DateField()

    class Meta:
        ordering = ['number']
        constraints = [models.UniqueConstraint(fields=['league', 'number'], name='unique_week_per_league')]

    def __str__(self):
        return f'Week {self.number}'


class Match(models.Model):
    class Stage(models.TextChoices):
        REGULAR = 'regular', 'Regular season'
        PLAYOFF = 'playoff', 'Playoff'

    league = models.ForeignKey(League, on_delete=models.CASCADE, related_name='matches')
    week = models.ForeignKey(Week, on_delete=models.CASCADE, related_name='matches', null=True, blank=True)
    stage = models.CharField(max_length=10, choices=Stage.choices, default=Stage.REGULAR)
    slot = models.PositiveSmallIntegerField(default=0, help_text='Time slot within the night (0 = first).')
    court = models.PositiveSmallIntegerField(null=True, blank=True)
    team1 = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='+', null=True, blank=True)
    team2 = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='+', null=True, blank=True)
    score1 = models.PositiveSmallIntegerField(null=True, blank=True)
    score2 = models.PositiveSmallIntegerField(null=True, blank=True)
    # playoff bracket position
    bracket_round = models.PositiveSmallIntegerField(null=True, blank=True)
    bracket_position = models.PositiveSmallIntegerField(null=True, blank=True)
    seed1 = models.PositiveSmallIntegerField(null=True, blank=True)
    seed2 = models.PositiveSmallIntegerField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['slot', 'court']
        verbose_name_plural = 'matches'

    def __str__(self):
        return f'{self.team1 or "TBD"} vs {self.team2 or "TBD"}'

    @property
    def is_complete(self):
        return self.score1 is not None and self.score2 is not None

    @property
    def winner(self):
        if not self.is_complete:
            return None
        return self.team1 if self.score1 > self.score2 else self.team2

    @property
    def start_time(self):
        return self.league.slot_start(self.slot)


class ActivityLog(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    league = models.ForeignKey(League, on_delete=models.SET_NULL, null=True, blank=True)
    message = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.message
