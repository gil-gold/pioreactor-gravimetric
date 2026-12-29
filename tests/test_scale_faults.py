"""The scale fails: corrupted lines, unplugged, silent, frozen, at the rail, port taken. The job keeps
running, says so on the card, and shows no number that is not current. Off-target (stubs)."""
import json, os, sqlite3, sys, tempfile, threading, time as _time, types
from pathlib import Path
import pytest
import test_job_contract as jc
from test_job_contract import _job, _chemostat, _sched, _spy, _published, _StallingSerial, leader_db, store
from pioreactor_gravimetric import calibration as calm
from pioreactor_gravimetric.core import Cal, DoseEngine, Dose

SHOWN = ('effective_d_h', 'card_d', 'card_vs_set', 'card_doubling', 'card_dose', 'card_dose_sd', 'card_basis', 'card_weight')


def test_corrupted_serial_lines_are_counted_not_fatal():
    from test_reports_and_serial import _reader_with_lines
    bad = ['{"v":1,"device":"scale-01","kind":"sample","seq":0,"ms":1,"raw":700}',   # reading has begun: from here on every broken line counts
           '{"v":1,"device":"scale-01","kind":"sample","sq":1,"ms":1,"raw":100}',    # lost byte in a key
           '{"v":1,"device":"scale-01","kind":"sample","seq":2,"ms":1,"rw":100}',
           '{"v":1,"device":"scale-01","kind":"sample","seq":3,"ms":1,"raw":null}',
           '12345', '[1,2]', '{"v":1,"device":"scale-0","kind":"sample","seq":4,"ms":1,"raw":1}',  # 1 mismatch
           '\x00\xff garbage',
           '{"v":1,"device":"scale-01","kind":"sample","seq":5,"ms":1,"raw":777}']
    s = _reader_with_lines(bad)
    out = s.read(.1)
    assert [x.raw for x in out] == [700, 777] and s.bad_lines == 7


class _FlakySerial:
    """First open fails like an unplugged USB; then streams a steady mass with real-like noise (+-3 counts)."""
    def __init__(self, clock, j_ref, end_t):
        self.clock, self.j_ref, self.end_t, self.opens = clock, j_ref, end_t, 0
        self.error_count = 0; self.last_error = None; self.seq_gaps = 0; self.bad_lines = 0
    def __call__(self, *a):
        self.opens += 1
        if self.opens == 1: raise FileNotFoundError('/dev/serial/by-id/test')
        return self
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def read(self, timeout):
        sr = sys.modules['pioreactor_gravimetric.serial_reader']
        self.clock[0] += .1
        if self.clock[0] >= self.end_t: self.j_ref[0]._stop.set()
        return [sr.Sample(self.clock[0], 500000 + int(self.clock[0] * 10) % 7 - 3, 1, 'scale-01')]


def test_reader_reconnects_after_usb_loss_and_reports_it():
    job = jc._load_job(); clock = [0.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg(reconnect_initial_s=.01, publish_interval_s=5)))
    ref = [j]; fake = _FlakySerial(clock, ref, 30); job.SerialJSON = fake
    j._reader()
    seen = [v for k, v in j.setting_pubs if k == 'measurement_status']
    assert 'scale_disconnected' in seen and fake.opens == 2
    assert j.measurement_status != 'scale_disconnected'                  # recovered
    assert any(t.endswith('/d_summary') for t, _, _ in j.sent)


def test_silent_scale_clears_values_reopens_the_port_and_recovers():
    starts = [600 + 1200 * k for k in range(9)]
    job, clock, p, j = _job(publish_interval_s=300, window_hours=2, no_data_s=30, reconnect_initial_s=.001, reconnect_max_s=.001)
    fake = _StallingSerial(job, clock, _chemostat(starts), 4 * 3600 + 600, _sched(starts), stall_t=3 * 3600 + 60)
    job.SerialJSON = fake; fake.j = j
    seen = []
    orig = j._set
    def spy(k, v): seen.append((clock[0], k, v)); orig(k, v)
    j._set = spy
    j._reader()
    t_fault = [t for t, k, v in seen if k == 'measurement_status' and v == 'scale_no_data']
    assert t_fault and 3 * 3600 + 60 < t_fault[0] < 3 * 3600 + 60 + 40           # within no_data_s
    assert any(k == 'effective_d_h' and v is not None for t, k, v in seen if t < t_fault[0])      # a D was shown before
    after = {k: v for t, k, v in seen if t == t_fault[0]}
    assert all(after[k] is None for k in SHOWN)
    assert fake.opens >= 2                                                         # port closed and reopened
    i_fault = next(i for i, (t, k, v) in enumerate(seen) if k == 'measurement_status' and v == 'scale_no_data')
    assert any(k == 'measurement_status' and v == 'starting' for t, k, v in seen[i_fault:])         # recovered
    assert any(k == 'card_weight' and v is not None for t, k, v in seen[i_fault:])                # values return


def test_silent_scale_that_never_recovers_never_shows_a_number():
    starts = [600 + 1200 * k for k in range(4)]
    job, clock, p, j = _job(publish_interval_s=300, window_hours=2, no_data_s=30, reconnect_initial_s=.001, reconnect_max_s=.001)
    fake = _StallingSerial(job, clock, _chemostat(starts), 4 * 3600, _sched(starts), stall_t=5000, recover_on_reopen=False)
    job.SerialJSON = fake; fake.j = j
    j._reader()
    assert j.measurement_status == 'scale_no_data', (j.measurement_status, fake.opens, clock[0])
    assert all(getattr(j, k) is None for k in SHOWN) and j.card_status == 'No scale data'


def test_d_and_mass_are_cleared_while_the_scale_is_unplugged():
    starts = [600 + 1200 * k for k in range(12)]
    job, clock, p, j = _job(publish_interval_s=300, window_hours=2, reconnect_initial_s=.001, reconnect_max_s=.001)
    fake = jc._FakeSerial(job, clock, _chemostat(starts), 4 * 3600, _sched(starts)); fake.j = j
    state = {'n': 0}
    class Unplug:
        def __call__(self, *a):
            state['n'] += 1
            if state['n'] == 1: return fake
            clock[0] += 60
            if clock[0] > 8 * 3600: j._stop.set()
            raise FileNotFoundError('/dev/serial/by-id/x')
    orig_read = fake.read
    def read(t):
        out = orig_read(t)
        if clock[0] >= 4 * 3600: raise OSError('USB serial disconnected')
        return out
    fake.read = read; fake._stop_at = None
    job.SerialJSON = Unplug()
    fake.end_t = float('inf')
    j._reader()
    assert j.measurement_status == 'scale_disconnected'
    assert all(getattr(j, k) is None for k in SHOWN) and j.card_status == 'Scale unplugged'


def test_a_second_process_cannot_open_the_scale_port_while_the_job_has_it():
    import pioreactor_gravimetric.serial_reader as sr
    held = set()
    class F:
        LOCK_EX = 2; LOCK_NB = 4
        @staticmethod
        def flock(fd, op):
            if fd in held: raise BlockingIOError()
            held.add(fd)
    saved = (sr.fcntl, sr.os.open, sr.os.close)
    closed = []
    sr.fcntl = F; sr.os.open = lambda *a: 7; sr.os.close = lambda fd: closed.append(fd)
    try:
        a = sr.SerialJSON('/dev/serial/by-id/x', 115200, 's')
        with pytest.raises(OSError, match='in use'):
            sr.SerialJSON('/dev/serial/by-id/x', 115200, 's')
        assert closed == [7]                                                     # the refused fd is closed
    finally:
        sr.fcntl, sr.os.open, sr.os.close = saved


def test_serial_open_failure_after_open_closes_the_descriptor():
    import pioreactor_gravimetric.serial_reader as sr
    saved = (sr.os.open, sr.os.close, sr.termios.tcgetattr, sr.fcntl)
    closed = []
    sr.os.open = lambda *a: 9; sr.os.close = lambda fd: closed.append(fd); sr.fcntl = None
    def bad(fd): raise sr.termios.error(25, 'Inappropriate ioctl') if hasattr(sr.termios, 'error') else OSError(25, 'not a tty')
    sr.termios.tcgetattr = bad
    try:
        for _ in range(5):
            with pytest.raises(Exception): sr.SerialJSON('/dev/serial/by-id/x', 115200, 's')
        assert closed == [9] * 5
    finally:
        sr.os.open, sr.os.close, sr.termios.tcgetattr, sr.fcntl = saved


def test_job_warns_when_the_port_is_not_a_by_id_path():
    job, clock, p, j = _job(serial_port='/dev/ttyACM0')
    assert any('by-id' in m for l, m in j.logger.msgs if l == 'W')
    job, clock, p, j = _job()
    assert not any('by-id' in m for l, m in j.logger.msgs)


def test_hx711_rail_value_is_a_sensor_error_not_a_mass():
    jc._load_job(); sr = sys.modules['pioreactor_gravimetric.serial_reader']
    s = sr.SerialJSON.__new__(sr.SerialJSON)
    s.device_id = 'scale-01'; s.last_seq = None; s.error_count = 0; s.last_error = None
    s.seq_gaps = 0; s.bad_lines = 0; s._mismatch_run = 0; s.rail_hits = 0
    for raw in (8388607, -8388608):
        line = json.dumps({'v': 1, 'device': 'scale-01', 'kind': 'sample', 'seq': 1, 'ms': 1, 'raw': raw}).encode()
        assert s.parse_line(line, 0.) is None
    assert s.error_count == 2 and s.rail_hits == 2 and s.last_error == 'hx711_rail'
    ok = json.dumps({'v': 1, 'device': 'scale-01', 'kind': 'sample', 'seq': 2, 'ms': 1, 'raw': 8388606}).encode()
    assert s.parse_line(ok, 0.).raw == 8388606


def test_flat_plateau_is_not_a_valid_zero_dose():
    e = DoseEngine(Cal(0, 1000, 1, 20), settle_s=10, min_plateau_s=60); e.min_signal_sd_g = 2e-4
    for t in range(0, 1300): e.add_mass(t + .5, 500.0)          # frozen: identical value
    e.pump(600, True); e.reported(600.1, .3); e.pump(602, False); e.flush(); e.pump(1250, True)
    d = e.doses[0]
    assert d.valid is False and d.reason == 'flat_signal' and d.measured_ml is None


class _FreezingSerial(jc._FakeSerial):
    """Normal noisy data, then from freeze_t the raw value is constant (frozen HX711
    or a loose DOUT wire: the Arduino keeps streaming the last value)."""
    def __init__(self, *a, freeze_t, value=None, **k):
        super().__init__(*a, **k); self.freeze_t = freeze_t; self.value = value; self.opens = 0; self.bad_lines = 0
    def __call__(self, *a): self.opens += 1; return self
    def read(self, timeout):
        out = super().read(timeout)
        sr = sys.modules['pioreactor_gravimetric.serial_reader']
        if self.clock[0] >= self.freeze_t:
            v = self.value if self.value is not None else 400000
            out = [sr.Sample(s.t_monotonic, v, s.seq, s.device) for s in out]
        return out


@pytest.mark.parametrize('value', [None, 8388606])
def test_frozen_scale_never_reports_ok_with_d_zero(value):
    starts = [600 + 1200 * k for k in range(12)]
    job, clock, p, j = _job(publish_interval_s=300, window_hours=1.5, reconnect_initial_s=.001, reconnect_max_s=.001)
    fake = _FreezingSerial(job, clock, _chemostat(starts), 4 * 3600, _sched(starts), freeze_t=2 * 3600, value=value)
    job.SerialJSON = fake; fake.j = j
    seen = _spy(j, clock)
    j._reader()
    stuck = [t for t, k, v in seen if k == 'measurement_status' and v == 'scale_stuck']
    assert stuck and stuck[0] < 2 * 3600 + 90                         # within stuck_s (60 s) + one batch
    # never 'ok' with D = 0 / bias -100 after the freeze, and every value cleared
    for t, k, v in seen:
        if t >= 2 * 3600 and k == 'effective_d_h': assert v is None or v > 0.01
    assert any(k == 'effective_d_h' and v is not None for t, k, v in seen)
    assert j.measurement_status == 'scale_stuck', [(t, v) for t, k, v in seen if k == 'measurement_status'][-6:]
    assert all(getattr(j, k) is None for k in SHOWN) and j.card_status == 'Scale frozen'
    # no dose measured on the frozen signal is valid
    for r in _published(j, 'dose'):
        if r['valid'] and r['measured_ml'] is not None: assert r['measured_ml'] > .2, r
    for r in _published(j, 'd_summary'):
        assert r['effective_d_h'] is None or r['effective_d_h'] > .01


def test_sensor_errors_are_logged_at_1_10_100_and_corrupted_lines_from_100():
    job, clock, p, j = _job(); ser = types.SimpleNamespace(error_count=0, bad_lines=0, last_error='hx711_not_ready', seq_gaps=0); r = j.engine.summary(0.)
    for n in range(1, 301): ser.error_count = ser.bad_lines = n; j._summary(dict(r), None, None, ser)
    w = [m for l, m in j.logger.msgs if l == 'W' and 'sensor errors' in m]; c = [m for l, m in j.logger.msgs if 'corrupted readings' in m]
    assert [int(m.split('reported ')[1].split()[0]) for m in w] == [1, 10, 100] and len(c) == 1 and c[0].startswith('100 ')
