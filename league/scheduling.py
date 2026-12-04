"""Pure scheduling logic (no database access) so it is easy to test.

Teams are referred to by index (0..n-1). A "pair" is a tuple (a, b) meaning
team a plays team b. A "round" is a list of pairs in which no team appears
twice. A "slot" is one time block of the night: up to `courts` games that are
played at the same time.
"""
import random

MAX_COURTS = 8


def round_robin_rounds(num_teams):
    """Every team plays every other team once (circle method).

    With an odd number of teams one team sits out each round.
    """
    if num_teams < 2:
        return []
    teams = list(range(num_teams))
    if num_teams % 2:
        teams.append(None)  # "bye"
    size = len(teams)
    rounds = []
    for r in range(size - 1):
        pairs = []
        for i in range(size // 2):
            a, b = teams[i], teams[size - 1 - i]
            if a is not None and b is not None:
                # alternate sides so nobody is always listed first
                pairs.append((a, b) if r % 2 == 0 else (b, a))
        rounds.append(pairs)
        # keep the first team fixed, rotate everyone else one place
        teams = [teams[0], teams[-1]] + teams[1:-1]
    return rounds


def build_pairings(num_teams, games):
    """Return rounds containing exactly `games` matches.

    The round robin repeats as many times as needed, so 4 teams are no longer
    capped at 12 games: asking for 16 gives two full round robins plus 4 more.
    """
    base = round_robin_rounds(num_teams)
    if not base or games <= 0:
        return []
    per_cycle = sum(len(r) for r in base)
    full_cycles, extra = divmod(games, per_cycle)
    rounds = []
    for cycle in range(full_cycles):
        for rnd in base:
            rounds.append([(b, a) for a, b in rnd] if cycle % 2 else list(rnd))
    if extra:
        # Part of a cycle is left over. Pick those games so every team's
        # game count stays within one of every other team's.
        counts = [0] * num_teams
        remaining = [p for rnd in base for p in rnd]
        if full_cycles % 2:
            remaining = [(b, a) for a, b in remaining]
        picked = []
        for _ in range(extra):
            best = min(
                range(len(remaining)),
                key=lambda i: (max(counts[remaining[i][0]], counts[remaining[i][1]]),
                               counts[remaining[i][0]] + counts[remaining[i][1]], i),
            )
            a, b = remaining.pop(best)
            counts[a] += 1
            counts[b] += 1
            picked.append((a, b))
        # group the picked games into rounds where nobody plays twice
        while picked:
            rnd, busy, rest = [], set(), []
            for a, b in picked:
                if a in busy or b in busy:
                    rest.append((a, b))
                else:
                    rnd.append((a, b))
                    busy.update((a, b))
            rounds.append(rnd)
            picked = rest
    return rounds


def pack_into_slots(rounds, courts):
    """Put matches into time slots: at most `courts` games per slot and no team
    playing twice in the same slot. Earliest-fit keeps the night short.

    Returns a list of slots; the position of a pair inside its slot is its
    court (index 0 = court 1).
    """
    courts = max(1, min(courts, MAX_COURTS))
    slots, busy = [], []
    for rnd in rounds:
        for a, b in rnd:
            for i, slot in enumerate(slots):
                if len(slot) < courts and a not in busy[i] and b not in busy[i]:
                    slot.append((a, b))
                    busy[i].update((a, b))
                    break
            else:
                slots.append([(a, b)])
                busy.append({a, b})
    return slots


def shuffled_rounds(rounds, seed):
    """Same matchups, different order (used for weeks 2, 3, 4...)."""
    rng = random.Random(seed)
    shuffled = [list(r) for r in rounds]
    rng.shuffle(shuffled)
    for r in shuffled:
        rng.shuffle(r)
        for i, (a, b) in enumerate(r):
            if rng.random() < 0.5:
                r[i] = (b, a)
    return shuffled


def games_per_team(num_teams, rounds):
    counts = [0] * num_teams
    for rnd in rounds:
        for a, b in rnd:
            counts[a] += 1
            counts[b] += 1
    return counts


def _is_even(num_teams, games):
    counts = games_per_team(num_teams, build_pairings(num_teams, games))
    return bool(counts) and min(counts) == max(counts)


def plan(num_teams, courts, games, minutes_per_game):
    """Summarise what a night with these settings looks like."""
    rounds = build_pairings(num_teams, games)
    slots = pack_into_slots(rounds, courts)
    counts = games_per_team(num_teams, rounds)
    unique = num_teams * (num_teams - 1) // 2
    max_at_once = num_teams // 2
    warnings, notes = [], []

    if num_teams < 2:
        warnings.append('Add at least 2 teams to build a schedule.')
    else:
        if courts > max_at_once:
            warnings.append(
                f'With {num_teams} teams only {max_at_once} game(s) can be played at once, '
                f'so {courts - max_at_once} court(s) will sit empty.'
            )
        if counts and min(counts) != max(counts):
            lower = next((g for g in range(games - 1, 0, -1) if _is_even(num_teams, g)), None)
            upper = next((g for g in range(games + 1, games + 2 * num_teams + 1) if _is_even(num_teams, g)), None)
            options = ' or '.join(str(g) for g in (lower, upper) if g)
            warnings.append(
                f"{games} games can't be split evenly between {num_teams} teams: some play "
                f'{min(counts)}, others {max(counts)}.' + (f' Even options: {options} games.' if options else '')
            )
        if games > unique:
            notes.append(
                f'There are only {unique} different matchups, so teams will meet each other '
                f'about {games / unique:.1f} times.'
            )
        if num_teams % 2:
            notes.append('Odd number of teams: one team sits out each round.')

    return {
        'teams': num_teams,
        'games': sum(len(r) for r in rounds),
        'courts': courts,
        'courts_used': min(courts, max_at_once) if num_teams >= 2 else 0,
        'slots': len(slots),
        'minutes': len(slots) * minutes_per_game,
        'games_min': min(counts) if counts else 0,
        'games_max': max(counts) if counts else 0,
        'unique_matchups': unique,
        'warnings': warnings,
        'notes': notes,
    }


def validate_score(score1, score2, scoring_format):
    """Return an error message, or None if the score follows pickleball rules."""
    if score1 is None or score2 is None:
        return 'Enter a score for both teams.'
    if score1 < 0 or score2 < 0:
        return 'Scores cannot be negative.'
    if score1 > 99 or score2 > 99:
        return 'Scores above 99 are not realistic. Check for a typo.'
    if score1 == score2:
        return "Pickleball games can't end in a tie."
    if scoring_format == 'timed':
        return None
    target = int(scoring_format)
    high, low = max(score1, score2), min(score1, score2)
    if high < target:
        return f'The winning team must reach {target} points.'
    if high - low < 2:
        return 'Games must be won by 2 points.'
    if high > target and high - low != 2:
        return (
            f'Past {target} points the game ends as soon as a team leads by 2 '
            f'(for example {high}-{high - 2}).'
        )
    return None


# Seeds for round 1 of a bracket, arranged so seeds 1 and 2 can only meet in the final.
BRACKET_SEEDS = {
    2: [(1, 2)],
    4: [(1, 4), (2, 3)],
    8: [(1, 8), (4, 5), (2, 7), (3, 6)],
}


def bracket_round_name(rnd, total_rounds):
    remaining = total_rounds - rnd
    return {0: 'Final', 1: 'Semifinals', 2: 'Quarterfinals'}.get(remaining, f'Round {rnd}')
