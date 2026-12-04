"""Database operations: building schedules, standings and playoff brackets."""
import math
from datetime import timedelta

from django.db import transaction

from .models import Match, Week
from .scheduling import BRACKET_SEEDS, build_pairings, pack_into_slots, shuffled_rounds


@transaction.atomic
def generate_schedule(league):
    """(Re)build every week of the league. Week 1 is the base night; later
    weeks have the same matchups in a different order. Removes old matches,
    including any playoff bracket."""
    teams = list(league.teams.order_by('pk'))
    league.matches.all().delete()
    league.weeks.all().delete()
    rounds = build_pairings(len(teams), league.games_per_night)
    created = 0
    for number in range(1, league.num_weeks + 1):
        week = Week.objects.create(
            league=league, number=number, date=league.season_start + timedelta(weeks=number - 1)
        )
        week_rounds = rounds if number == 1 else shuffled_rounds(rounds, seed=f'{league.pk}-{number}')
        slots = pack_into_slots(week_rounds, league.courts)
        matches = [
            Match(league=league, week=week, slot=s, court=c + 1, team1=teams[a], team2=teams[b])
            for s, slot in enumerate(slots)
            for c, (a, b) in enumerate(slot)
        ]
        Match.objects.bulk_create(matches)
        created += len(matches)
    return created


def compute_standings(league):
    rows = {
        t.pk: {'team': t, 'played': 0, 'wins': 0, 'losses': 0, 'points_for': 0, 'points_against': 0}
        for t in league.teams.prefetch_related('players')
    }
    matches = league.matches.filter(
        stage=Match.Stage.REGULAR, score1__isnull=False, score2__isnull=False
    )
    for m in matches:
        for team_id, mine, theirs in ((m.team1_id, m.score1, m.score2), (m.team2_id, m.score2, m.score1)):
            row = rows.get(team_id)
            if row is None:
                continue
            row['played'] += 1
            row['points_for'] += mine
            row['points_against'] += theirs
            row['wins' if mine > theirs else 'losses'] += 1
    standings = list(rows.values())
    for row in standings:
        row['diff'] = row['points_for'] - row['points_against']
        row['win_pct'] = row['wins'] / row['played'] if row['played'] else 0
    # Rank: wins, then point differential, then points scored
    standings.sort(key=lambda r: (-r['wins'], -r['diff'], -r['points_for'], r['team'].name.lower()))
    for i, row in enumerate(standings, start=1):
        row['rank'] = i
    return standings


@transaction.atomic
def seed_playoffs(league):
    size = league.playoff_teams
    standings = compute_standings(league)
    if size < 2:
        raise ValueError('This league has playoffs turned off. Edit the league to choose a bracket size.')
    if len(standings) < size:
        raise ValueError(f'The bracket needs {size} teams but the league only has {len(standings)}.')
    seeds = [row['team'] for row in standings[:size]]
    league.matches.filter(stage=Match.Stage.PLAYOFF).delete()
    total_rounds = int(math.log2(size))
    for rnd in range(1, total_rounds + 1):
        for pos in range(size // 2 ** rnd):
            m = Match(league=league, stage=Match.Stage.PLAYOFF, bracket_round=rnd, bracket_position=pos)
            if rnd == 1:
                s1, s2 = BRACKET_SEEDS[size][pos]
                m.team1, m.team2, m.seed1, m.seed2 = seeds[s1 - 1], seeds[s2 - 1], s1, s2
            m.save()


def advance_winner(match):
    """Move a playoff winner into the next round. If an earlier result is
    changed, later results that depended on it are cleared."""
    if match.stage != Match.Stage.PLAYOFF:
        return
    nxt = Match.objects.filter(
        league=match.league_id, stage=Match.Stage.PLAYOFF,
        bracket_round=match.bracket_round + 1, bracket_position=match.bracket_position // 2,
    ).first()
    if nxt is None:
        return
    winner = match.winner
    seed = None
    if winner is not None:
        seed = match.seed1 if winner.pk == match.team1_id else match.seed2
    side = '1' if match.bracket_position % 2 == 0 else '2'
    if getattr(nxt, f'team{side}_id') == (winner.pk if winner else None):
        return
    setattr(nxt, f'team{side}', winner)
    setattr(nxt, f'seed{side}', seed)
    nxt.score1 = nxt.score2 = None
    nxt.save()
    advance_winner(nxt)
