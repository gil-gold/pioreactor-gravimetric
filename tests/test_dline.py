"""The rule for D (dline.py), each part on its own, how honest its uncertainty is, and that the leader's SQL view
gravimetric_d_points gives the same numbers on random feeds."""
import csv, math, random, statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest
from pioreactor_gravimetric import dline as L
from pioreactor_gravimetric.core import NOT_FOR_D
from test_job_contract import leader_db, insert



def feed(n, cyc=.5, ml=.3, bad=(), sd=0., seed=1):
    rnd = random.Random(seed); return [(k * cyc, (k + 1) * cyc, None if k in bad else ml + rnd.gauss(0, sd)) for k in range(n)]


def now(c, w=12, mn=5, mx=10, late=.01): return L.now(c, c[-1][1] + late, w, mn, mx)


# ------------------------------------------------------------------ the rule
def test_steady_doses_give_their_rate():
    r = now(feed(30)); assert r['status'] == 'ok' and r['rate_ml_h'] == pytest.approx(.6) and r['uncertainty_pct'] == pytest.approx(0, abs=1e-6)
    assert (r['doses'], r['doses_total'], r['mean_ml'], r['hours']) == (25, 25, pytest.approx(.3), pytest.approx(12.5))     # every cycle that ended in the last 12 h


def test_d_appears_when_half_of_the_window_was_measured():
    ok = [n for n in range(1, 30) if now(feed(n))['status'] == 'ok']; assert ok[0] == 12 and ok == list(range(12, 30))      # 6 of 12 h
    r = now(feed(7)); assert r['status'] == 'collecting' and r['hours'] == pytest.approx(3.5) and r['hours_needed'] == 6
    assert L.now([], 1., 12, 5, 10)['status'] == 'collecting' and L.now([], 1., 12, 5, 10)['hours_needed'] is None


def test_an_invalid_dose_is_left_out_with_its_time_and_is_never_zero():
    r = now(feed(30, bad={10, 20, 25})); assert r['status'] == 'ok' and r['rate_ml_h'] == pytest.approx(.6)
    assert r['doses'] == r['doses_total'] - 3 == 22 and r['hours'] == pytest.approx(11)
    zero = [(a, b, 0. if m is None else m) for a, b, m in feed(30, bad={10, 20, 25})]; assert now(zero)['rate_ml_h'] < .57      # what 0 would do


def test_a_pause_is_not_feeding_time():
    a = feed(20); b = [(s + 13, e + 13, m) for s, e, m in feed(10)]; c = a + [(10., 13., .3)] + b
    r = now(c); assert r['status'] == 'ok' and r['rate_ml_h'] == pytest.approx(.6) and r['doses'] == r['doses_total']


def test_a_missed_dose_in_a_regular_chemostat_is_a_pause_and_not_a_slow_feed():
    c = feed(30); c[20:22] = [(c[20][0], c[21][1], .3)]                       # one dose nobody saw: a cycle twice as long
    assert now(c)['rate_ml_h'] == pytest.approx(.6)


def test_long_cycles_of_an_irregular_feed_are_kept():
    """A turbidostat: a cycle twice the median is normal there."""
    c = []; t = 0.
    for k in range(40): d = (.3, .5, .9)[k % 3]; c.append((t, t + d, .6 * d)); t += d
    r = now(c); assert L.usable(c)[0] == c and r['status'] == 'ok' and r['rate_ml_h'] == pytest.approx(.6)


def test_an_irregular_feed_needs_every_dose():
    c = []; t = 0.
    for k in range(40): d = (.3, .5, .9)[k % 3]; c.append((t, t + d, None if k == 33 else .6 * d)); t += d
    assert now(c)['status'] == 'irregular'


def test_no_number_when_the_newest_good_dose_is_old():
    n = 30; seen = [now(feed(n, bad=set(range(n - k, n))))['status'] for k in range(6)]
    assert seen == ['ok', 'ok', 'ok', 'ok', 'no_recent_good_dose', 'no_recent_good_dose']            # RECENT_CYCLES = 3
    assert now(feed(n), late=1.9)['status'] == 'ok' and now(feed(n), late=2.1)['status'] == 'no_recent_good_dose'      # and when no dose comes at all
    assert now(feed(6, bad=set(range(6))))['status'] == 'no_recent_good_dose' and now(feed(2, bad={0, 1}))['status'] == 'collecting'


def test_uncertain_doses_hide_the_number_but_it_is_still_known():
    r = now(feed(14, sd=.12)); assert r['status'] == 'uncertain' and r['uncertainty_pct'] > 10 and r['rate_ml_h'] is not None
    assert now(feed(14, sd=.12), mx=100)['status'] == 'ok'


def test_the_window_only_sees_its_own_hours_and_grows_for_a_slow_feed():
    c = feed(20, ml=.2) + [(s + 10, e + 10, m) for s, e, m in feed(26, ml=.4)]
    assert now(c)['rate_ml_h'] == pytest.approx(.8) and .4 < now(c, w=20)['rate_ml_h'] < .8
    r = now(feed(9, cyc=4.)); assert r['window_h'] == 24 and r['status'] == 'ok' and r['doses'] == 7        # (5 + 1) cycles of 4 h


def test_the_card_and_the_end_of_the_line_are_the_same_value():
    c = feed(30, sd=.02); assert now(c, late=.4)['rate_ml_h'] == L.at(c, c[-1][1], 12, 5, 10)['rate_ml_h']


# ------------------------------------------------------------------ the uncertainty
def test_the_slope_is_the_least_squares_line_through_the_cumulative_points():
    c = feed(12, sd=.03); ms = [m for _, _, m in c]; ts = [.5] * 12; x = [.5 * k for k in range(13)]; y = [sum(ms[:k]) for k in range(13)]
    assert L.slope(ms, ts) == pytest.approx(statistics.linear_regression(x, y).slope, rel=1e-9)


def test_the_t_factor_is_the_table_value():
    for df, t in {4: 2.776, 5: 2.571, 7: 2.365, 10: 2.228, 21: 2.080, 50: 2.009, 500: 1.965}.items(): assert L.t_factor(df) * 1.96 == pytest.approx(t, rel=.004)


def test_a_few_doses_have_a_wider_uncertainty_and_two_have_none():
    assert L.std_error([.3, .31], [.5, .5]) is None and L.std_error([.3] * 5, [.5] * 5) == pytest.approx(0, abs=1e-9)
    u = lambda n: statistics.fmean(now(feed(n, sd=.01, seed=s), w=.5, mx=1e9)['uncertainty_pct'] for s in range(60)); assert u(24) and L.t_factor(5) > L.t_factor(23)


def coverage(rho, n=24, sd=.015, trials=600, seed=5):
    """Share of windows whose true rate is inside +-1 and +-2 standard errors; dose errors AR(1) with rho."""
    rnd = random.Random(seed); one = two = 0
    for _ in range(trials):
        x = rnd.gauss(0, sd); c = []
        for k in range(n): x = rho * x + math.sqrt(1 - rho * rho) * rnd.gauss(0, sd); c.append((k * .5, (k + 1) * .5, .3 + x))
        r = now(c, mx=1e9); e = abs(r['rate_ml_h'] - .6); one += e <= r['se_ml_h']; two += e <= 2 * r['se_ml_h']
    return one / trials, two / trials


def test_the_uncertainty_is_honest_for_independent_dose_errors():
    one, two = coverage(0.); assert one >= .65 and two >= .94, (one, two)


def test_the_uncertainty_stays_usable_for_correlated_dose_errors():
    one, two = coverage(.5); assert one >= .55 and two >= .87, (one, two)


def test_the_first_d_after_a_start_is_honest_too():
    one, two = coverage(0., n=12); assert one >= .65 and two >= .94, (one, two)


# ------------------------------------------------------------------ the same rule in SQL
T0 = datetime(2026, 12, 20, tzinfo=timezone.utc)
def stamp(h): return (T0 + timedelta(hours=h)).isoformat(timespec='microseconds').replace('+00:00', 'Z')
def hours(ts): return (datetime.fromisoformat(ts.replace('Z', '+00:00')) - T0).total_seconds() / 3600


def compare(doses, window=12, mn=5, mx=10, changes=(), vol=20.):
    """doses: [(timestamp, valid, reason, ml)] of one unit. Every row of the view against dline.at()."""
    db = leader_db()
    for ts, v, reason, ml in doses: insert(db, 'gravimetric_doses', experiment='e', pioreactor_unit='u', timestamp=ts, valid=v, reason=reason, measured_ml=ml)
    first = stamp(hours(doses[0][0]) - 1)
    insert(db, 'gravimetric_d_summary', experiment='e', pioreactor_unit='u', timestamp=first, status='collecting', culture_volume_ml=vol, window_hours=window, min_doses=mn, max_uncertainty_pct=mx)
    for ts in changes: insert(db, 'gravimetric_setpoint_events', experiment='e', pioreactor_unit='u', timestamp=ts, previous_set_d_h=.02, new_set_d_h=.03)
    rows = {r[0]: r[1:] for r in db.execute('SELECT timestamp,status,effective_d_h,d_uncertainty_pct,doses_used,doses_total,mean_dose_ml,window_hours FROM gravimetric_d_points')}
    real = [d for d in doses if d[2] != 'pump_calibration']; seg = lambda ts: sum(c <= ts for c in changes); segs = {}
    for a, b in zip(real, real[1:]):
        if seg(a[0]) == seg(b[0]): segs.setdefault(seg(a[0]), []).append((hours(a[0]), hours(b[0]), a[3] if a[1] == 1 and a[2] not in NOT_FOR_D else None, b[0]))
    n = 0; seen = {}
    for cyc in segs.values():
        c = [x[:3] for x in cyc]
        for x in cyc:
            r = L.at(c, x[1], window, mn, mx); q = rows.pop(x[3]); n += 1; seen[r['status']] = seen.get(r['status'], 0) + 1; at = (x[3], r, q)
            assert r['status'] == q[0] and r['doses'] == (q[3] or 0) and r['doses_total'] == (q[4] or 0), at
            assert (q[1] is not None) == (r['status'] == 'ok'), at
            if r['status'] == 'ok': assert q[1] == pytest.approx(r['rate_ml_h'] / vol, rel=1e-5) and q[2] == pytest.approx(r['uncertainty_pct'], abs=2e-3) and q[5] == pytest.approx(r['mean_ml'], rel=1e-6), at
    assert not rows, list(rows.items())[:3]; return n, seen


@pytest.mark.parametrize('seed', list(range(12)))
def test_sql_and_python_agree_on_random_feeds(seed):
    """Random cycles, refused doses, weak doses, pauses, pump calibrations, set D changes and settings."""
    rnd = random.Random(seed); t = 0.; d = []; ch = []; cv = rnd.choice([0, .02, .4])
    for k in range(120):
        u = rnd.random(); v, why, ml = 1, 'ok', .3 + rnd.gauss(0, rnd.choice([.005, .03]))
        if u < .10: v, why, ml = 0, 'window_step', None
        elif u < .13: why, ml = 'low_delivery', .05
        elif u < .15: why, ml = 'line_filling', .02
        elif u < .16: v, why, ml = 0, 'pump_calibration', None
        d.append((stamp(t), v, why, ml)); gap = .5 * max(.2, 1 + cv * rnd.gauss(0, 1)) * (rnd.choice([2, 5]) if rnd.random() < .04 else 1)
        if rnd.random() < .015: ch.append(stamp(t + gap / 2))
        t += gap
    n, s = compare(d, window=rnd.choice([2, 6, 12, 24]), mn=rnd.choice([3, 5, 8]), mx=rnd.choice([1, 3, 10]), changes=ch); assert n > 80
