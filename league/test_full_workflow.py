"""End-to-end tests: drive the app only through its web pages and forms,
the same way an administrator, co-administrator or player would."""
import re
from collections import Counter
from itertools import product

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import ActivityLog, League, Match, Player, Team
from .scheduling import build_pairings, pack_into_slots
from .services import generate_schedule

PASSWORD = 'Court-Side-4821'
CSRF_RE = re.compile(r'name="csrfmiddlewaretoken" value="([^"]+)"')


class Browser:
    """A client with CSRF checks ON, that submits forms using the token found in the page."""

    def __init__(self):
        self.c = Client(enforce_csrf_checks=True)

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def submit(self, page_url, action_url, data, follow=False):
        page = self.c.get(page_url)
        assert page.status_code == 200, (page_url, page.status_code)
        tokens = CSRF_RE.findall(page.content.decode())
        assert tokens, f'no form token on {page_url}'
        return self.c.post(action_url, {**data, 'csrfmiddlewaretoken': tokens[0]}, follow=follow)

    def login(self, username, password=PASSWORD):
        return self.submit(reverse('login'), reverse('login'), {'username': username, 'password': password})


def messages_of(response):
    return [str(m) for m in response.context['messages']] if response.context else []


class FullSeasonTest(TestCase):
    """One whole season: set up, build the schedule, score it, run playoffs."""

    def setUp(self):
        get_user_model().objects.create_superuser('boss', 'boss@example.com', PASSWORD)
        self.b = Browser()

    def test_full_season_through_the_web_pages(self):
        b = self.b
        r = b.login('boss')
        self.assertEqual(r.status_code, 302, 'admin login failed')

        # --- create a league through the form
        new = reverse('league:league_create')
        r = b.submit(new, new, {
            'name': 'Tuesday Night', 'level': 'beginner', 'division': 'mens', 'season_start': '2027-01-05',
            'num_weeks': 4, 'courts': 4, 'games_per_night': 16, 'start_time': '18:00',
            'minutes_per_game': 20, 'scoring_format': '11', 'playoff_teams': 4,
        })
        league = League.objects.get(name='Tuesday Night')
        self.assertRedirects(r, reverse('league:league_detail', args=[league.pk]))

        # courts over 8 are refused
        r = b.submit(reverse('league:league_edit', args=[league.pk]), reverse('league:league_edit', args=[league.pk]), {
            'name': 'Tuesday Night', 'level': 'beginner', 'division': 'mens', 'season_start': '2027-01-05',
            'num_weeks': 4, 'courts': 9, 'games_per_night': 16, 'start_time': '18:00',
            'minutes_per_game': 20, 'scoring_format': '11', 'playoff_teams': 4,
        })
        self.assertEqual(r.status_code, 200)
        self.assertIn('courts', r.context['form'].errors)

        # --- add players: bulk, then one at a time, then edit one
        players = reverse('league:player_list')
        r = b.submit(players, players, {'level': 'beginner', 'names': (
            'Marcus Hill, M\nDev Patel, M\nSam Ortiz, M\nChris Young, M\n'
            'Jordan Lee, M\nTy Brooks, m\nNate Kim, Male\nAmy Woods, F\n'
        )})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Player.objects.count(), 8)
        r = b.submit(players, players, {'level': 'beginner', 'names': 'no gender here'})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['bulk'].errors)

        add = reverse('league:player_create')
        b.submit(add, add, {'first_name': 'Ray', 'last_name': 'Alvarez', 'gender': 'M', 'level': 'beginner',
                            'email': 'ray@example.com', 'phone': ''})
        b.submit(add, add, {'first_name': 'Pro', 'last_name': 'Player', 'gender': 'M', 'level': 'advanced',
                            'email': '', 'phone': ''})
        ty = Player.objects.get(first_name='Ty')
        edit = reverse('league:player_edit', args=[ty.pk])
        b.submit(edit, edit, {'first_name': 'Tyler', 'last_name': 'Brooks', 'gender': 'M', 'level': 'beginner',
                              'email': '', 'phone': '555-0100'})
        ty.refresh_from_db()
        self.assertEqual((ty.first_name, ty.phone), ('Tyler', '555-0100'))

        # --- teams: the form only offers players that fit, and rejects bad teams
        team_new = reverse('league:team_create', args=[league.pk])
        page = b.get(team_new)
        offered = {p.full_name for p in page.context['form'].fields['players'].queryset}
        self.assertNotIn('Amy Woods', offered, "women must not be offered for a men's team")
        self.assertNotIn('Pro Player', offered, 'advanced players must not be offered for a beginner league')

        ids = {p.first_name: p.pk for p in Player.objects.all()}
        amy = ids['Amy']
        r = b.submit(team_new, team_new, {'name': 'Bad', 'players': [ids['Marcus'], amy]})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Team.objects.filter(name='Bad').exists())
        r = b.submit(team_new, team_new, {'name': 'Solo', 'players': [ids['Marcus']]})
        self.assertIn('players', r.context['form'].errors, 'doubles teams need 2 players')

        teams = [('Dinkers', 'Marcus', 'Dev'), ('Kitchen Kings', 'Sam', 'Chris'),
                 ('Lob Squad', 'Jordan', 'Tyler'), ('Net Rushers', 'Nate', 'Ray')]
        for name, p1, p2 in teams:
            r = b.submit(team_new, team_new, {'name': name, 'players': [ids[p1], ids[p2]], 'add_another': '1'})
            self.assertRedirects(r, team_new)
        self.assertEqual(league.teams.count(), 4)
        r = b.submit(team_new, team_new, {'name': 'dinkers', 'players': []})
        self.assertIn('name', r.context['form'].errors, 'duplicate team name must be refused')
        offered = b.get(team_new).context['form'].fields['players'].queryset
        self.assertFalse(offered.exists(), 'players already on a team must not be offered again')

        # --- generate the 4-week schedule
        detail = reverse('league:league_detail', args=[league.pk])
        r = b.submit(detail, reverse('league:generate', args=[league.pk]), {})
        self.assertRedirects(r, reverse('league:week_detail', args=[league.pk, 1]))
        self.assertEqual(league.weeks.count(), 4)
        for week in league.weeks.all():
            self.assertEqual(week.matches.count(), 16)
            per_team = Counter()
            for m in week.matches.all():
                per_team[m.team1_id] += 1
                per_team[m.team2_id] += 1
            self.assertEqual(set(per_team.values()), {8}, 'each of 4 teams plays 8 of the 16 games')

        # week page shows division, teams, game count, times; staff gets a score box per game
        week1_url = reverse('league:week_detail', args=[league.pk, 1])
        page = b.get(week1_url).content.decode()
        for text in ["Men&#x27;s", 'Dinkers', 'Net Rushers', 'games tonight', '6:00 PM', 'Court 4', 'Play to 11']:
            self.assertIn(text, page)
        self.assertEqual(page.count('name="score1"'), 16)

        # --- score validation
        m = league.weeks.get(number=1).matches.first()
        score_url = reverse('league:match_score', args=[m.pk])
        for s1, s2 in [(11, 10), (9, 5), (15, 11), (11, 11), (-1, 11), ('x', 11), (11, ''), (100, 98)]:
            r = b.submit(week1_url, score_url, {'score1': s1, 'score2': s2})
            m.refresh_from_db()
            self.assertIsNone(m.score1, f'{s1}-{s2} should have been rejected')

        # --- score the whole regular season: alphabetical order decides the winner
        strength = {'Dinkers': 4, 'Kitchen Kings': 3, 'Lob Squad': 2, 'Net Rushers': 1}
        expected = {n: {'w': 0, 'l': 0, 'pf': 0, 'pa': 0} for n in strength}
        for m in Match.objects.filter(league=league).select_related('team1', 'team2', 'week'):
            first_wins = strength[m.team1.name] > strength[m.team2.name]
            s1, s2 = (11, 6) if first_wins else (12, 14)
            r = b.submit(reverse('league:week_detail', args=[league.pk, m.week.number]),
                         reverse('league:match_score', args=[m.pk]), {'score1': s1, 'score2': s2})
            self.assertEqual(r.status_code, 302)
            for team, mine, theirs in ((m.team1.name, s1, s2), (m.team2.name, s2, s1)):
                e = expected[team]
                e['w' if mine > theirs else 'l'] += 1
                e['pf'] += mine
                e['pa'] += theirs
        self.assertFalse(Match.objects.filter(league=league, score1__isnull=True).exists())

        # clearing a score works (both boxes empty)
        m = Match.objects.filter(league=league).first()
        b.submit(week1_url, reverse('league:match_score', args=[m.pk]), {'score1': '', 'score2': ''})
        m.refresh_from_db()
        self.assertIsNone(m.score1)
        b.submit(week1_url, reverse('league:match_score', args=[m.pk]),
                 {'score1': 11 if strength[m.team1.name] > strength[m.team2.name] else 12,
                  'score2': 6 if strength[m.team1.name] > strength[m.team2.name] else 14})

        # --- standings match a hand count
        st = b.get(reverse('league:standings', args=[league.pk])).context['standings']
        self.assertEqual([r['team'].name for r in st], ['Dinkers', 'Kitchen Kings', 'Lob Squad', 'Net Rushers'])
        for row in st:
            e = expected[row['team'].name]
            self.assertEqual((row['wins'], row['losses'], row['points_for'], row['points_against']),
                             (e['w'], e['l'], e['pf'], e['pa']), row['team'].name)

        # --- rebuilding with scores needs the confirm box
        r = b.submit(detail, reverse('league:generate', args=[league.pk]), {})
        self.assertTrue(Match.objects.filter(league=league, score1__isnull=False).exists(),
                        'scores were erased without confirmation')

        # --- playoffs: seed, play semis, final, champion
        bracket = reverse('league:bracket', args=[league.pk])
        b.submit(bracket, reverse('league:bracket_seed', args=[league.pk]), {})
        semis = list(Match.objects.filter(league=league, stage='playoff', bracket_round=1).order_by('bracket_position'))
        self.assertEqual([(s.team1.name, s.team2.name) for s in semis],
                         [('Dinkers', 'Net Rushers'), ('Kitchen Kings', 'Lob Squad')])
        self.assertEqual([(s.seed1, s.seed2) for s in semis], [(1, 4), (2, 3)])
        final = Match.objects.get(league=league, stage='playoff', bracket_round=2)
        r = b.submit(bracket, reverse('league:match_score', args=[final.pk]), {'score1': 11, 'score2': 3})
        final.refresh_from_db()
        self.assertIsNone(final.score1, 'final cannot be scored before both teams are known')

        b.submit(bracket, reverse('league:match_score', args=[semis[0].pk]), {'score1': 11, 'score2': 7})
        b.submit(bracket, reverse('league:match_score', args=[semis[1].pk]), {'score1': 5, 'score2': 11})
        final.refresh_from_db()
        self.assertEqual((final.team1.name, final.team2.name), ('Dinkers', 'Lob Squad'))
        self.assertEqual((final.seed1, final.seed2), (1, 3))
        b.submit(bracket, reverse('league:match_score', args=[final.pk]), {'score1': 9, 'score2': 11})
        page = b.get(bracket)
        self.assertEqual(page.context['champion'].name, 'Lob Squad')
        self.assertIn('Champion: Lob Squad', page.content.decode())

        # changing a semifinal result after the final was played resets the final
        b.submit(bracket, reverse('league:match_score', args=[semis[1].pk]), {'score1': 11, 'score2': 5})
        final.refresh_from_db()
        self.assertEqual(final.team2.name, 'Kitchen Kings')
        self.assertIsNone(final.score1, 'final score must be cleared when a finalist changes')

        # re-seeding with playoff scores needs confirmation
        b.submit(bracket, reverse('league:bracket_seed', args=[league.pk]), {})
        self.assertTrue(Match.objects.filter(league=league, stage='playoff', score1__isnull=False).exists())
        b.submit(bracket, reverse('league:bracket_seed', args=[league.pk]), {'confirm': '1'})
        self.assertFalse(Match.objects.filter(league=league, stage='playoff', score1__isnull=False).exists())

        # --- reducing courts after scheduling does not hide any games
        edit = reverse('league:league_edit', args=[league.pk])
        b.submit(edit, edit, {
            'name': 'Tuesday Night', 'level': 'beginner', 'division': 'mens', 'season_start': '2027-01-05',
            'num_weeks': 4, 'courts': 1, 'games_per_night': 16, 'start_time': '18:00',
            'minutes_per_game': 20, 'scoring_format': '11', 'playoff_teams': 4,
        })
        self.assertEqual(b.get(week1_url).content.decode().count('name="score1"'), 16)

        # rebuild with confirm: 1 court means 16 back-to-back slots
        b.submit(detail, reverse('league:generate', args=[league.pk]), {'confirm': '1'})
        self.assertFalse(Match.objects.filter(league=league, score1__isnull=False).exists())
        self.assertEqual(Match.objects.filter(league=league, week__number=1).values('slot').distinct().count(), 16)

        # --- player lookup tells a player their league, level, division and team
        page = Client().get(reverse('league:player_lookup'), {'q': 'tyler brooks'}).content.decode()
        for text in ['Tyler Brooks', 'Beginner', 'Tuesday Night', 'Men&#x27;s', 'Lob Squad', 'Jordan Lee']:
            self.assertIn(text, page)

        # --- delete a team, then the league
        lob = Team.objects.get(name='Lob Squad')
        url = reverse('league:team_delete', args=[lob.pk])
        b.submit(url, url, {})
        self.assertFalse(Team.objects.filter(pk=lob.pk).exists())
        self.assertFalse(Match.objects.filter(team1=lob).exists())
        url = reverse('league:league_delete', args=[league.pk])
        b.submit(url, url, {})
        self.assertFalse(League.objects.filter(pk=league.pk).exists())

        # player delete from the edit page
        pro = Player.objects.get(first_name='Pro')
        url = reverse('league:player_edit', args=[pro.pk])
        b.submit(url, url, {'delete': '1'})
        self.assertFalse(Player.objects.filter(pk=pro.pk).exists())

        # every action above was recorded
        log = b.get(reverse('league:activity')).content.decode()
        for text in ['Created league', 'Added 8 Beginner players', 'Added team', 'Generated 4-week schedule',
                     'Score ', 'Cleared score', 'Seeded 4-team playoff', 'Removed team', 'Deleted league']:
            self.assertIn(text, log)

        # logout
        r = b.submit(reverse('league:dashboard'), reverse('logout'), {})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(b.get(reverse('league:player_list')).status_code, 302)


class AdminAccountsTest(TestCase):
    def setUp(self):
        self.boss = get_user_model().objects.create_superuser('boss', 'boss@example.com', PASSWORD)

    def test_co_admins(self):
        b = Browser()
        b.login('boss')
        admins = reverse('league:admins')
        r = b.submit(admins, admins, {'username': 'sam', 'password1': PASSWORD, 'password2': PASSWORD})
        self.assertEqual(r.status_code, 302)
        r = b.submit(admins, admins, {'username': 'weak', 'password1': '123', 'password2': '123'})
        self.assertEqual(r.status_code, 200, 'weak password must be refused')

        # the co-admin logs in with a password and has full rights, including adding co-admins
        sam = Browser()
        self.assertEqual(sam.login('sam').status_code, 302)
        new = reverse('league:league_create')
        sam.submit(new, new, {
            'name': 'Mixed Thursday', 'level': 'intermediate', 'division': 'mixed', 'season_start': '2027-01-07',
            'num_weeks': 4, 'courts': 8, 'games_per_night': 16, 'start_time': '19:00',
            'minutes_per_game': 15, 'scoring_format': '15', 'playoff_teams': 2,
        })
        self.assertTrue(League.objects.filter(name='Mixed Thursday').exists())
        sam.submit(admins, admins, {'username': 'kim', 'password1': PASSWORD, 'password2': PASSWORD})
        self.assertTrue(get_user_model().objects.get(username='kim').is_staff)
        self.assertEqual(sam.get(reverse('admin:index')).status_code, 200, 'co-admin can open /admin/ too')

        # co-admins cannot switch off the main admin or themselves; they can disable another co-admin
        sam.submit(admins, reverse('league:admin_toggle', args=[self.boss.pk]), {})
        self.boss.refresh_from_db()
        self.assertTrue(self.boss.is_active)
        kim = get_user_model().objects.get(username='kim')
        sam.submit(admins, reverse('league:admin_toggle', args=[kim.pk]), {})
        kim.refresh_from_db()
        self.assertFalse(kim.is_active)
        self.assertEqual(Browser().login('kim').status_code, 200, 'disabled co-admin must not log in')

        # a wrong password is refused
        self.assertEqual(Browser().login('boss', 'wrong').status_code, 200)
        self.assertTrue(ActivityLog.objects.filter(user__username='sam', message__contains='Created league').exists())


class AccessControlTest(TestCase):
    def setUp(self):
        league = League.objects.create(name='L', level='beginner', division='scramble', playoff_teams=2)
        for i in range(3):
            t = Team.objects.create(league=league, name=f'T{i}')
            t.players.add(Player.objects.create(first_name=f'P{i}', last_name='Z', gender='MF'[i % 2], level='beginner'))
        generate_schedule(league)
        self.league = league
        self.match = league.matches.first()
        self.team = league.teams.first()
        get_user_model().objects.create_user('player', password=PASSWORD)  # an ordinary, non-admin account

    def staff_urls(self):
        pk = self.league.pk
        return [
            ('get', reverse('league:league_create')), ('get', reverse('league:league_edit', args=[pk])),
            ('get', reverse('league:league_delete', args=[pk])), ('post', reverse('league:generate', args=[pk])),
            ('get', reverse('league:team_create', args=[pk])), ('get', reverse('league:team_edit', args=[self.team.pk])),
            ('get', reverse('league:team_delete', args=[self.team.pk])),
            ('post', reverse('league:match_score', args=[self.match.pk])),
            ('post', reverse('league:bracket_seed', args=[pk])), ('get', reverse('league:player_list')),
            ('get', reverse('league:player_create')), ('get', reverse('league:admins')),
            ('get', reverse('league:activity')),
        ]

    def test_visitors_and_non_admins_cannot_change_anything(self):
        non_admin = Client()
        non_admin.login(username='player', password=PASSWORD)
        for client in (Client(), non_admin):
            for method, url in self.staff_urls():
                r = getattr(client, method)(url, {'score1': 11, 'score2': 0})
                self.assertEqual(r.status_code, 302, url)
                self.assertTrue(r.url.startswith(reverse('login')), url)
        self.match.refresh_from_db()
        self.assertIsNone(self.match.score1)
        self.assertEqual(self.league.matches.count(), 16 * 4, 'schedule must not have been rebuilt')
        self.assertTrue(self.league.matches.filter(pk=self.match.pk).exists())

    def test_public_pages_work_without_login(self):
        pk = self.league.pk
        for url in [
            reverse('league:dashboard'), reverse('league:planner'), reverse('league:player_lookup'),
            reverse('league:player_lookup') + '?q=p1', reverse('league:league_detail', args=[pk]),
            reverse('league:week_detail', args=[pk, 1]), reverse('league:week_detail', args=[pk, 4]),
            reverse('league:standings', args=[pk]), reverse('league:bracket', args=[pk]), reverse('login'), '/',
        ]:
            self.assertEqual(Client().get(url).status_code, 200, url)
        self.assertEqual(Client().get(reverse('league:week_detail', args=[pk, 9])).status_code, 404)
        self.assertEqual(Client().get(reverse('league:league_detail', args=[999])).status_code, 404)

    def test_post_only_actions_and_safe_redirects(self):
        admin = get_user_model().objects.create_superuser('boss', 'b@example.com', PASSWORD)
        c = Client()
        c.force_login(admin)
        self.assertEqual(c.get(reverse('league:generate', args=[self.league.pk])).status_code, 405)
        r = c.post(reverse('league:match_score', args=[self.match.pk]),
                   {'score1': 11, 'score2': 4, 'next': 'https://evil.example.com/'})
        self.assertFalse(r.url.startswith('http'), 'must not redirect to another site')


class PlannerTest(TestCase):
    def test_planner_answers(self):
        url = reverse('league:planner')
        r = Client().get(url, {'players': 16, 'players_per_team': 2, 'courts': 4, 'games': 16,
                               'minutes_per_game': 20, 'start_time': '18:00'})
        res = r.context['result']
        self.assertEqual((res['teams'], res['games'], res['courts_used'], res['games_min'], res['games_max']),
                         (8, 16, 4, 4, 4))
        self.assertEqual(res['end_time'].strftime('%H:%M'), '19:20')
        r = Client().get(url, {'players': 15, 'players_per_team': 2, 'courts': 9, 'games': 16,
                               'minutes_per_game': 20, 'start_time': '18:00'})
        self.assertIn('courts', r.context['form'].errors, 'more than 8 courts must be refused')
        r = Client().get(url, {'players': 15, 'players_per_team': 2, 'courts': 8, 'games': 16,
                               'minutes_per_game': 20, 'start_time': '18:00'})
        self.assertEqual(r.context['result']['leftover'], 1)
        self.assertContains(r, 'will sit empty')


class DivisionRulesTest(TestCase):
    def test_each_division(self):
        admin = get_user_model().objects.create_superuser('boss', 'b@example.com', PASSWORD)
        c = Client()
        c.force_login(admin)
        m1, m2 = (Player.objects.create(first_name=n, last_name='M', gender='M', level='advanced') for n in 'AB')
        f1, f2 = (Player.objects.create(first_name=n, last_name='F', gender='F', level='advanced') for n in 'CD')
        cases = {
            'womens': ([[f1.pk, f2.pk]], [[f1.pk, m1.pk]]),
            'mixed': ([[m1.pk, f1.pk]], [[m1.pk, m2.pk], [f1.pk, f2.pk]]),
            'scramble': ([[m1.pk], [m1.pk, f1.pk], [m1.pk, m2.pk, f1.pk, f2.pk]], []),
        }
        for division, (good, bad) in cases.items():
            league = League.objects.create(name=division, level='advanced', division=division)
            url = reverse('league:team_create', args=[league.pk])
            for i, ids in enumerate(bad):
                c.post(url, {'name': f'bad{i}', 'players': ids})
                self.assertFalse(league.teams.filter(name=f'bad{i}').exists(), (division, ids))
            for i, ids in enumerate(good):
                c.post(url, {'name': f'good{i}', 'players': ids})
                self.assertTrue(league.teams.filter(name=f'good{i}').exists(), (division, ids))
                league.teams.all().delete()

    def test_timed_games_and_other_targets(self):
        from .scheduling import validate_score
        self.assertIsNone(validate_score(15, 13, '15'))
        self.assertIsNotNone(validate_score(11, 5, '15'))
        self.assertIsNone(validate_score(21, 19, '21'))
        self.assertIsNone(validate_score(4, 2, 'timed'))


class ScheduleStressTest(TestCase):
    """Every team count 2-12, every court count 1-8, several game totals."""

    def test_schedule_rules_hold_for_all_combinations(self):
        for teams, courts, games in product(range(2, 13), range(1, 9), (1, 6, 12, 16, 24, 40)):
            rounds = build_pairings(teams, games)
            self.assertEqual(sum(len(r) for r in rounds), games)
            slots = pack_into_slots(rounds, courts)
            self.assertEqual(sum(len(s) for s in slots), games)
            for slot in slots:
                self.assertLessEqual(len(slot), courts)
                playing = [t for pair in slot for t in pair]
                self.assertEqual(len(playing), len(set(playing)), (teams, courts, games))
                self.assertTrue(all(a != b for a, b in slot))
            counts = Counter(t for r in rounds for p in r for t in p)
            per_team = [counts.get(t, 0) for t in range(teams)]
            self.assertLessEqual(max(per_team) - min(per_team), 1, f'unfair: {teams} teams, {games} games')

    def test_multi_week_same_opponents(self):
        for teams in (3, 5, 6, 8):
            league = League.objects.create(name=f'L{teams}', level='beginner', division='scramble',
                                           num_weeks=4, courts=3, games_per_night=16)
            for i in range(teams):
                Team.objects.create(league=league, name=f'T{i}')
            generate_schedule(league)
            base = None
            for week in league.weeks.all():
                pairs = Counter(frozenset((m.team1_id, m.team2_id)) for m in week.matches.all())
                base = base or pairs
                self.assertEqual(pairs, base, f'{teams} teams, week {week.number}')
                self.assertTrue(all(m.court <= 3 for m in week.matches.all()))
