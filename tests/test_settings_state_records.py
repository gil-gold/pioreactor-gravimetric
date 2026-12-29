"""Settings typed in the UI, state kept over a restart, the media channel, pump calibration runs, dose records."""
import json, os, sqlite3, sys, tempfile, threading, time as _time, types
from pathlib import Path
import pytest
import test_job_contract as jc
from test_job_contract import _job, _chemostat, _sched, _spy, _published, _StallingSerial, leader_db, store
from pioreactor_gravimetric import calibration as calm
from pioreactor_gravimetric.core import Cal, DoseEngine, Dose


def test_unreported_dose_is_published_and_stored_as_null_not_zero():
    job = jc._load_job(); clock = [0.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg()))
    d = Dose(100, 102, .3, None, True, 'ok', .004, 700)
    j.engine.doses.append(d)
    j._emit(j._collect_doses())
    recs = {t.rsplit('/', 1)[1]: json.loads(p) for t, p, _ in j.sent}
    assert recs['dose']['reported_ml'] is None
    db = leader_db(); store(db, j.sent)
    assert db.execute('SELECT reported_ml FROM gravimetric_doses').fetchone()[0] is None
    assert db.execute('SELECT COUNT(*) FROM gravimetric_doses WHERE reported_ml=0').fetchone()[0] == 0


def test_reservoir_event_without_abandoned_count_stores_null():
    from pioreactor_gravimetric import leader
    row = leader.reservoir_event_parser('pioreactor/u/e/gravimetric_feed/reservoir_event', json.dumps({'timestamp': 't'}))
    assert row['abandoned_events'] is None


def test_dose_record_timestamp_is_the_pump_start_not_the_publish_time():
    job = jc._load_job(); clock = [10000.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg()))
    d = Dose(10000 - 1200, 10000 - 1198, .3, .3, True, 'ok', .004, 10000 - 10)
    j.engine.doses.append(d)
    j._emit(j._collect_doses())
    from datetime import datetime, timezone
    for t, p, _ in j.sent:
        ts = datetime.fromisoformat(json.loads(p)['timestamp'].replace('Z', '+00:00'))
        age = (datetime.now(timezone.utc) - ts).total_seconds()
        assert 1195 < age < 1210, age            # 20 min ago = when the pump started


def test_reservoir_number_and_settling_survive_a_job_restart():
    job = jc._load_job(); clock = [5000.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    p = jc._cfg()
    j = job.GravimetricFeed('w1', 'exp1', str(p))
    j.set_reservoir_reset(True); j.set_reservoir_reset(True)
    assert j.reservoir_number == 3
    j2 = job.GravimetricFeed('w1', 'exp1', str(p))
    assert j2.reservoir_number == 3 and j2.engine._last_reservoir_t is not None   # still settling
    j3 = job.GravimetricFeed('w1', 'other_experiment', str(p))
    assert j3.reservoir_number == 1 and j3.engine._last_reservoir_t is None       # per experiment
    (p.parent / 'state.json').write_text('{broken')
    assert job.GravimetricFeed('w1', 'exp1', str(p)).reservoir_number == 1        # damaged file is not fatal


def test_scale_mass_setting_is_throttled_and_d_reported_with_20_min_doses():
    job = jc._load_job(); clock = [0.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg(publish_interval_s=900, window_hours=3, min_events=5)))
    starts = [600 + 1200 * k for k in range(12)]           # one dose every 20 min, 4 h
    def mass(t): return 500.0 - sum(.3 * min(1, max(0, (t - s) / 2)) for s in starts)
    sched = [(1.0, lambda j: j._on_pwm(jc._msg({'channels': {}})))]
    for s in starts:
        sched += [(s, lambda j: j._on_pwm(jc._msg({'channels': {'3': 100}}))),
                  (s + .2, lambda j: j._on_dose(jc._msg({'event': 'add_media', 'volume_change': .3}))),
                  (s + 2, lambda j: j._on_pwm(jc._msg({'channels': {}})))]
    END = starts[-1] + 700
    fake = jc._FakeSerial(job, clock, mass, END, sched); job.SerialJSON = fake; fake.j = j
    j._reader()
    n_mass = sum(1 for k, _ in j.setting_pubs if k == 'card_weight')
    assert n_mass <= END / 5 + 5, n_mass                    # was ~10 per second
    summaries = [json.loads(p) for t, p, _ in j.sent if t.endswith('/d_summary')]
    late = [s for s in summaries if s['status'] == 'ok']
    assert late, [s['status'] for s in summaries]
    assert late[-1]['effective_d_h'] == pytest.approx(.3 / 20 * 3, rel=.03)
    assert 0 <= late[-1]['d_uncertainty_pct'] < 3


def test_last_dose_is_recorded_when_the_job_stops():
    job = jc._load_job(); clock = [0.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg()))
    def mass(t): return 500.0 - (.3 * min(1, max(0, (t - 600) / 2)))
    sched = [(1.0, lambda j: j._on_pwm(jc._msg({'channels': {}}))), (600, lambda j: j._on_pwm(jc._msg({'channels': {'3': 100}}))),
             (602, lambda j: j._on_pwm(jc._msg({'channels': {}})))]
    fake = jc._FakeSerial(job, clock, mass, 1100, sched); job.SerialJSON = fake; fake.j = j
    j._reader()
    doses = [json.loads(p) for t, p, _ in j.sent if t.endswith('/dose')]
    assert len(doses) == 1 and doses[0]['valid'] and doses[0]['measured_ml'] == pytest.approx(.3, abs=.005)


def test_manual_volume_is_per_experiment_and_can_return_to_auto():
    job, clock, p, j = _job(culture_volume_ml=10.0)
    j.set_culture_volume_ml(17.0)
    assert json.loads(p.read_text()).get('culture_volume_source', 'bioreactor') == 'bioreactor'
    j2 = job.GravimetricFeed('w1', 'exp1', str(p))
    assert j2.volume_source == 'manual' and j2.engine.cal.culture_volume_ml == 17.0   # same experiment: kept
    j3 = job.GravimetricFeed('w1', 'next_experiment', str(p))
    assert j3.volume_source == 'config_fallback' and j3.engine.cal.culture_volume_ml == 10.0
    j3._on_bioreactor(jc._t('bioreactor/efflux_tube_volume_ml', {'value': 25.0}))
    assert j3.engine.cal.culture_volume_ml == 25.0                                    # follows Pioreactor
    j2._on_bioreactor(jc._t('bioreactor/efflux_tube_volume_ml', {'value': 30.0}))
    assert j2.engine.cal.culture_volume_ml == 17.0
    j2.set_culture_volume_ml('auto')
    assert j2.volume_source == 'bioreactor/efflux_tube_volume_ml' and j2.engine.cal.culture_volume_ml == 30.0
    assert job.GravimetricFeed('w1', 'exp1', str(p)).volume_source == 'config_fallback'


@pytest.mark.parametrize('value', ['abc', None, -3, [1]])
def test_bad_reservoir_number_in_state_never_stops_the_job(value):
    job, clock, p, j = _job()
    (p.parent / 'state.json').write_text(json.dumps({'experiments': {'exp1': {'reservoir_number': value}}}))
    assert job.GravimetricFeed('w1', 'exp1', str(p)).reservoir_number == 1


def test_pump_callback_does_not_fit_when_deferred():
    e = DoseEngine(Cal(0, 1, 1, 20.)); e.defer_finalize = True
    starts = [300, 1500]; mass = _chemostat(starts)
    calls = []
    orig = e._measure
    e._measure = lambda d, now: (calls.append(d.start), orig(d, now))
    t = 0.; k = 0
    while t < 1600:
        if k < 2 and t >= starts[k]: e.pump(t, True)
        if k < 2 and t >= starts[k] + 2: e.pump(t, False); k += 1
        e.add_mass(t, mass(t)); t += .5
    assert calls == []                                    # the pump-on at 1500 only queued the dose
    assert e.finalize_due() == 1 and calls == [300] and e.doses[0].valid


@pytest.mark.parametrize('bad', ['inf', '1e999', '-inf', 'nan', 1e9, -1])
def test_ui_setters_refuse_non_finite_and_out_of_range_values(bad):
    job, clock, p, j = _job()
    before = p.read_text()
    with pytest.raises((ValueError, OverflowError)): j.set_d_window_hours(bad)
    if bad not in (-1,):                                             # 0/negative volume means 'auto'
        with pytest.raises((ValueError, OverflowError)): j.set_culture_volume_ml(bad)
    assert p.read_text() == before                                   # nothing persisted
    assert j.engine.window_hours == 12 and j.engine.cal.culture_volume_ml > 0
    st = Path(p).with_name('state.json')
    if st.exists(): assert 'Infinity' not in st.read_text() and 'NaN' not in st.read_text()


def test_inf_volume_in_state_file_is_ignored_and_the_job_still_starts():
    job, clock, p, j = _job()
    Path(p).with_name('state.json').write_text('{"experiments":{"exp1":{"culture_volume_ml_manual":Infinity,"reservoir_number":3}}}')
    j2 = job.GravimetricFeed('w1', 'exp1', str(p))
    assert j2.volume_source != 'manual' and j2.engine.cal.culture_volume_ml == pytest.approx(20.0)
    assert j2.reservoir_number == 3


@pytest.mark.parametrize('bad', [float('inf'), -5, 'Infinity', None])
def test_non_finite_or_negative_reported_volume_is_ignored(bad):
    job, clock, p, j = _job()
    j._on_pwm(jc._msg({'channels': {}}))
    j._on_pwm(jc._msg({'channels': {'3': 100}}))
    j._on_dose(jc._msg({'event': 'add_media', 'volume_change': bad}))
    j._on_pwm(jc._msg({'channels': {}}))
    assert j.engine.doses and j.engine.doses[0].reported_ml is None


def test_pump_calibration_run_is_not_counted_as_a_culture_dose():
    starts = [600 + 1200 * k for k in range(12)]
    cal_t = starts[5] + 500                                           # a 2 mL calibration run mid-cycle
    def mass(t):
        return _chemostat(starts)(t) - 2.0 * min(1, max(0, (t - cal_t) / 6))
    sched = _sched(starts) + [
        (cal_t, lambda j: j._on_pwm(jc._msg({'channels': {'3': 100}}))),
        (cal_t + .2, lambda j: j._on_dose(jc._msg({'event': 'add_media', 'volume_change': 2.0, 'source_of_event': 'pump_calibration'}))),
        (cal_t + 6, lambda j: j._on_pwm(jc._msg({'channels': {}})))]
    job, clock, p, j = _job(publish_interval_s=300, window_hours=3, min_events=5)
    fake = jc._FakeSerial(job, clock, mass, 4 * 3600, sched); job.SerialJSON = fake; fake.j = j
    j._reader()
    doses = _published(j, 'dose')
    cal = [r for r in doses if r['reason'] == 'pump_calibration']
    assert len(cal) == 1 and cal[0]['valid'] is False and cal[0]['measured_ml'] is None
    true_d = .3 * 3 / 20
    oks = [r for r in _published(j, 'd_summary') if r['status'] == 'ok']
    assert oks
    for r in oks: assert r['effective_d_h'] == pytest.approx(true_d, rel=.03), r
    assert oks[-1]['doses_used'] == oks[-1]['doses_total']                       # the calibration run is no missing dose either


class _Pio:
    def __init__(self, pwm): self.pwm = pwm
    def has_section(self, s): return s == 'PWM' and self.pwm is not None
    def items(self, s): return list(self.pwm.items())


@pytest.mark.parametrize('case', [
    ({'1': 'stirring', '2': 'media', '3': 'alt_media', '4': 'waste'}, 'auto', '2', False, False),
    ({'1': 'stirring', '2': 'waste', '3': 'media'}, 'auto', '3', False, False),          # unit_config moved media to 3
    ({'1': 'stirring', '2': 'media'}, '3', '2', True, False),                            # json contradicts: [PWM] wins
    ({'2': 'media', '3': 'media'}, '3', '3', True, False),                               # ambiguous: json picks
    ({'2': 'media', '3': 'media'}, 'auto', None, False, True),
    ({'1': 'stirring'}, '2', '2', True, False),                                           # no media in [PWM]
    ({'1': 'stirring'}, 'auto', None, False, True),
    (None, None, None, False, True),
])
def test_media_channel_comes_from_the_pioreactor_pwm_config(case):
    pwm, conf, want, note, err = case
    from pioreactor_gravimetric.configuration import media_channel_from_pwm
    ch, n, e = media_channel_from_pwm(_Pio(pwm), conf)
    assert ch == want and bool(n) == note and bool(e) == err


def test_job_refuses_to_start_without_a_media_channel():
    job = jc._load_job()
    cfg = job.config
    orig = (getattr(cfg, 'has_section', None), getattr(cfg, 'items', None))
    cfg.has_section = lambda s: s == 'PWM'; cfg.items = lambda s: [('1', 'stirring')]
    try:
        p = jc._cfg(media_channel='auto')
        with pytest.raises(ValueError, match='no PWM channel is named media'):
            job.GravimetricFeed('w1', 'exp1', str(p))
        cfg.items = lambda s: [('1', 'stirring'), ('4', 'media')]
        j = job.GravimetricFeed('w1', 'exp1', str(p))
        assert j.media_channel == '4'
    finally:
        for k, v in zip(('has_section', 'items'), orig):
            if v is None: delattr(cfg, k)
            else: setattr(cfg, k, v)


def test_unreadable_pwm_section_is_reported_not_swallowed():
    from pioreactor_gravimetric.configuration import media_channel_from_pwm
    class Bad:
        def has_section(self, s): return True
        def items(self, s): raise RuntimeError('boom')
    ch, note, err = media_channel_from_pwm(Bad(), configured=None)
    assert ch is None and 'unreadable' in err
    ch, note, err = media_channel_from_pwm(Bad(), configured='2')
    assert ch == '2' and err is None and 'unreadable' in note
