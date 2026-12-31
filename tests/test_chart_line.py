"""The D chart: the history (view gravimetric_d_line_v2, through the SQL of Pioreactor's own chart route), the live
points of the job, and the y_transformation that turns a mark or a missing value into a gap. A hidden D is a gap,
never 0 and never a line drawn across. Off-target: the page itself is not run here."""
import json, math, shutil, subprocess, sys
from pathlib import Path
import pytest
import test_job_contract as jc
from test_job_contract import PKG, leader_db, insert, time_series
from test_dline import stamp
from test_restart_continues_d import BASE, CYC, fresh

GAP = object()


def chart():
    import yaml
    return yaml.safe_load((PKG / 'ui' / 'charts' / 'gravimetric_d.yaml').read_text(encoding='utf-8'))


def drawn(y):
    """y_transformation in Python: Math.round(y * 1e7) % 100 === 0 ? y : document.all. The page first does parseFloat."""
    y = float('nan') if y is None else float(y)
    return y if math.isfinite(y) and math.floor(y * 1e7 + .5) % 100 == 0 else GAP


def feed(db, n=60, cyc=.5, bad=(), window=2., ml=.3, start=0, unit='u'):
    for k in range(n):
        ok = k not in bad; insert(db, 'gravimetric_doses', experiment='e', pioreactor_unit=unit, timestamp=stamp(start + k * cyc), valid=int(ok), reason='ok' if ok else 'window_step', measured_ml=ml * (1 + .01 * (k % 3 - 1)) if ok else None)
    summary(db, start - .1, .027, window, unit)


def summary(db, h, set_d, window=2., unit='u'):
    insert(db, 'gravimetric_d_summary', experiment='e', pioreactor_unit=unit, timestamp=stamp(h), status='collecting', set_d_h=set_d, culture_volume_ml=20., window_hours=window, min_doses=3, max_uncertainty_pct=10.)


def lines(db): c = chart(); return time_series(db, c['data_source'], c['data_source_column'], 'e')


# ------------------------------------------------------------------ the yaml
def test_the_chart_file():
    c = chart()
    assert (c['chart_key'], c['data_source'], c['data_source_column'], c['mqtt_topic'], c['payload_key']) == ('gravimetric_d', 'gravimetric_d_line_v2', 'd_h', 'gravimetric_feed/dilution', 'd_h')
    assert c['down_sample'] is False                  # down-sampling could drop the marks and draw a line across a gap
    assert c['y_transformation'] == '(y) => Math.round(y * 1e7) % 100 === 0 ? y : document.all'         # drawn() above is this expression
    assert (PKG / 'additional_config.ini').read_text().split() == ['[ui.overview.charts]', 'gravimetric_d=1', 'gravimetric_pump_delivery=1']


def test_the_y_transformation_keeps_every_value_and_breaks_the_line_at_marks():
    for k in range(1, 100000, 7):
        y = round(k / 1e5, 5); assert drawn(y) == y and drawn(round(y + .0000005, 7)) is GAP, y
    assert drawn(None) is GAP


def test_the_y_transformation_in_real_javascript():
    node = shutil.which('node')
    if not node: pytest.skip('node is not installed')
    js = "globalThis.document={all:'GAP'};const f=" + chart()['y_transformation'] + ";console.log(JSON.stringify([0.0273,0.0273005,0.00001,parseFloat(null)].map(f)))"
    assert json.loads(subprocess.run([node, '-e', js], capture_output=True, text=True).stdout) == [.0273, 'GAP', .00001, 'GAP']


# ------------------------------------------------------------------ the history
def test_the_line_has_one_value_per_dose_with_5_decimals_and_no_zero():
    db = leader_db(); feed(db); s = lines(db); assert set(s) == {'u', 'u | Set D'}
    v = [drawn(p['y']) for p in s['u']]; assert len(v) > 50 and GAP not in v and all(x == pytest.approx(.03, rel=.02) and x == round(x, 5) for x in v)
    assert not [p for q in s.values() for p in q if p['y'] is None or p['y'] <= 0]


def test_hidden_d_is_a_gap_from_its_first_moment_until_d_is_back():
    db = leader_db(); feed(db, bad=set(range(30, 38))); s = lines(db)['u']; v = [drawn(p['y']) for p in s]
    assert v.count(GAP) == 1                                            # one mark is enough to break the line
    i = v.index(GAP); assert 5 < i < len(v) - 5 and s[i]['y'] == pytest.approx(v[i - 1], abs=1e-6)       # it repeats the last D: a page without the transformation draws no jump
    points = {r[0]: r[1] for r in db.execute('SELECT timestamp, effective_d_h FROM gravimetric_d_points')}
    hidden = [t for t in sorted(points) if points[t] is None and t >= s[i]['x']]; assert hidden[0] == s[i]['x'] and hidden[-1] < s[i + 1]['x']
    assert all(points[p['x']] is not None for k, p in enumerate(s) if k != i)
    assert db.execute('SELECT COUNT(*) FROM gravimetric_d_points WHERE effective_d_h<=0').fetchone()[0] == 0


def test_before_the_first_d_nothing_is_drawn():
    db = leader_db(); feed(db, n=3); assert 'u' not in lines(db)


def test_a_change_of_the_set_d_is_a_vertical_step_and_a_stop_is_a_gap():
    db = leader_db(); feed(db, n=2)
    for h in (1, 2, 3): summary(db, h, .027)
    insert(db, 'gravimetric_setpoint_events', experiment='e', pioreactor_unit='u', timestamp=stamp(3.2), previous_set_d_h=.027, new_set_d_h=.054)
    for h, d in ((3.21, .054), (4, .054), (5, None), (6, None), (7, .054)): summary(db, h, d)
    s = [(p['x'], drawn(p['y'])) for p in lines(db)['u | Set D']]
    assert s[-6:] == [(stamp(3), .027), (stamp(3.2), .027), (stamp(3.21), .054), (stamp(4), .054), (stamp(5), GAP), (stamp(7), .054)]


def test_a_new_averaging_time_redraws_the_past():
    db = leader_db(); feed(db); n = len(lines(db)['u']); summary(db, 40, .027, window=12.); m = len(lines(db)['u']); assert m < n - 5
    summary(db, 41, .027, window=2.); assert len(lines(db)['u']) == n


def test_units_do_not_mix():
    db = leader_db(); feed(db); feed(db, ml=.6, unit='v'); s = lines(db); assert {k: round(s[k][-1]['y'], 2) for k in ('u', 'v')} == {'u': .03, 'v': .06}


def test_old_1_1_data_is_drawn_without_any_1_2_row():
    """Right after the upgrade: doses and summaries of 1.1, no gravimetric_d_summary row yet."""
    db = leader_db()
    for k in range(60): insert(db, 'gravimetric_doses', experiment='e', pioreactor_unit='u', timestamp=stamp(k * .5), valid=1, reason='ok', measured_ml=.3 + .003 * (k % 3))
    for k in range(30): insert(db, 'gravimetric_feed_rates_pw', experiment='e', pioreactor_unit='u', timestamp=stamp(k), status='ok', set_d_h=.03, culture_volume_ml=20.)
    s = lines(db); assert len(s['u']) > 40 and s['u'][-1]['y'] == pytest.approx(.0303, abs=2e-4) and len(s['u | Set D']) == 30


# ------------------------------------------------------------------ the live points
def lines_of(db, e='exp1'): c = chart(); return time_series(db, c['data_source'], c['data_source_column'], e)
def live(j, set_d=False): return [json.loads(p) for t, p, _ in j.sent if t.endswith('/dilution') and t.split('/')[1] == j.unit + (' | Set D' if set_d else '')]


def test_live_points_and_exactly_one_mark_when_d_disappears():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); j = r.j
    assert live(j)[-1]['d_h'] == pytest.approx(j.effective_d_h, abs=1e-5) and live(j, True)[-1]['d_h'] == .09
    j._fault('scale_disconnected'); j._fault('scale_disconnected'); j._hide_line('t')
    v = [p['d_h'] for p in live(j)]; assert None not in v and [drawn(x) is GAP for x in v] == [False] * (len(v) - 1) + [True]
    assert v[-1] == pytest.approx(v[-2], abs=1e-6)                      # the mark repeats the last D: never 0, no jump
    j._receiving = True; r.run(20); v = [p['d_h'] for p in live(j)]; assert drawn(v[-1]) == v[-1] and sum(drawn(x) is GAP for x in v) == 1            # and the line goes on


def test_a_live_point_is_the_same_point_as_in_the_history():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(3 * CYC); j = r.j; pts = live(j); assert len(pts) == len({p['timestamp'] for p in pts}) >= 3
    db = leader_db(); from test_job_contract import store
    base = BASE(); store(db, [x for x in base.j.sent + j.sent if not x[0].endswith(('/weight', '/chart_color'))])
    h = {p['x']: p['y'] for p in lines_of(db)['w1']}
    for p in pts: assert h[p['timestamp']] == pytest.approx(p['d_h'], abs=1.1e-5), (p, h)


def test_no_set_d_draws_no_set_line():
    r = fresh(BASE()); r.set = (.3, 10.0, 'turbidostat'); r.start(); r.pwm(False); r.run(60); assert not live(r.j, True) and r.j.card_set_d is None and r.j.card_vs_set is None


def test_every_topic_has_a_legal_name():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60)
    assert all(t.split('/')[2:4] == ['exp1', 'gravimetric_feed'] and len(t.split('/')) == 5 and not set(t) & set('+#') for t, _, _ in r.j.sent)


def test_no_chart_point_is_ever_null():
    """parseFloat(null) is NaN on the page. A run through everything that hides D: a fault, a long window, a new set D, weak doses."""
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); j = r.j
    j.set_d_window_hours(12); r.run(5); j.set_d_window_hours(1); r.run(5); j._fault('scale_stuck'); j._receiving = True; r.run(20)
    r.dose = .05; r.run(6 * CYC); r.dose = .27; r.run(4 * CYC); r.set = (.6, 10.0, 'chemostat'); r.settings(); r.run(60); r.set = (.6, 10.0, 'turbidostat'); r.settings(); r.run(CYC)
    pts = [json.loads(p, parse_constant=float) for t, p, _ in j.sent if t.endswith('/dilution')]; own = [p['d_h'] for p in live(j)]
    assert len(pts) > 10 and all(isinstance(p['d_h'], float) and math.isfinite(p['d_h']) and p['d_h'] > 0 and p['timestamp'] for p in pts)
    gaps = [drawn(v) is GAP for v in own]; assert sum(gaps) >= 3 and not any(a and b for a, b in zip(gaps, gaps[1:]))        # each time one mark, never two in a row
    assert not any(drawn(p['d_h']) is GAP for p in live(j, True))


def set_line(db): return [(p['x'], drawn(p['y'])) for p in lines(db)['u | Set D']]


def test_a_missing_set_d_for_less_than_an_hour_does_not_break_its_line():
    """A restart of the job or a short stop of the dosing (seen on 29.12: two breaks in a set D that never changed)."""
    db = leader_db(); feed(db, n=2)
    for h, d in ((1, .027), (2, None), (2.2, None), (2.5, .027), (3, .027)): summary(db, h, d)
    assert GAP not in [v for _, v in set_line(db)] and {v for _, v in set_line(db)} == {.027}


def test_a_long_stop_of_the_dosing_is_one_gap_from_its_first_moment():
    db = leader_db(); feed(db, n=2)
    for h, d in ((1, .027), (2, None), (2.5, None), (3, None), (3.5, .027)): summary(db, h, d)
    assert set_line(db)[-3:] == [(stamp(1), .027), (stamp(2), GAP), (stamp(3.5), .027)]


def test_a_missing_set_d_in_the_rows_of_1_1_does_not_break_the_line():
    db = leader_db(); feed(db, n=2)
    for h, d in ((1, .027), (2, None), (6, .027)): insert(db, 'gravimetric_feed_rates_pw', experiment='e', pioreactor_unit='u', timestamp=stamp(h), status='warming_up', set_d_h=d)
    assert GAP not in [v for _, v in set_line(db)]


def test_doses_that_could_not_be_measured_do_not_touch_the_set_d_line():
    db = leader_db(); feed(db, bad=set(range(20, 40)))
    for h in range(1, 30): summary(db, h, .027)
    s = lines(db); assert GAP in [drawn(p['y']) for p in s['u']] and GAP not in [v for _, v in set_line(db)]
