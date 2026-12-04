"""Create a sample Beginner Men's league (4 teams, 16 games, 4 courts, 4 weeks)."""
from django.core.management.base import BaseCommand

from league.models import Division, Gender, League, Level, Player, Team
from league.services import generate_schedule

NAMES = [
    'Marcus Hill', 'Dev Patel', 'Sam Ortiz', 'Chris Young',
    'Jordan Lee', 'Ty Brooks', 'Nate Kim', 'Ray Alvarez',
]


class Command(BaseCommand):
    help = "Create a demo Beginner Men's league with 4 teams and a 4-week schedule."

    def handle(self, *args, **options):
        league = League.objects.create(
            name='Demo Tuesday Night', level=Level.BEGINNER, division=Division.MENS,
            courts=4, games_per_night=16, num_weeks=4,
        )
        players = [
            Player.objects.create(first_name=n.split()[0], last_name=n.split()[1],
                                  gender=Gender.MALE, level=Level.BEGINNER)
            for n in NAMES
        ]
        for i, team_name in enumerate(['Dinkers', 'Kitchen Kings', 'Lob Squad', 'Net Rushers']):
            team = Team.objects.create(league=league, name=team_name)
            team.players.set(players[i * 2:i * 2 + 2])
        games = generate_schedule(league)
        self.stdout.write(self.style.SUCCESS(f'Created "{league.name}" (id {league.pk}) with {games} games.'))
