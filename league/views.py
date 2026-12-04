from datetime import date, datetime, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.models import Group, Permission
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .forms import (
    BulkPlayerForm, CoAdminForm, LeagueForm, PlannerForm, PlayerForm, TeamForm,
    team_composition_errors,
)
from .models import ActivityLog, Division, League, Level, Match, Player, Team
from .scheduling import bracket_round_name, plan, validate_score
from .services import advance_winner, compute_standings, generate_schedule, seed_playoffs

CO_ADMIN_GROUP = 'Co-administrators'


def is_staff(user):
    return user.is_authenticated and user.is_active and user.is_staff


staff_required = user_passes_test(is_staff, login_url='login')


def log(request, message, league=None):
    ActivityLog.objects.create(
        user=request.user if request.user.is_authenticated else None, league=league, message=message[:255]
    )


def safe_next(request, fallback):
    nxt = request.POST.get('next') or request.GET.get('next')
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return nxt
    return fallback


def league_plan(league, team_count):
    summary = plan(team_count, league.courts, league.games_per_night, league.minutes_per_game)
    summary['end_time'] = league.slot_start(summary['slots'])
    return summary


# ---------------------------------------------------------------- public pages

def dashboard(request):
    leagues = list(League.objects.annotate(team_count=Count('teams')))
    levels = []
    for level, level_label in Level.choices:
        divisions = [
            {'label': div_label, 'leagues': [lg for lg in leagues if lg.level == level and lg.division == div]}
            for div, div_label in Division.choices
        ]
        levels.append({'value': level, 'label': level_label, 'divisions': divisions})
    return render(request, 'league/dashboard.html', {'levels': levels, 'league_count': len(leagues)})


def planner(request):
    form = PlannerForm(request.GET or None)
    result = None
    if form.is_valid():
        d = form.cleaned_data
        teams, leftover = divmod(d['players'], d['players_per_team'])
        result = plan(teams, d['courts'], d['games'], d['minutes_per_game'])
        start = datetime.combine(date.today(), d['start_time'])
        result['start_time'] = d['start_time']
        result['end_time'] = (start + timedelta(minutes=result['minutes'])).time()
        result['leftover'] = leftover
        result['players_per_team'] = d['players_per_team']
    return render(request, 'league/planner.html', {'form': form, 'result': result})


def player_lookup(request):
    q = request.GET.get('q', '').strip()
    results = []
    if q:
        players = Player.objects.all()
        for word in q.split():
            players = players.filter(Q(first_name__icontains=word) | Q(last_name__icontains=word))
        for player in players[:25]:
            entries = []
            for team in player.teams.select_related('league').prefetch_related('players'):
                matches = (
                    Match.objects.filter(Q(team1=team) | Q(team2=team))
                    .select_related('week', 'team1', 'team2', 'league')
                    .order_by('-stage', 'week__number', 'bracket_round', 'slot')  # regular season first
                )
                rows = []
                for m in matches:
                    mine_first = m.team1_id == team.pk
                    rows.append({
                        'match': m,
                        'opponent': m.team2 if mine_first else m.team1,
                        'mine': m.score1 if mine_first else m.score2,
                        'theirs': m.score2 if mine_first else m.score1,
                        'won': m.winner is not None and m.winner.pk == team.pk,
                    })
                entries.append({'team': team, 'rows': rows})
            results.append({'player': player, 'entries': entries})
    return render(request, 'league/player_lookup.html', {'q': q, 'results': results})


def league_detail(request, pk):
    league = get_object_or_404(League, pk=pk)
    teams = list(league.teams.prefetch_related('players'))
    for team in teams:
        team.problems = team_composition_errors(league, list(team.players.all()))
    weeks = league.weeks.annotate(
        total=Count('matches'), scored=Count('matches', filter=Q(matches__score1__isnull=False))
    )
    return render(request, 'league/league_detail.html', {
        'league': league,
        'teams': teams,
        'weeks': weeks,
        'summary': league_plan(league, len(teams)),
        'has_scores': league.matches.filter(score1__isnull=False).exists(),
        'player_count': sum(t.players.count() for t in teams),
    })


def week_detail(request, pk, number):
    league = get_object_or_404(League, pk=pk)
    week = get_object_or_404(league.weeks, number=number)
    matches = list(week.matches.select_related('team1', 'team2', 'league'))
    slot_count = max((m.slot for m in matches), default=-1) + 1
    by_cell = {(m.slot, m.court): m for m in matches}
    # if courts were reduced after the schedule was built, still show every game
    court_count = max([league.courts] + [m.court or 0 for m in matches])
    grid = [
        {
            'time': league.slot_start(s),
            'cells': [by_cell.get((s, c)) for c in range(1, court_count + 1)],
        }
        for s in range(slot_count)
    ]
    teams = league.teams.prefetch_related('players')
    games_per_team = {t.pk: 0 for t in teams}
    for m in matches:
        games_per_team[m.team1_id] = games_per_team.get(m.team1_id, 0) + 1
        games_per_team[m.team2_id] = games_per_team.get(m.team2_id, 0) + 1
    for t in teams:
        t.games_tonight = games_per_team.get(t.pk, 0)
    return render(request, 'league/week_detail.html', {
        'league': league,
        'week': week,
        'grid': grid,
        'courts': range(1, court_count + 1),
        'court_count': court_count,
        'teams': teams,
        'game_count': len(matches),
        'scored': sum(1 for m in matches if m.is_complete),
        'end_time': league.slot_start(slot_count),
        'prev_week': league.weeks.filter(number=number - 1).first(),
        'next_week': league.weeks.filter(number=number + 1).first(),
    })


def standings(request, pk):
    league = get_object_or_404(League, pk=pk)
    remaining = league.matches.filter(stage=Match.Stage.REGULAR, score1__isnull=True).count()
    return render(request, 'league/standings.html', {
        'league': league, 'standings': compute_standings(league), 'remaining': remaining,
    })


def bracket(request, pk):
    league = get_object_or_404(League, pk=pk)
    matches = list(
        league.matches.filter(stage=Match.Stage.PLAYOFF)
        .select_related('team1', 'team2', 'league').order_by('bracket_round', 'bracket_position')
    )
    total_rounds = max((m.bracket_round for m in matches), default=0)
    rounds = [
        {'name': bracket_round_name(r, total_rounds), 'matches': [m for m in matches if m.bracket_round == r]}
        for r in range(1, total_rounds + 1)
    ]
    final = rounds[-1]['matches'][0] if rounds else None
    return render(request, 'league/bracket.html', {
        'league': league,
        'rounds': rounds,
        'champion': final.winner if final else None,
        'remaining': league.matches.filter(stage=Match.Stage.REGULAR, score1__isnull=True).count(),
        'playoff_scores': any(m.is_complete for m in matches),
    })


# ---------------------------------------------------------------- admin pages

@staff_required
def league_form(request, pk=None):
    league = get_object_or_404(League, pk=pk) if pk else None
    form = LeagueForm(request.POST or None, instance=league)
    if request.method == 'POST' and form.is_valid():
        league = form.save()
        log(request, f'{"Updated" if pk else "Created"} league "{league.name}"', league)
        if pk:
            messages.success(request, 'League saved. Regenerate the schedule if you changed courts, games or weeks.')
        else:
            messages.success(request, 'League created. Next, add teams.')
        return redirect('league:league_detail', pk=league.pk)
    title = f'Edit {league.name}' if league else 'New league'
    return render(request, 'league/form.html', {'form': form, 'title': title, 'league': league})


@staff_required
def league_delete(request, pk):
    league = get_object_or_404(League, pk=pk)
    if request.method == 'POST':
        log(request, f'Deleted league "{league.name}"')
        league.delete()
        messages.success(request, 'League deleted.')
        return redirect('league:dashboard')
    return render(request, 'league/confirm_delete.html', {
        'object': league, 'what': 'league', 'league': league,
        'warning': 'All teams, schedules and scores in it will be removed.',
    })


@staff_required
def team_form(request, league_pk=None, pk=None):
    team = get_object_or_404(Team, pk=pk) if pk else None
    league = team.league if team else get_object_or_404(League, pk=league_pk)
    form = TeamForm(request.POST or None, instance=team, league=league)
    if request.method == 'POST' and form.is_valid():
        team = form.save(commit=False)
        team.league = league
        team.save()
        form.save_m2m()
        log(request, f'{"Updated" if pk else "Added"} team "{team.name}"', league)
        messages.success(request, f'Team "{team.name}" saved.')
        if 'add_another' in request.POST:
            return redirect('league:team_create', league_pk=league.pk)
        return redirect('league:league_detail', pk=league.pk)
    title = f'Edit team {team.name}' if team else f'Add a team to {league.name}'
    return render(request, 'league/team_form.html', {'form': form, 'title': title, 'league': league, 'team': team})


@staff_required
def team_delete(request, pk):
    team = get_object_or_404(Team, pk=pk)
    league = team.league
    if request.method == 'POST':
        log(request, f'Removed team "{team.name}"', league)
        team.delete()
        messages.success(request, 'Team removed. Regenerate the schedule so it is no longer included.')
        return redirect('league:league_detail', pk=league.pk)
    return render(request, 'league/confirm_delete.html', {
        'object': team, 'what': 'team', 'league': league,
        'warning': 'Any games this team has on the schedule will be removed as well.',
    })


@staff_required
@require_POST
def generate(request, pk):
    league = get_object_or_404(League, pk=pk)
    team_count = league.teams.count()
    if team_count < 2:
        messages.error(request, 'Add at least 2 teams before generating a schedule.')
        return redirect('league:league_detail', pk=pk)
    if league.matches.filter(score1__isnull=False).exists() and not request.POST.get('confirm'):
        messages.error(request, 'Scores have already been entered. Tick the box to confirm you want to erase them.')
        return redirect('league:league_detail', pk=pk)
    created = generate_schedule(league)
    log(request, f'Generated {league.num_weeks}-week schedule ({created} games)', league)
    messages.success(
        request, f'Schedule built: {league.games_per_night} games a night for {league.num_weeks} week(s).'
    )
    return redirect('league:week_detail', pk=pk, number=1)


@staff_required
@require_POST
def match_score(request, pk):
    match = get_object_or_404(Match.objects.select_related('league', 'team1', 'team2', 'week'), pk=pk)
    league = match.league
    fallback = (
        reverse('league:week_detail', args=[league.pk, match.week.number]) if match.week
        else reverse('league:bracket', args=[league.pk])
    )
    back = safe_next(request, fallback)
    if match.team1 is None or match.team2 is None:
        messages.error(request, 'Both teams must be known before a score can be entered.')
        return redirect(back)
    raw1, raw2 = request.POST.get('score1', '').strip(), request.POST.get('score2', '').strip()
    if not raw1 and not raw2:
        match.score1 = match.score2 = None
        match.save()
        advance_winner(match)
        log(request, f'Cleared score: {match}', league)
        messages.info(request, f'Score cleared for {match}.')
        return redirect(back)
    try:
        s1, s2 = int(raw1), int(raw2)
    except ValueError:
        messages.error(request, f'{match}: scores must be whole numbers for both teams.')
        return redirect(back)
    error = validate_score(s1, s2, league.scoring_format)
    if error:
        messages.error(request, f'{match}: {error}')
        return redirect(back)
    match.score1, match.score2 = s1, s2
    match.save()
    advance_winner(match)
    where = f'week {match.week.number}' if match.week else 'playoffs'
    log(request, f'Score {match.team1} {s1} - {s2} {match.team2} ({where})', league)
    messages.success(request, f'Saved: {match.team1} {s1} – {s2} {match.team2}.')
    return redirect(back)


@staff_required
@require_POST
def bracket_seed(request, pk):
    league = get_object_or_404(League, pk=pk)
    playoff_scores = league.matches.filter(stage=Match.Stage.PLAYOFF, score1__isnull=False).exists()
    if playoff_scores and not request.POST.get('confirm'):
        messages.error(request, 'Playoff scores exist. Tick the box to confirm re-seeding the bracket.')
        return redirect('league:bracket', pk=pk)
    try:
        seed_playoffs(league)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        log(request, f'Seeded {league.playoff_teams}-team playoff bracket from standings', league)
        messages.success(request, 'Bracket seeded from the current standings.')
    return redirect('league:bracket', pk=pk)


@staff_required
def player_list(request):
    level = request.GET.get('level', '')
    players = Player.objects.prefetch_related('teams__league')
    if level:
        players = players.filter(level=level)
    bulk = BulkPlayerForm(request.POST or None, initial={'level': level or Level.BEGINNER})
    if request.method == 'POST' and bulk.is_valid():
        lvl = bulk.cleaned_data['level']
        new = [Player(first_name=f, last_name=l, gender=g, level=lvl) for f, l, g in bulk.cleaned_data['names']]
        Player.objects.bulk_create(new)
        log(request, f'Added {len(new)} {Level(lvl).label} players')
        messages.success(request, f'Added {len(new)} players.')
        return redirect(f'{request.path}?level={lvl}')
    return render(request, 'league/player_list.html', {
        'players': players, 'bulk': bulk, 'level': level, 'levels': Level.choices,
    })


@staff_required
def player_form(request, pk=None):
    player = get_object_or_404(Player, pk=pk) if pk else None
    form = PlayerForm(request.POST or None, instance=player)
    if request.method == 'POST':
        if 'delete' in request.POST and player:
            log(request, f'Deleted player {player}')
            player.delete()
            messages.success(request, 'Player deleted.')
            return redirect('league:player_list')
        if form.is_valid():
            player = form.save()
            log(request, f'{"Updated" if pk else "Added"} player {player}')
            messages.success(request, f'{player} saved.')
            return redirect('league:player_list')
    title = f'Edit {player}' if player else 'Add a player'
    return render(request, 'league/form.html', {'form': form, 'title': title, 'player': player})


def co_admin_group():
    group, created = Group.objects.get_or_create(name=CO_ADMIN_GROUP)
    if created:
        perms = Permission.objects.filter(content_type__app_label__in=['league', 'auth'])
        group.permissions.set(perms)
    return group


@staff_required
def admins(request):
    User = get_user_model()
    form = CoAdminForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save(commit=False)
        user.is_staff = True
        user.save()
        user.groups.add(co_admin_group())
        log(request, f'Added co-administrator "{user.username}"')
        messages.success(request, f'Co-administrator "{user.username}" can now log in.')
        return redirect('league:admins')
    staff = User.objects.filter(is_staff=True).order_by('-is_superuser', 'username')
    return render(request, 'league/admins.html', {'form': form, 'staff': staff})


@staff_required
@require_POST
def admin_toggle(request, pk):
    User = get_user_model()
    user = get_object_or_404(User, pk=pk, is_staff=True)
    if user.is_superuser or user == request.user:
        messages.error(request, 'The main administrator and your own account cannot be switched off here.')
    else:
        user.is_active = not user.is_active
        user.save(update_fields=['is_active'])
        state = 'Re-enabled' if user.is_active else 'Disabled'
        log(request, f'{state} co-administrator "{user.username}"')
        messages.success(request, f'{state} {user.username}.')
    return redirect('league:admins')


@staff_required
def activity(request):
    entries = ActivityLog.objects.select_related('user', 'league')[:300]
    return render(request, 'league/activity.html', {'entries': entries})
