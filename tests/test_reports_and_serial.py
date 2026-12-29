"""Pump reports find their dose; bad serial lines; the command-line calibration tool. termios is stubbed on Windows."""
from pathlib import Path
import sys, types, json, os, tempfile, importlib.util
import pytest

if 'termios' not in sys.modules:
    t = types.ModuleType('termios')
    for k, v in dict(CS8=0, CREAD=0, CLOCAL=0, B115200=0, VMIN=6, VTIME=5, TCSANOW=0, TCIFLUSH=0).items():
        setattr(t, k, v)
    t.tcgetattr = lambda fd: [0, 0, 0, 0, 0, 0, [0] * 32]; t.tcsetattr = lambda *a: None; t.tcflush = lambda *a: None
    sys.modules['termios'] = t

from pioreactor_gravimetric.core import Cal, DoseEngine


def feed(e, a, b, fn):
    for s in range(int(a), int(b)):
        for k in range(10):
            e.add_mass(s + k / 10, fn(s + k / 10))
    e.flush()


def test_report_before_pump_start_is_attached():
    e = DoseEngine(Cal(0, 1000, 1, 20))
    assert e.reported(99.2, .3) is False          # arrives before PWM-on
    e.pump(100, True); e.pump(101, False)
    assert e.doses[-1].reported_ml == pytest.approx(.3)


def test_report_after_pump_is_attached_once():
    e = DoseEngine(Cal(0, 1000, 1, 20))
    e.pump(100, True); e.pump(101, False)
    assert e.reported(103, .3) is True
    assert e.doses[-1].reported_ml == pytest.approx(.3)


def test_far_report_not_attached_to_wrong_dose():
    e = DoseEngine(Cal(0, 1000, 1, 20))
    e.pump(100, True); e.pump(101, False)
    e.reported(700, .3)                               # 10 min later, no pump
    assert e.doses[-1].reported_ml is None      # 1.0: no report = None, never 0
    e.pump(1500, True); e.pump(1501, False)           # stale pending report must not attach
    assert e.doses[-1].reported_ml is None      # 1.0: no report = None, never 0


def test_report_goes_to_nearest_of_two_doses():
    e = DoseEngine(Cal(0, 1000, 1, 20)); e.pump_merge_s = 0   # runs 9 s apart would otherwise be one dose (subdose rounds)
    e.pump(100, True); e.pump(101, False)
    e.pump(110, True); e.pump(111, False)
    e.reported(109.5, .3)
    assert e.doses[0].reported_ml is None and e.doses[1].reported_ml == pytest.approx(.3)


def test_full_cycle_with_early_report_and_measurement():
    e = DoseEngine(Cal(0, 1000, 1, 20), settle_s=10, min_plateau_s=60)
    feed(e, 0, 600, lambda t: 100.0)
    e.reported(599.5, .3); e.pump(600, True); e.pump(602, False)
    feed(e, 602, 1200, lambda t: 99.7)
    e.pump(1200, True)
    d = e.doses[0]
    assert d.valid and d.measured_ml == pytest.approx(.3, abs=.005) and d.reported_ml == pytest.approx(.3)


def _reader_with_lines(lines):
    sr = importlib.import_module('pioreactor_gravimetric.serial_reader')
    payload = ("\n".join(lines) + "\n").encode()
    sr.os = types.SimpleNamespace(**{k: getattr(os, k) for k in dir(os) if not k.startswith('__')})
    sr.os.open = lambda *a: 5; sr.os.close = lambda fd: None
    sr.os.O_RDWR = sr.os.O_NOCTTY = sr.os.O_NONBLOCK = 0  # absent on Windows
    state = {'sent': False}
    def rd(fd, n):
        if state['sent']: return b'x'  # no newline -> nothing more parsed
        state['sent'] = True; return payload
    sr.os.read = rd
    sr.select = types.SimpleNamespace(select=lambda r, w, x, t: (r, [], []))
    return sr.SerialJSON('/dev/ttyUSB0', 115200, 'scale-01')


def test_hx711_error_line_is_counted_not_fatal():
    s = _reader_with_lines([
        '{"v":1,"device":"scale-01","kind":"sample","seq":1,"ms":1,"raw":100}',
        '{"v":1,"device":"scale-01","kind":"error","reason":"hx711_not_ready"}',
        '{"v":1,"device":"scale-01","kind":"sample","seq":3,"ms":3,"raw":101}'])
    out = s.read(.1)
    assert [x.raw for x in out] == [100, 101]
    assert s.error_count == 1 and s.last_error == 'hx711_not_ready' and s.seq_gaps == 1


def test_device_mismatch_is_fatal_only_when_persistent():
    # 1.0: one corrupted device name is a bad line; 20 in a row is another scale
    s = _reader_with_lines(['{"v":1,"device":"scale-02","kind":"sample","seq":1,"ms":1,"raw":100}'])
    assert s.read(.1) == [] and s.bad_lines == 1
    s = _reader_with_lines(['{"v":1,"device":"scale-02","kind":"sample","seq":%d,"ms":1,"raw":100}' % k for k in range(20)])
    try:
        s.read(.1); assert False, 'expected RuntimeError'
    except RuntimeError as e:
        assert 'mismatch' in str(e)


