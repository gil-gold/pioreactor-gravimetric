"""After a restart of the job D continues from the doses already measured."""
import functools, json, os, random, sys, types
from datetime import datetime
from pathlib import Path
import pioreactor_gravimetric as G
import pytest

ROOT = Path(G.__file__).parents[1]
os.environ['GRAV_PLUGIN_DIR'] = str(ROOT)
import test_job_contract as jc
CYC = 600.0; WALL = 1.8e9


class Rig:
    """The real job.py on a virtual clock; a restart gets a new monotonic origin (as after a reboot)."""
    def __init__(self, **cfg): self.t = 0.0; self.dose = .27; self.cfg = jc._cfg(**{'min_events': 5, 'window_hours': 1, **cfg}); self.level = 300.0; self.rnd = random.Random(1); self.set = (.3, 10.0, 'chemostat'); self.start()
    def start(self, origin=1000.0, exp='exp1'):
        self.job = jc._load_job(); self.o = origin - self.t
        self.job.time = types.SimpleNamespace(monotonic=lambda: self.o + self.t, time=lambda: WALL + self.t)
        class Clock(datetime):                      # the timestamps follow the same virtual clock
            @classmethod
            def now(cls, tz=None): return datetime.fromtimestamp(WALL + self.t, tz)
        self.job.datetime = Clock
        self.j = self.job.GravimetricFeed('w1', exp, str(self.cfg)); self.settings()
    def settings(self):
        for k, v in zip(('exchange_volume_ml', 'duration', 'automation_name'), self.set):
            self.j._on_automation(types.SimpleNamespace(topic=f'x/dosing_automation/{k}', payload=json.dumps({'value': v}).encode()))
    def pwm(self, on): self.j._on_pwm(types.SimpleNamespace(payload=json.dumps({'channels': {'3': 80 if on else 0}}).encode()))
    def run(self, seconds, down=False):
        ser = types.SimpleNamespace(error_count=0, seq_gaps=0, bad_lines=0, last_error=None)
        for _ in range(int(seconds)):
            ph = self.t % CYC
            if ph == 300 and not down: self.pwm(True); self.j._on_dose(types.SimpleNamespace(payload=json.dumps({'event': 'add_media', 'volume_change': self.set[0]}).encode()))
            if 300 <= ph < 305: self.level -= (self.dose(self.t) if callable(self.dose) else self.dose) / 5
            if ph == 305 and not down: self.pwm(False)
            self.t += 1
            if not down: self.j._process(ser, [types.SimpleNamespace(t_monotonic=self.o + self.t - .5, raw=self.level * 1000 + self.rnd.gauss(0, 3))])
    def stop(self):
        with self.j._lock: self.j.engine.finalize_due(); self.j.engine.finalize_tail(self.job.time.monotonic()); out = self.j._collect_doses()
        self.j._emit(out)
        if out: self.j._save_history()
    def summaries(self): return [json.loads(p) for t, p, _ in self.j.sent if t.endswith('/d_summary')]
    def doses(self): return [json.loads(p)['timestamp'] for t, p, _ in self.j.sent if t.endswith('/dose')]
    @property
    def hist(self): return self.cfg.with_name('dose_history.json')


@functools.lru_cache(None)
def BASE():
    r = Rig(); r.pwm(False); r.run(9 * CYC); r.stop(); return r


def fresh(base):
    import copy, shutil, tempfile
    r = Rig.__new__(Rig); r.__dict__.update({k: v for k, v in base.__dict__.items() if k not in ('j', 'job')}); r.rnd = random.Random(2)
    d = Path(tempfile.mkdtemp()); [shutil.copy(f, d) for f in base.cfg.parent.glob('*.json')]; r.cfg = d / 'config.json'; return r


@pytest.mark.parametrize('origin', [1000.0, 5.0])
def test_d_is_shown_right_after_the_restart_and_no_dose_is_sent_twice(origin):
    base = BASE(); r = fresh(base); old = base.summaries()[-1]; sent = base.doses()
    r.run(120, down=True); r.start(origin); r.pwm(False); r.run(60)
    s = r.summaries()[0]; assert s['status'] == 'ok' and s['doses_used'] >= 6
    assert s['effective_d_h'] == pytest.approx(.27 * 6 / 20, rel=.01) and s['effective_d_h'] == pytest.approx(old['effective_d_h'], rel=.01)
    assert r.j.effective_d_h is not None and any('continues' in m for _, m in r.j.logger.msgs)
    r.run(3 * CYC); assert not set(sent) & set(r.doses()) and len(r.doses()) >= 2
    assert r.summaries()[-1]['effective_d_h'] == pytest.approx(.081, rel=.01)


def test_the_last_dose_is_kept_with_an_open_cycle():
    base = BASE(); h = json.loads(base.hist.read_text()); assert h['version'] == 2 and len(h['doses']) == 9
    assert all(abs(d['cycle_end'] - d['start'] - CYC) < 2 for d in h['doses'][:-1]) and h['doses'][-1]['cycle_end'] is None
    r = fresh(base); r.start(); r.pwm(False); ds = list(r.j.engine.doses); assert ds[-1].cycle_end is None and ds[-1].valid and len(r.j.engine.cycles()) == 8
    assert ds[-1].measured_ml == h['doses'][-1]['measured_ml']
    r.run(2 * CYC); assert len(r.j.engine.cycles()) >= 9 and r.j.engine.cycles()[8][2] == pytest.approx(.27, abs=.01)      # the first dose after the restart closed it


def test_a_dose_before_a_set_d_change_does_not_come_back_after_a_restart():
    """The set D changes, and the job restarts before the next dose: the last dose at the old set D must not open the new D."""
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); r.set = (.6, 10.0, 'chemostat'); r.settings(); r.run(20)
    assert r.j.engine.rate_change_t is not None and len(r.j.engine.cycles()) == 0
    r.stop(); r.j._save_history(); r.start(); r.pwm(False); r.dose = .54; r.run(2 * CYC)
    assert all(m is None or m > .5 for _, _, m in r.j.engine.cycles()), r.j.engine.cycles()


def test_an_older_history_file_is_accepted():
    """Version 1: more fields per dose, and without the last dose."""
    r = fresh(BASE()); h = json.loads(r.hist.read_text()); h['version'] = 1; h['doses'].pop()
    for d in h['doses']: d.update(pre_duration_s=120.0, post_duration_s=120.0, pw_valid=True, pw_measured_ml=.27, pw_reason='ok', unreliable=False)
    r.hist.write_text(json.dumps(h)); r.start(); r.pwm(False); r.run(60)
    assert len(r.j.engine.doses) == 8 and r.summaries()[0]['effective_d_h'] == pytest.approx(.081, rel=.01)
    r.run(3 * CYC); assert all(s['effective_d_h'] == pytest.approx(.081, rel=.01) for s in r.summaries()), [s['effective_d_h'] for s in r.summaries()]
    assert json.loads(r.hist.read_text())['version'] == 2


@pytest.mark.parametrize('missed', [1, 2])
def test_doses_given_while_the_job_was_off_make_a_pause_not_a_wrong_d(missed):
    """The job is off over `missed` pump runs (the culture is fed, nobody weighs it)."""
    base = BASE(); r = fresh(base); true = .27 * 6 / 20
    for _ in range(int(missed * CYC)):
        if 300 <= r.t % CYC < 305: r.level -= .27 / 5
        r.t += 1
    r.start(); r.pwm(False); r.run(4 * CYC); cy = r.j.engine.cycles(); long = [c for c in cy if c[1] - c[0] > 1.5 * CYC / 3600]
    assert len(long) == 1 and long[0][1] - long[0][0] == pytest.approx((missed + 1) * CYC / 3600, abs=.01)
    shown = [s['effective_d_h'] for s in r.summaries() if s['effective_d_h'] is not None]
    assert shown and all(d == pytest.approx(true, rel=.015) for d in shown), shown


def test_a_different_set_d_starts_again():
    base = BASE(); r = fresh(base); r.set = (.3, 8.0, 'chemostat'); r.start(); r.pwm(False); r.run(60)
    assert r.j.effective_d_h is None and all(s['effective_d_h'] is None for s in r.summaries())
    e = [json.loads(p) for t, p, _ in r.j.sent if t.endswith('/setpoint_event')]; assert len(e) == 1 and e[0]['previous_duration_min'] == 10
    assert json.loads(r.hist.read_text())['doses'] == []


def test_a_long_stop_starts_again():
    base = BASE(); r = fresh(base); r.t += 1900; r.start(); r.run(60)
    assert not r.j.engine.doses and any('min ago' in m for _, m in r.j.logger.msgs)


@pytest.mark.parametrize('what', ['experiment', 'calibration', 'density'])
def test_another_experiment_calibration_or_density_starts_again(what):
    base = BASE(); r = fresh(base); c = json.loads(r.cfg.read_text())
    if what == 'calibration': c['counts_per_g'] = 1001.0
    if what == 'density': c['density_g_ml'] = 1.01
    r.cfg.write_text(json.dumps(c)); r.start(exp='exp2' if what == 'experiment' else 'exp1'); assert not r.j.engine.doses


@pytest.mark.parametrize('bad', ['', '{', '[]', 'null', '{"version":1}', 'order', 'nan', 'text', 'future'])
def test_a_damaged_file_never_stops_the_job(bad):
    base = BASE(); r = fresh(base); h = json.loads(r.hist.read_text())
    if bad == 'order': h['doses'].reverse()
    if bad == 'nan': h['doses'][2]['measured_ml'] = float('nan')
    if bad == 'text': h['doses'][2]['start'] = 'x'
    if bad == 'future': r.t -= 7200
    r.hist.write_text(json.dumps(h) if bad in ('order', 'nan', 'text', 'future') else bad); r.start(); assert not r.j.engine.doses


def test_an_invalid_dose_stays_invalid_and_is_never_zero():
    base = BASE(); r = fresh(base); h = json.loads(r.hist.read_text()); h['doses'][3].update(valid=False, reason='window_step', measured_ml=None); r.hist.write_text(json.dumps(h))
    r.start(); r.pwm(False); d = list(r.j.engine.doses)[3]; assert not d.valid and d.measured_ml is None
    r.run(60); s = r.summaries()[0]; assert s['doses_used'] == s['doses_total'] - 1 and s['effective_d_h'] == pytest.approx(.081, rel=.01)


def test_no_file_behaves_as_before():
    r = Rig(); assert not r.j.engine.doses and r.j._next_summary == 0


def test_the_first_summary_waits_for_the_retained_dosing_settings():
    """1.2.4: a summary before they arrive has no set D and would put a gap in the set D line."""
    r = Rig.__new__(Rig); r.t = 0.0; r.dose = .27; r.cfg = jc._cfg(min_events=5, window_hours=1); r.level = 300.0; r.rnd = random.Random(1); r.set = (.3, 10.0, 'chemostat')
    r.settings = lambda: None; r.start(); r.pwm(False); r.run(12); assert not r.summaries()
    del r.settings; r.settings(); r.run(10); s = r.summaries(); assert len(s) == 1 and s[0]['set_d_h'] == pytest.approx(.09)
