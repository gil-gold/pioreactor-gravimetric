"""Bugs found in code review, each with the case that showed it."""
import json, threading
import pytest
from test_restart_continues_d import Rig, BASE, CYC, fresh
import test_job_contract as jc
from test_job_contract import leader_db, store, insert
from test_line_filling import feed

def events(r): return [json.loads(p) for t, p, _ in r.j.sent if t.endswith('/setpoint_event')]
def state(r): return json.loads(r.cfg.with_name('state.json').read_text())['experiments']['exp1']


def last_point(db): return db.execute("select status,effective_d_h from gravimetric_d_points where pioreactor_unit='w1' order by timestamp desc limit 1").fetchone()


def test_a_set_d_changed_while_the_job_was_off_is_recorded_and_the_chart_starts_again():
    r = fresh(BASE()); db = leader_db(); store(db, BASE().j.sent); assert last_point(db)[0] == 'ok'
    r.t += 2400; r.set = (.36, 10.0, 'chemostat'); r.dose = .27 * 1.2; r.start(); r.pwm(False); r.run(4.5 * CYC)
    e = events(r); assert len(e) == 1 and e[0]['previous_exchange_volume_ml'] == .3 and e[0]['exchange_volume_ml'] == .36
    store(db, r.j.sent); assert last_point(db)[1] is None                       # not a mean of the old and the new doses
    r.run(8 * CYC); d2 = leader_db(); store(d2, BASE().j.sent); store(d2, r.j.sent)
    s, d = last_point(d2); assert s == 'ok' and d == pytest.approx(.27 * 1.2 * 6 / 20, rel=.02) and r.j.effective_d_h == pytest.approx(d, rel=1e-3)


def test_the_same_set_d_after_a_long_stop_is_no_change():
    r = fresh(BASE()); r.t += 2400; r.start(); r.pwm(False); r.run(3 * CYC); assert not events(r)


def test_a_change_in_the_last_seconds_before_a_stop_is_recorded_at_the_next_start():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(2 * CYC); assert not events(r)
    r.set = (.45, 10.0, 'chemostat'); r.settings(); r.run(3); r.stop(); assert not events(r)
    r.t += 60; r.start(); r.pwm(False); r.run(CYC); e = events(r)
    assert len(e) == 1 and e[0]['previous_exchange_volume_ml'] == .3 and e[0]['exchange_volume_ml'] == .45 and state(r)['set'] == ['chemostat', .45, 10.0]


def test_a_change_while_off_allows_a_new_deviation_warning():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(CYC); r.stop(); p = r.cfg.with_name('state.json'); st = json.loads(p.read_text())
    st['experiments']['exp1']['deviation_reported'] = True; p.write_text(json.dumps(st))
    r.t += 2400; r.set = (.45, 10.0, 'chemostat'); r.start(); r.pwm(False); r.run(CYC); assert state(r)['deviation_reported'] is False


@pytest.mark.parametrize('bad', [None, 5, [], ['chemostat', .3], ['chemostat', 0, 10], ['chemostat', '.3', 10], [1, .3, 10], ['chemostat', float('inf'), 10], ['chemostat', True, 10]])
def test_a_damaged_saved_set_d_is_ignored(bad):
    f = jc._load_job().GravimetricFeed._saved_set
    assert f({'set': bad}) is None and f({'set': ['chemostat', .3, 33]}) == ('chemostat', .3, 33.)


def test_a_dose_that_could_not_be_measured_does_not_end_low_feed():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); feed(r, [.0] * 3); assert r.j.card_status == 'LOW FEED (3)'
    r.run((290 - r.t) % CYC); r.dose = 0.; r.run(80); r.level += .5; r.run(190)          # someone knocks the bench during an empty dose
    last = [json.loads(p) for t, p, _ in r.j.sent if t.endswith('/dose')][-1]; assert last['valid'] is False
    assert r.j.card_status == 'LOW FEED (3)' and not [m for _, m in r.j.logger.msgs if 'back to normal' in m]
    feed(r, [.0]); assert r.j.card_status == 'LOW FEED (4)'
    feed(r, [.27]); assert [m for _, m in r.j.logger.msgs if 'back to normal' in m] and 'LOW' not in r.j.card_status


def test_a_dose_record_delivered_twice_counts_once():
    from test_dline import stamp
    out = []
    for dup in (1, 2):
        db = leader_db(); insert(db, 'gravimetric_d_summary', experiment='e', pioreactor_unit='u', timestamp=stamp(-1), status='collecting', culture_volume_ml=20., window_hours=12, min_doses=5, max_uncertainty_pct=10)
        for k in range(40):
            for _ in range(dup if 25 <= k < 28 else 1): insert(db, 'gravimetric_doses', experiment='e', pioreactor_unit='u', timestamp=stamp(k * .5), valid=1, reason='ok', measured_ml=.3 + .003 * (k % 3 - 1))
        out.append(db.execute('select * from gravimetric_d_points order by timestamp').fetchall())
    assert out[0] == out[1] and len(out[0]) == 39


def test_two_threads_can_save_at_the_same_time(tmp_path=None):
    import tempfile; from pathlib import Path
    from pioreactor_gravimetric.configuration import save
    p = Path(tempfile.mkdtemp()) / 'x.json'; errors = []
    def work(k):
        for i in range(40):
            try: save({'k': k, 'i': i}, p)
            except Exception as e: errors.append(e)
    ts = [threading.Thread(target=work, args=(k,)) for k in range(3)]; [t.start() for t in ts]; [t.join() for t in ts]
    assert not errors and json.loads(p.read_text())['i'] == 39


def test_the_broken_lines_when_the_port_opens_are_not_counted():
    """Seen at every start on a Pioreactor (900 to 2500 lines before the first reading), and logged as if the scale were faulty."""
    from pioreactor_gravimetric.serial_reader import SerialJSON
    s = SerialJSON.__new__(SerialJSON); s.device_id = 'scale-01'; s.last_seq = None; s.error_count = s.seq_gaps = s.bad_lines = s._mismatch_run = 0; s.last_error = None
    good = lambda n: json.dumps({'v': 1, 'kind': 'sample', 'device': 'scale-01', 'seq': n, 'raw': 400000 + n}).encode()
    for _ in range(913): assert s.parse_line(b'\xff\x00{', 0.) is None
    assert s.bad_lines == 913 and s.parse_line(good(1), 1.).raw == 400001 and s.bad_lines == 0
    s.parse_line(b'{"v":1,', 2.); s.parse_line(good(2), 3.); assert s.bad_lines == 1 and s.seq_gaps == 0      # one that comes later is counted


@pytest.mark.parametrize('retained', [False, True])
def test_the_first_dose_of_a_new_experiment_is_not_lost(retained):
    """Seen on a Pioreactor: in a new experiment the broker holds no pump state, so the first pump message is the
    first dose itself. It was taken for the state at the start, and the dose was never recorded."""
    import types
    job = jc._load_job(); clock = [1000.]; job.time = types.SimpleNamespace(monotonic=lambda: clock[0], time=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg()))
    def pwm(channels, kept=False): m = jc._msg({'channels': channels}); m.retain = kept; j._on_pwm(m)
    pwm({'3': 100}, retained); clock[0] = 1005; pwm({})
    assert len(j.engine.doses) == (0 if retained else 1)            # a pump that already ran when the job started is still no dose
    if not retained: assert (j.engine.doses[0].start, j.engine.doses[0].stop) == (1000., 1005.)
    clock[0] = 1300; pwm({'3': 100}); clock[0] = 1305; pwm({}); assert len(j.engine.doses) == (1 if retained else 2)
