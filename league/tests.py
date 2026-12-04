from collections import Counter

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Division, Gender, League, Level, Match, Player, Team
from .scheduling import build_pairings, pack_into_slots, plan, round_robin_rounds, validate_score
from .services import compute_standings, generate_schedule, seed_playoffs


class SchedulingTests(TestCase):
    def test_round_robin_everyone_meets_once(self):
        for n in range(2, 11):
            pairs = [frozenset(p) for r in round_robin_rounds(n) for p in r]
            self.assertEqual(len(pairs), n * (n - 1) // 2)
            self.assertEqual(len(set(pairs)), len(pairs))

    def test_four_teams_can_play_sixteen_games(self):
        rounds = build_pairings(4, 16)
        self.assertEqual(sum(len(r) for r in rounds), 16)
        counts = Counter(t for r in rounds for p in r for t in p)
        self.assertEqual(set(counts.values()), {8})

    def test_slots_respect_courts_and_no_double_booking(self):
        for teams, courts in [(4, 4), (8, 3), (10, 8), (7, 2)]:
            slots = pack_into_slots(build_pairings(teams, 20), courts)
            for slot in slots:
                self.assertLessEqual(len(slot), courts)
                flat = [t for p in slot for t in p]
                self.assertEqual(len(flat), len(set(flat)))

    def test_plan_warns_about_empty_courts_and_uneven_games(self):
        result = plan(4, 8, 15, 20)
        self.assertTrue(any('sit empty' in w for w in result['warnings']))
        self.assertTrue(any("can't be split evenly" in w for w in result['warnings']))
        self.assertEqual(plan(4, 2, 16, 20)['slots'], 8)

    def test_score_validation(self):
        self.assertIsNone(validate_score(11, 7, '11'))
        self.assertIsNone(validate_score(13, 11, '11'))
        self.assertIsNotNone(validate_score(11, 10, '11'))   # must win by 2
        self.assertIsNotNone(validate_score(9, 5, '11'))     # didn't reach 11
        self.assertIsNotNone(validate_score(15, 11, '11'))   # game should have ended at 11
        self.assertIsNotNone(validate_score(8, 8, 'timed'))  # no ties
        self.assertIsNone(validate_score(8, 6, 'timed'))


class LeagueFlowTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('boss', 'b@example.com', 'pw-12345-xyz')
        self.league = League.objects.create(
            name='Tuesday', level=Level.BEGINNER, division=Division.MENS,
            courts=4, games_per_night=16, num_weeks=4,
        )
        self.teams = []
        for i in range(4):
            team = Team.objects.create(league=self.league, name=f'T{i}')
            for j in range(2):
                team.players.add(Player.objects.create(
                    first_name=f'P{i}{j}', last_name='X', gender=Gender.MALE, level=Level.BEGINNER))
            self.teams.append(team)

    def test_weeks_have_same_matchups_different_order(self):
        generate_schedule(self.league)
        weeks = list(self.league.weeks.all())
        self.assertEqual(len(weeks), 4)

        def matchups(week):
            return Counter(frozenset((m.team1_id, m.team2_id)) for m in week.matches.all())

        def order(week):
            return [(m.team1_id, m.team2_id) for m in week.matches.order_by('slot', 'court')]

        for w in weeks[1:]:
            self.assertEqual(matchups(w), matchups(weeks[0]))
            self.assertEqual(w.matches.count(), 16)
        self.assertTrue(any(order(w) != order(weeks[0]) for w in weeks[1:]))

    def test_scores_standings_and_bracket(self):
        generate_schedule(self.league)
        self.client.force_login(self.admin)
        for m in self.league.matches.all():
            winner_first = m.team1.name < m.team2.name  # T0 beats everyone, T3 loses to everyone
            data = {'score1': 11, 'score2': 5} if winner_first else {'score1': 5, 'score2': 11}
            self.client.post(reverse('league:match_score', args=[m.pk]), data)
        table = compute_standings(self.league)
        self.assertEqual([r['team'].name for r in table], ['T0', 'T1', 'T2', 'T3'])

        self.client.post(reverse('league:bracket_seed', args=[self.league.pk]))
        semis = list(self.league.matches.filter(stage=Match.Stage.PLAYOFF, bracket_round=1).order_by('bracket_position'))
        self.assertEqual([(s.team1.name, s.team2.name) for s in semis], [('T0', 'T3'), ('T1', 'T2')])
        for s in semis:
            self.client.post(reverse('league:match_score', args=[s.pk]), {'score1': 11, 'score2': 3})
        final = self.league.matches.get(stage=Match.Stage.PLAYOFF, bracket_round=2)
        self.assertEqual((final.team1.name, final.team2.name), ('T0', 'T1'))

    def test_invalid_score_rejected(self):
        generate_schedule(self.league)
        self.client.force_login(self.admin)
        m = self.league.matches.first()
        self.client.post(reverse('league:match_score', args=[m.pk]), {'score1': 11, 'score2': 10})
        m.refresh_from_db()
        self.assertIsNone(m.score1)

    def test_public_pages_and_staff_only_actions(self):
        generate_schedule(self.league)
        for url in [
            reverse('league:dashboard'), reverse('league:planner') + '?players=16&players_per_team=2&courts=4&games=16&minutes_per_game=20&start_time=18:00',
            reverse('league:player_lookup') + '?q=P00', reverse('league:league_detail', args=[self.league.pk]),
            reverse('league:week_detail', args=[self.league.pk, 2]), reverse('league:standings', args=[self.league.pk]),
            reverse('league:bracket', args=[self.league.pk]),
        ]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        # anonymous visitors can't change anything
        resp = self.client.post(reverse('league:generate', args=[self.league.pk]))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse('login'), resp.url)

    def test_co_admin_has_same_rights(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('league:admins'), {
            'username': 'helper', 'password1': 'Sturdy-pass-9876', 'password2': 'Sturdy-pass-9876',
        })
        helper = get_user_model().objects.get(username='helper')
        self.assertTrue(helper.is_staff)
        self.client.force_login(helper)
        resp = self.client.post(reverse('league:generate', args=[self.league.pk]))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.league.matches.count(), 64)
        self.assertTrue(self.league.activitylog_set.filter(user=helper).exists())

    def test_team_form_enforces_division(self):
        woman = Player.objects.create(first_name='Ann', last_name='Y', gender=Gender.FEMALE, level=Level.BEGINNER)
        man = Player.objects.create(first_name='Bob', last_name='Y', gender=Gender.MALE, level=Level.BEGINNER)
        self.client.force_login(self.admin)
        resp = self.client.post(reverse('league:team_create', args=[self.league.pk]),
                                {'name': 'Mixed up', 'players': [woman.pk, man.pk]})
        self.assertEqual(resp.status_code, 200)  # form re-shown with an error
        self.assertFalse(Team.objects.filter(name='Mixed up').exists())
