"""D is recomputed at once when something it depends on changes."""
import json, sys, types
from pathlib import Path
import pioreactor_gravimetric as G
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_restart_continues_d import BASE, CYC, fresh
import test_job_contract as jc


def running():
    """A restarted job with 8 earlier doses: first summary done, the next one ~15 min away."""
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); assert len(r.summaries()) == 1 and r.j.effective_d_h is not None; return r


def test_a_window_too_long_for_the_data_hides_d_at_once_and_a_short_one_brings_it_back():
    r = running(); r.j.set_d_window_hours(12); r.run(3)
    assert r.j.measurement_status == 'collecting' and r.j.card_status == 'Wait, 1.3 of 6 h' and r.j.effective_d_h is None and r.j.card_d.startswith('\u2014 (target')
    live = [(t, json.loads(p)) for t, p, _ in r.j.sent if t.endswith('/dilution') and 'Set D' not in t]; assert round(live[-1][1]['d_h'] * 1e7) % 100 == 5      # the mark: the line stops
    n = len(r.summaries()); r.j.set_d_window_hours(1); r.run(3)
    s = r.summaries(); assert len(s) == n + 1 and s[-1]['status'] == 'ok' and r.j.effective_d_h is not None
    assert [json.loads(p) for t, p, _ in r.j.sent if t.endswith('/dilution') and 'Set D' not in t][-1]['d_h'] == pytest.approx(r.j.effective_d_h, abs=1e-5)
    assert json.loads(r.cfg.read_text())['window_hours'] == 1


@pytest.mark.parametrize('name', ['d_window_hours', 'culture_volume_ml', 'efflux'])
def test_every_relevant_setting_gives_a_new_d_within_3_s(name):
    r = running(); old = r.j.effective_d_h
    if name == 'efflux': r.j._on_bioreactor(types.SimpleNamespace(topic='x/bioreactor/efflux_tube_volume_ml', payload=json.dumps({'value': 10.0}).encode()))
    else: getattr(r.j, f'set_{name}')({'d_window_hours': 1.2, 'culture_volume_ml': 10}[name])
    r.run(3); assert len(r.summaries()) == 2
    if name == 'd_window_hours': assert r.summaries()[-1]['window_hours'] == 1.2
    else: assert r.j.effective_d_h == pytest.approx(2 * old, rel=1e-3)


def test_several_changes_in_a_row_give_one_new_d():
    r = running(); r.j.set_d_window_hours(1.5); r.j.set_culture_volume_ml(10); r.j.set_d_window_hours(1.2); r.run(30); assert len(r.summaries()) == 2


def test_the_same_volume_again_changes_nothing():
    r = running(); m = types.SimpleNamespace(topic='x/bioreactor/efflux_tube_volume_ml', payload=json.dumps({'value': 20.0}).encode())
    r.j._on_bioreactor(m); r.j._on_bioreactor(m); r.run(30); assert len(r.summaries()) == 1


def test_a_new_dose_updates_d_within_a_minute():
    # 30 s after the pump start that ends its cycle, not at the next 15 min point; not earlier, because only
    # Pioreactor's dosing event tells a dose from a pump calibration
    r = running(); r.run((300 - r.t) % CYC); n = len(r.summaries()); end = r.j.engine.last_cycle_end()
    r.run(25); assert len(r.summaries()) == n and r.j.engine.last_cycle_end() > end
    r.run(10); assert len(r.summaries()) == n + 1
    pts = [json.loads(p) for t, p, _ in r.j.sent if t.endswith('/dilution') and 'Set D' not in t]; assert len(pts) == 2 and pts[0]['timestamp'] < pts[1]['timestamp']

def test_a_change_before_the_first_summary_does_not_bring_it_forward():
    r = fresh(BASE()); r.start(); r.pwm(False); t = r.j._next_summary; r.j.set_d_window_hours(2); assert r.j._next_summary == t


def test_fast_dosing_is_recomputed_at_most_once_a_minute():
    r = running(); j = r.j; seen = len(r.summaries())
    for _ in range(20): j._cycle_ended(r.job.time.monotonic()); r.run(10)                 # a pump start every 10 s, 200 s
    assert 2 <= len(r.summaries()) - seen <= 4
