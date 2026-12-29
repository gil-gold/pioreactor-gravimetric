"""Weak or empty doses: after a bottle change the line fills (expected, for up to 12 h), without one it is LOW FEED.
Both are left out of D with their time; neither is ever a 0 in D."""
import json
import pytest
from test_restart_continues_d import BASE, CYC, fresh
from pioreactor_gravimetric.core import Cal, DoseEngine


def rig(bottle=None, **over):
    """A running job (9 normal doses before). bottle: 'button' or 'detected' (a refill of +100 g)."""
    r = fresh(BASE())
    if over: c = json.loads(r.cfg.read_text()); c.update(over); r.cfg.write_text(json.dumps(c))
    r.start(); r.pwm(False); r.run(60)
    if bottle == 'button': r.j.set_reservoir_reset(True)
    if bottle == 'detected': r.level += 100; r.run(60)
    return r


def feed(r, sizes):
    """One dose per size, then the time until the last one was measured."""
    for g in sizes: r.run((290 - r.t) % CYC); r.dose = g; r.run(270)
    return [json.loads(p) for t, p, _ in r.j.sent if t.endswith('/dose')][-len(sizes):]


def logs(r, text): return [l for l, m in r.j.logger.msgs if text in m.lower()]
FILL, LOW, BACK = 'the line is filling after the bottle change', 'the culture gets less medium than set (', 'the feed is back to normal'


@pytest.mark.parametrize('bottle', ['button', 'detected'])
def test_weak_doses_after_a_bottle_change_are_line_filling(bottle):
    r = rig(bottle); d = feed(r, [.0, .1]); j = r.j
    assert [x['reason'] for x in d] == ['line_filling'] * 2, [x['reason'] for x in d]
    assert j.card_status == 'Line filling (2)' and j.measurement_status == 'line_filling' and logs(r, FILL) == ['I'] and not logs(r, LOW)
    ev = [json.loads(p) for t, p, _ in j.sent if t.endswith('/reservoir_event')]; assert len(ev) == 1 and ev[0]['reservoir_number'] == 2
    feed(r, [.27, .27, .27]); assert j.card_status == 'Measuring' and logs(r, BACK) == ['I']
    assert all(s['effective_d_h'] is None or s['effective_d_h'] == pytest.approx(.081, rel=.02) for s in r.summaries())          # never pulled down


def test_a_long_filling_becomes_low_feed():
    r = rig('button'); d = feed(r, [.05] * 6); assert r.j.card_status == 'Line filling (6)'
    d = feed(r, [.05]); assert {x['reason'] for x in d} == {'line_filling'} and r.j.card_status == 'LOW FEED (7)' and r.j.measurement_status == 'low_feed'
    assert logs(r, LOW) == ['W'] and r.j.effective_d_h is None and r.j.card_d.startswith('\u2014 (target')                # no good dose for more than 3 cycles
    feed(r, [.05]); assert r.j.card_status == 'LOW FEED (8)' and logs(r, LOW) == ['W']           # said once


def test_without_a_bottle_change_the_second_weak_dose_is_low_feed():
    r = rig(); d = feed(r, [.05]); assert d[0]['reason'] == 'low_delivery' and r.j.card_status == 'Measuring' and not logs(r, LOW)
    d = feed(r, [.0]); assert d[0]['reason'] in ('low_delivery', 'dose_not_delivered') and r.j.card_status == 'LOW FEED (2)' and logs(r, LOW) == ['W'] and not logs(r, FILL)
    msg = next(m for _, m in r.j.logger.msgs if LOW in m.lower()); assert '2 weak or empty doses in' in msg and 'check the bottle' in msg.lower()
    feed(r, [.27, .27]); assert r.j.card_status == 'Measuring' and logs(r, BACK) == ['I']


def test_the_stored_dose_keeps_its_measured_value():
    r = rig('button'); d = feed(r, [.1])[0]; assert d['reason'] == 'line_filling' and d['valid'] and d['measured_ml'] == pytest.approx(.1, abs=.01) and d['reported_ml'] == .3


def test_the_line_filling_time_survives_a_restart():
    r = rig('button'); r.stop(); r.t += 20; r.start(); r.pwm(False); r.run(60); d = feed(r, [.05]); assert d[0]['reason'] == 'line_filling'


def test_no_low_feed_alarm_when_the_check_is_off():
    r = rig(low_delivery_frac=0); d = feed(r, [.12, .12]); assert {x['reason'] for x in d} == {'ok'} and not logs(r, LOW)


# ------------------------------------------------------------------ the engine, over hours
def engine(weak_after_h, line_fill_h=12):
    e = DoseEngine(Cal(0, 1, 1, 20), settle_s=15, min_plateau_s=60, window_hours=6, min_events=2); e.min_signal_sd_g = 0; e.line_fill_s = line_fill_h * 3600
    import random
    rnd = random.Random(4); C = 1200; lvl = 500.; weak = {5 + int(weak_after_h * 3)}; n = max(weak) + 3
    for s in range(n * C):
        k, ph = divmod(s, C)
        if s == 5 * C + 300: e.reservoir_replaced(s)
        if ph == 900: e.pump(s, True); e.reported(s, .3)
        if 900 <= ph < 905: lvl -= (.06 if k in weak else .3) / 5
        if ph == 905: e.pump(s, False)
        e.add_mass(s + .5, lvl + rnd.gauss(0, .001))
        if s % 60 == 0: e.finalize_due()
    return next(d.reason for d in e.doses if d.start // C in weak)


def test_line_filling_ends_12_h_after_the_change():
    assert engine(1) == 'line_filling' and engine(11) == 'line_filling' and engine(12.5) == 'low_delivery' and engine(2, line_fill_h=1) == 'low_delivery'
