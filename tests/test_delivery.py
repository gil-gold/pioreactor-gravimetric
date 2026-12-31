"""1.3, the chart 'Pump delivery, % of set': the rule (dline.delivery), the same rule in SQL on random doses, what the chart draws, and the live points of the job. It is the mean dose / set dose of the card, except that it starts again
after a bottle change and after line filling. Off-target: the page itself is not run here."""
import json, math, random, re
import pytest
from pioreactor_gravimetric import dline as L
from pioreactor_gravimetric.core import NOT_FOR_D
from test_job_contract import PKG, leader_db, insert, store, time_series
from test_dline import hours, stamp
from test_restart_continues_d import BASE, CYC, fresh

GAP = object(); SET = 'Set dose (100 %)'


def chart():
    import yaml
    return yaml.safe_load((PKG / 'ui' / 'charts' / 'gravimetric_pump_delivery.yaml').read_text(encoding='utf-8'))


def drawn(y):
    """y_transformation in Python: Math.round(y * 1e4) % 100 === 0 ? y : document.all."""
    return y if math.isfinite(y) and math.floor(y * 1e4 + .5) % 100 == 0 else GAP


# ------------------------------------------------------------------ the rule
def cyc(n, ml=.27, set_ml=.3, bad=(), start=0., c=.5): return [(start + k * c, start + (k + 1) * c, None if k in bad else (ml, set_ml)) for k in range(n)]
def pct(c, w=12, late=.01, since=-math.inf): r = L.delivery(c, c[-1][1] + late, w, 5, since); return r and r[1]


def test_percent_of_the_set_dose_from_the_5th_good_dose():
    assert [pct(cyc(n)) is not None for n in range(1, 8)] == [False] * 4 + [True] * 3 and pct(cyc(30)) == pytest.approx(90)
    assert L.delivery([], 1., 12, 5, -math.inf) is None and pct(cyc(6, bad={2, 3})) is None


def test_only_the_averaging_window_counts():
    c = cyc(30, ml=.3) + cyc(30, ml=.24, start=15.); assert pct(c) == pytest.approx(80) and 80 < pct(c, w=20) < 100


def test_it_starts_again_at_a_bottle_change():
    c = cyc(30, ml=.3) + cyc(8, ml=.24, start=15.)
    assert pct(c) > 85 and pct(c, since=15.) == pytest.approx(80) and pct(c[:34], since=15.) is None and pct(c[:35], since=15.) == pytest.approx(80)


def test_a_bad_dose_is_left_out_and_is_never_zero(): assert pct(cyc(30, bad={10, 12, 20})) == pytest.approx(90)


def test_nothing_when_the_newest_good_dose_is_old():
    assert [pct(cyc(30, bad=set(range(30 - k, 30)))) is not None for k in range(6)] == [True] * 4 + [False] * 2
    assert pct(cyc(30), late=1.9) and pct(cyc(30), late=2.1) is None


# ------------------------------------------------------------------ the same rule in SQL
def expected(doses, events, window, changes):
    """{timestamp: percent or None} with dline.delivery at the end of every cycle."""
    real = [d for d in doses if d[2] != 'pump_calibration']; seg = lambda ts: sum(c <= ts for c in changes); out = {}; segs = {}
    for a, b in zip(real, real[1:]):
        if seg(a[0]) == seg(b[0]): segs.setdefault(seg(a[0]), []).append((a, b))
    for pairs in segs.values():
        # the rule sees each moment with the median cycle of the whole segment, as the view does
        full = [(hours(a[0]), hours(b[0]), (a[3], a[4]) if a[1] == 1 and a[2] not in NOT_FOR_D and a[4] else None) for a, b in pairs]; good, med = L.usable(full)
        for i, (a, b) in enumerate(pairs):
            marks = [hours(t) for t, why in events if why != 'detected_lift' and t <= a[0]] + [hours(p[0][0]) for p in pairs[:i + 1] if p[0][2] == 'line_filling']
            since = max(marks, default=-math.inf); end = full[i][1]; w = max(window, 6 * med)
            used = [c for c in good if c[2] and c[0] >= since and end - w - L.TOL_H <= c[1] <= end + L.TOL_H]
            ok = len(used) >= 5 and end - used[-1][1] <= 3 * med + L.TOL_H
            out[b[0]] = 100 * sum(c[2][0] for c in used) / sum(c[2][1] for c in used) if ok else None
    return out


def fill(db, doses, events=(), window=12, changes=(), unit='u'):
    for ts, v, reason, ml, rep in doses: insert(db, 'gravimetric_doses', experiment='e', pioreactor_unit=unit, timestamp=ts, valid=v, reason=reason, measured_ml=ml, reported_ml=rep)
    insert(db, 'gravimetric_d_summary', experiment='e', pioreactor_unit=unit, timestamp=stamp(hours(doses[0][0]) - 1), status='collecting', set_dose_ml=.3, culture_volume_ml=20., window_hours=window, min_doses=5, max_uncertainty_pct=10)
    for ts, why in events: insert(db, 'gravimetric_reservoir_events', experiment='e', pioreactor_unit=unit, timestamp=ts, reason=why)
    for ts in changes: insert(db, 'gravimetric_setpoint_events', experiment='e', pioreactor_unit=unit, timestamp=ts, previous_set_d_h=.02, new_set_d_h=.03)


def compare(doses, events=(), window=12, changes=()):
    db = leader_db(); fill(db, doses, events, window, changes); want = expected(doses, events, window, changes)
    have = dict(db.execute('SELECT timestamp,delivery_pct FROM gravimetric_pump_delivery')); assert have.keys() == want.keys()
    for t in want: assert (have[t] is None) == (want[t] is None) and (want[t] is None or have[t] == pytest.approx(want[t], rel=1e-6)), (t, have[t], want[t])
    return want


@pytest.mark.parametrize('seed', range(12))
def test_sql_on_random_doses_with_bottle_changes(seed):
    rnd = random.Random(seed); t = 0.; d = []; ev = []; ch = []
    for k in range(150):
        why = rnd.choices(['ok', 'window_step', 'low_delivery', 'line_filling', 'pump_calibration'], [90, 4, 3, 3, 1])[0]; ok = why != 'window_step' and why != 'pump_calibration'
        d.append((stamp(t), int(ok), why, rnd.gauss(.26, .015) if ok else None, rnd.choice([.3, .3, .3, None]))); t += .55 * rnd.uniform(.99, 1.01) + (rnd.uniform(1, 9) if rnd.random() < .03 else 0)
        if rnd.random() < .03: ev.append((stamp(t - .2), rnd.choice(['manual_replacement', 'detected_refill', 'detected_lift', 'detected_swap_after_reset'])))
        if rnd.random() < .01: ch.append(stamp(t - .1))
    # a dose without a reported volume uses the set dose of the last summary (0.3 here)
    want = compare([x[:4] + (x[4] or .3,) for x in d], ev, 8, ch); assert sum(v is not None for v in want.values()) > 20
    a, b = leader_db(), leader_db(); fill(a, d, ev, 8, ch); fill(b, [x[:4] + (x[4] or .3,) for x in d], ev, 8, ch)
    q = 'SELECT timestamp,delivery_pct FROM gravimetric_pump_delivery ORDER BY timestamp'; assert a.execute(q).fetchall() == b.execute(q).fetchall()


def test_sql_reads_a_dose_that_arrived_twice_once():
    d = [(stamp(k * .5), 1, 'ok', .27, .3) for k in range(20)]; a, b = leader_db(), leader_db(); fill(a, d); fill(b, d + [d[7]])
    q = 'SELECT * FROM gravimetric_pump_delivery ORDER BY timestamp'; assert a.execute(q).fetchall() == b.execute(q).fetchall()


# ------------------------------------------------------------------ what the chart draws
def lines(db, e='e'): c = chart(); return time_series(db, c['data_source'], c['data_source_column'], e)


def test_the_chart_file():
    c = chart(); assert (c['title'], c['down_sample'], c['y_transformation'], c['y_axis_domain']) == ('Pump delivery, % of set', False, '(y) => Math.round(y * 1e4) % 100 === 0 ? y : document.all', [70, 105])
    assert not re.search('[/+#]', SET)                                  # it is a level of an MQTT topic


def test_the_mark_and_the_values_are_told_apart():
    for k in range(1, 20000): y = round(k / 100, 2); assert drawn(y) == y and drawn(round(y + .0005, 7)) is GAP, y


def test_one_line_per_unit_and_a_single_100_line():
    db = leader_db()
    for u, ml, start in (('u', .27, 0), ('v', .24, 3)): fill(db, [(stamp(start + k * .5), 1, 'ok', ml, .3) for k in range(20)], unit=u)
    s = lines(db); assert set(s) == {'u', 'v', SET} and {p['y'] for p in s['u']} == {90.} and {p['y'] for p in s['v']} == {80.}
    assert [(p['x'], p['y']) for p in s[SET]] == [(s['u'][0]['x'], 100.), (s['v'][-1]['x'], 100.)]


def test_the_line_stops_at_a_bottle_change_and_starts_again_with_5_new_doses():
    db = leader_db(); fill(db, [(stamp(k * .5), 1, 'ok', .27 if k < 20 else .24, .3) for k in range(40)], [(stamp(9.8), 'detected_refill')]); s = lines(db)['u']; v = [drawn(p['y']) for p in s]
    i = v.index(GAP); assert v.count(GAP) == 1 and set(v[:i]) == {90.} and set(v[i + 1:]) == {80.}
    assert (s[i - 1]['x'], s[i]['x'], s[i + 1]['x']) == (stamp(10), stamp(10.5), stamp(12.5))


def test_a_lifted_bottle_changes_nothing():
    db = leader_db(); fill(db, [(stamp(k * .5), 1, 'ok', .27, .3) for k in range(40)], [(stamp(9.8), 'detected_lift')]); assert {p['y'] for p in lines(db)['u']} == {90.}


def test_line_filling_is_left_out_and_the_line_starts_after_it():
    d = [(stamp(k * .5), 1, 'line_filling' if 10 <= k < 16 else 'ok', .27 if k < 10 else .05 if k < 16 else .24, .3) for k in range(40)]
    db = leader_db(); fill(db, d); v = [drawn(p['y']) for p in lines(db)['u']]; i = v.index(GAP); assert v.count(GAP) == 1 and set(v[:i]) == {90.} and set(v[i + 1:]) == {80.}


def test_nothing_is_drawn_before_the_5th_dose():
    db = leader_db(); fill(db, [(stamp(k * .5), 1, 'ok', .27, .3) for k in range(5)]); assert lines(db) == {}


# ------------------------------------------------------------------ the live points
def live(j, name=None): return [json.loads(p) for t, p, _ in j.sent if t.endswith('/delivery') and t.split('/')[1] == (name or j.unit)]


def test_the_live_value_is_the_mean_and_set_dose_of_the_card():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(3 * CYC); j = r.j; mean, sett = re.fullmatch(r'([\d.]+), set ([\d.]+)', j.card_dose).groups()
    assert live(j)[-1]['pct'] == pytest.approx(100 * float(mean) / float(sett), abs=.2) and {p['pct'] for p in live(j, SET)} == {100.}


def test_live_points_are_the_points_of_the_history_also_over_a_bottle_change_and_a_restart():
    b = BASE(); r = fresh(b); r.start(); r.pwm(False); r.run(2 * CYC); j1 = r.j; j1.set_reservoir_reset(True); r.dose = .24; r.run(3 * CYC); r.stop(); r.t += 20
    r.start(); r.pwm(False); r.run(5 * CYC); j2 = r.j; r.stop(); pts = live(j1) + live(j2)
    db = leader_db(); store(db, [x for x in b.j.sent + j1.sent + j2.sent if not x[0].endswith(('/weight', '/chart_color'))]); h = {p['x']: p['y'] for p in lines(db, 'exp1')['w1']}
    v = [p for p in pts if drawn(p['pct']) is not GAP]; assert len(v) >= 6 and all(h[p['timestamp']] == pytest.approx(p['pct'], abs=.011) for p in v), (v, h)
    assert sum(drawn(p['pct']) is GAP for p in pts) == 1 and pts[-1]['pct'] == pytest.approx(80, abs=1) and not [p for p in v if 82 < p['pct'] < 88]     # the two bottles are never mixed


def test_a_fault_or_a_new_set_d_stops_the_line_once():
    for stop in ('fault', 'set'):
        r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); j = r.j; assert drawn(live(j)[-1]['pct']) is not GAP
        if stop == 'fault': j._fault('scale_disconnected'); j._fault('scale_disconnected')
        else: r.set = (.6, 10.0, 'chemostat'); r.settings(); r.run(60)
        g = [drawn(p['pct']) is GAP for p in live(j)]; assert g == [False] * (len(g) - 1) + [True] and live(j)[-1]['pct'] == pytest.approx(live(j)[-2]['pct'], abs=.001), stop


def test_no_live_point_is_ever_null_or_zero():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); j = r.j; r.dose = .02; r.run(6 * CYC); r.dose = .27; r.run(6 * CYC)
    v = [p['pct'] for p in live(j)]; assert len(v) > 5 and all(isinstance(x, float) and x > 50 for x in v)


def test_the_waste_scale_draws_nothing_here():
    code = {f: (PKG / f).read_text(encoding='utf-8') for f in ('job.py', 'waste.py')}; assert '_show_delivery' in code['job.py'] and '_show_delivery' not in code['waste.py'] and 'def _summary' in code['waste.py']      # its own summary


def test_a_time_always_has_its_fraction():
    """Pioreactor's charts read times as YYYY-MM-DDTHH:mm:ss.SSS: in the real page one time without a fraction blanked the whole chart."""
    import types; from datetime import datetime
    r = fresh(BASE()); r.start(); job = r.job
    class Even(datetime):
        @classmethod
        def now(cls, tz=None): return datetime(2026, 12, 31, 9, 0, 0, 0, tz)
    job.datetime = Even; job.time = types.SimpleNamespace(monotonic=lambda: 50., time=lambda: 0.)
    assert job.utc() == job.utc_of(50.) == '2026-12-31T09:00:00.000000Z'
