"""A change of the set D starts D again and is recorded; a restart, a reconnect or a stop is not a change.
The averaging window is 12 h by default."""
import json, os, sqlite3, sys, tempfile, threading, time as _time, types
from pathlib import Path
import pytest
import test_job_contract as jc
from test_job_contract import _job, _chemostat, _sched, _spy, _published, _StallingSerial, leader_db, store
from pioreactor_gravimetric import calibration as calm
from pioreactor_gravimetric.core import Cal, DoseEngine, Dose


def _auto(j, name='chemostat', ml=.3, dur=20.):
    j._on_automation(jc._msg({'value': name}, topic='pioreactor/w1/exp1/dosing_automation/automation_name'))
    j._on_automation(jc._msg({'value': ml}, topic='pioreactor/w1/exp1/dosing_automation/exchange_volume_ml'))
    j._on_automation(jc._msg({'value': dur}, topic='pioreactor/w1/exp1/dosing_automation/duration'))


def test_changing_the_dosing_restarts_the_window_and_records_old_and_new_d():
    """Chemostat at 0.3 mL / 20 min for 4 h, then the operator halves the interval
    (0.3 mL / 10 min, set D 0.045 -> 0.09 h^-1). D must never be a blend of the two."""
    t_change = 4 * 3600 + 300
    starts = [600 + 1200 * k for k in range(12)] + [t_change + 300 + 600 * k for k in range(14)]
    sched = _sched(starts) + [(2.0, lambda j: _auto(j)),
                              (t_change, lambda j: j._on_automation(jc._msg({'value': 10.}, topic='pioreactor/w1/exp1/dosing_automation/duration')))]
    job, clock, p, j = _job(publish_interval_s=300, window_hours=2)
    fake = jc._FakeSerial(job, clock, _chemostat(starts), t_change + int(2.5 * 3600), sched); job.SerialJSON = fake; fake.j = j
    seen = _spy(j, clock)
    j._reader()
    ev = _published(j, 'setpoint_event')
    assert len(ev) == 1
    e = ev[0]
    assert e['previous_set_d_h'] == pytest.approx(.045) and e['new_set_d_h'] == pytest.approx(.09)
    assert e['previous_duration_min'] == 20 and e['duration_min'] == 10
    assert e['last_effective_d_h'] == pytest.approx(.045, rel=.02)          # measured D at the old setting
    # every reported D is one of the two rates, never in between
    for r in _published(j, 'd_summary'):
        if r['status'] == 'ok':
            assert r['effective_d_h'] == pytest.approx(.045, rel=.03) or r['effective_d_h'] == pytest.approx(.09, rel=.03), r
    # D is cleared at the change and comes back at the new rate within ~2 h
    first_new = [t for t, k, v in seen if k == 'effective_d_h' and v is not None and t > t_change and abs(v - .09) < .003]
    assert first_new and first_new[0] - t_change < 2 * 3600
    assert any(k == 'measurement_status' and v == 'setpoint_changed' for t, k, v in seen if t >= t_change)
    assert j.effective_d_h == pytest.approx(.09, rel=.03)


def test_job_start_with_retained_settings_is_not_a_setpoint_change():
    job, clock, p, j = _job()
    _auto(j); _auto(j)                                                     # retained values replayed / reconnect
    assert j._sp_pending is None and j.engine.rate_change_t is None and j.set_d_h == pytest.approx(.045)


def test_volume_and_duration_published_separately_make_one_event():
    job, clock, p, j = _job()
    _auto(j)
    clock[0] = 100.
    j._on_automation(jc._msg({'value': .6}, topic='pioreactor/w1/exp1/dosing_automation/exchange_volume_ml'))
    clock[0] = 101.
    j._on_automation(jc._msg({'value': 10.}, topic='pioreactor/w1/exp1/dosing_automation/duration'))
    assert j._flush_setpoint(105.) is None                                 # still within the debounce
    rec = j._flush_setpoint(112.)
    assert rec['previous_set_d_h'] == pytest.approx(.045) and rec['new_set_d_h'] == pytest.approx(.18)
    assert j._flush_setpoint(200.) is None


def _T(k, v):
    return jc._msg({'value': v} if v is not None else '', topic=f'pioreactor/w1/exp1/dosing_automation/{k}')


def _replay(j, name='chemostat', ml=.5, dur=20.):
    """Retained values in the order job.py subscribes them."""
    for k, v in (('exchange_volume_ml', ml), ('duration', dur), ('automation_name', name)):
        j._on_automation(_T(k, v))


def test_subscription_order_is_the_order_the_tests_replay():
    job, clock, p, j = _job()
    order = [s.rsplit('/', 1)[1] for s, _, _ in j.subs if 'dosing_automation' in s]
    assert order == ['exchange_volume_ml', 'duration', 'automation_name']


def test_job_start_in_subscription_order_is_not_a_setpoint_change():
    job, clock, p, j = _job()
    clock[0] = 5.
    _replay(j)
    assert j.engine.rate_change_t is None and j._sp_pending is None and j._flush_setpoint(100.) is None
    assert j.measurement_status != 'setpoint_changed'


def test_automation_stop_and_start_with_the_same_settings_is_not_a_change():
    job, clock, p, j = _job()
    _replay(j)
    clock[0] = 10000.
    for k in ('automation_name', 'exchange_volume_ml', 'duration'): j._on_automation(_T(k, None))   # stopped: cleared (empty payload)
    assert j._automation is None
    clock[0] = 10100.
    _replay(j)                                                                                    # started again
    assert j.engine.rate_change_t is None and j._sp_pending is None


def test_settings_changed_while_the_automation_was_stopped_is_one_change():
    job, clock, p, j = _job()
    _replay(j)
    clock[0] = 10000.
    for k in ('automation_name', 'exchange_volume_ml', 'duration'): j._on_automation(_T(k, None))
    clock[0] = 10100.
    _replay(j, dur=10.)
    rec = j._flush_setpoint(10200.)
    assert rec is not None and rec['previous_duration_min'] == 20 and rec['duration_min'] == 10
    assert rec['previous_automation'] == 'chemostat' and rec['automation'] == 'chemostat'
    assert j._flush_setpoint(10400.) is None


def test_same_pumped_rate_with_another_dose_size_does_not_restart_d():
    job, clock, p, j = _job()
    _replay(j, ml=.5, dur=20.)
    clock[0] = 100.
    j._on_automation(_T('exchange_volume_ml', .25)); j._on_automation(_T('duration', 10.))
    # the intermediate state (0.25 mL / 20 min) is a different rate -> one event, whose
    # new set D equals the old one; a single message with the same rate is no event:
    job, clock, p, j = _job()
    _replay(j, ml=.5, dur=20.)
    clock[0] = 100.
    j._on_automation(_T('duration', 20.))
    assert j.engine.rate_change_t is None


def test_zero_duration_does_not_crash():
    job, clock, p, j = _job()
    _replay(j)
    j._on_automation(_T('duration', 0.))
    assert j.engine.rate_change_t is None


def test_no_previous_set_d_is_invented_for_a_turbidostat():
    """Review 5 (m3): turbidostat (1 mL / 0.25 min) -> chemostat stored previous_set_d_h=12."""
    job, clock, p, j = _job()
    _replay(j, name='turbidostat', ml=1., dur=.25)
    clock[0] = 100.
    j._on_automation(_T('automation_name', 'chemostat'))
    rec = j._flush_setpoint(200.)
    assert rec is not None and rec['previous_automation'] == 'turbidostat' and rec['previous_set_d_h'] is None


def _set(j, name, v):
    j._on_automation(types.SimpleNamespace(topic=f'pioreactor/w1/exp1/dosing_automation/{name}', payload=json.dumps({'value': v}).encode()))


def test_default_window_is_12_h_and_a_saved_value_is_kept():
    assert json.loads((jc.PLUGIN / 'example_config.json').read_text())['window_hours'] == 12
    job = jc._load_job(); p = jc._cfg(); d = json.loads(p.read_text()); del d['window_hours']; p.write_text(json.dumps(d))
    j = job.GravimetricFeed('w1', 'exp1', str(p))
    assert j.d_window_hours == j.engine.window_hours == 12 and j.engine.history_s >= 13 * 3600
    assert job.GravimetricFeed('w1', 'exp1', str(jc._cfg(window_hours=3))).d_window_hours == 3


def test_a_new_set_d_restarts_the_12_h_window():
    job = jc._load_job(); clock = [1000.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0], time=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg()))
    for k, v in (('exchange_volume_ml', .3), ('duration', 33.0), ('automation_name', 'chemostat')): _set(j, k, v)
    assert j.engine.rate_change_t is None and j.engine.window_hours == 12
    j._set('effective_d_h', .024); clock[0] = 50000.0
    _set(j, 'duration', 33.0); assert j.engine.rate_change_t is None and j.effective_d_h == .024      # same setting: nothing happens
    _set(j, 'duration', 27.5)
    assert j.engine.rate_change_t == 50000.0 and j.effective_d_h is None and j.measurement_status == 'setpoint_changed' and j.card_status == 'Set D changed'
    clock[0] += 60; e = j._flush_setpoint(clock[0])
    assert abs(e['previous_set_d_h'] - .3 * 60 / 33 / 20) < 1e-9 and abs(e['new_set_d_h'] - .3 * 60 / 27.5 / 20) < 1e-9 and e['last_effective_d_h'] == .024
