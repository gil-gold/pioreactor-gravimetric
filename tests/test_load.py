"""Load on the Worker: bounded buffers, memory plateau, a quick D computation, two threads."""
import sys, threading, time as _time, tracemalloc, types
from pathlib import Path
import test_job_contract as jc
from pioreactor_gravimetric import dline
from pioreactor_gravimetric.core import Cal, DoseEngine

ROOT = Path(__file__).resolve().parents[1]


def test_d_of_a_48_h_window_of_fast_dosing_is_computed_in_a_moment():
    cyc = [(k / 60, (k + 1) / 60, None if k % 7 == 0 else .03) for k in range(48 * 60)]          # a dose every minute
    t = _time.perf_counter(); r = dline.now(cyc, 48.001, 48, 5, 10); assert r['status'] == 'ok' and _time.perf_counter() - t < .5


def test_engine_memory_reaches_a_plateau_and_buffers_are_bounded():
    e = DoseEngine(Cal(0, 1, 1, 20), window_hours=2, history_hours=3); size = []
    tracemalloc.start()
    try:
        for s in range(8 * 3600):
            if s % 600 == 300: e.pump(s, True)
            if s % 600 == 302: e.pump(s, False)
            e.add_mass(s, 500 - (s // 600) * .3 + (s * 7919 % 7 - 3) / 1000)
            if s % 3600 == 3599: size.append(tracemalloc.get_traced_memory()[0] / 1e6)
    finally: tracemalloc.stop()
    assert len(e.samples) <= 3 * 3600 + 2 and e.doses.maxlen == 5000 and len(e.change_points) <= 100
    assert size[7] <= size[4] * 1.1 + .05, size                                                  # full from hour 3 on


def test_mqtt_thread_and_reader_thread_do_not_corrupt_the_engine():
    job = jc._load_job(); clock = [0.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg(publish_interval_s=60, window_hours=.5, min_events=2)))
    END = 4000.0
    starts = [300 + 240 * k for k in range(15)]
    def mass(t): return 500.0 - sum(.3 * min(1, max(0, (t - s) / 2)) for s in starts)
    fake = jc._FakeSerial(job, clock, mass, END, []); job.SerialJSON = fake; fake.j = j
    orig_read = fake.read
    def read(timeout):
        out = orig_read(timeout); _time.sleep(0); return out
    fake.read = read
    errors = []
    def mqtt():
        try:
            j._on_pwm(jc._msg({'channels': {}}))
            k = 0
            while not j._stop.is_set() and k < len(starts):
                if clock[0] >= starts[k]:
                    j._on_pwm(jc._msg({'channels': {'3': 100}}))
                    j._on_dose(jc._msg({'event': 'add_media', 'volume_change': .3}))
                    while clock[0] < starts[k] + 2 and not j._stop.is_set(): _time.sleep(0)
                    j._on_pwm(jc._msg({'channels': {}})); k += 1
                for _ in range(20): j._on_bioreactor(jc._t('bioreactor/current_volume_ml', b'20'))   # extra callback load
                _time.sleep(0)
        except Exception as e: errors.append(e)
    th = threading.Thread(target=mqtt); th.start()
    old = sys.getswitchinterval(); sys.setswitchinterval(1e-6)
    try: j._reader()
    finally: sys.setswitchinterval(old); j._stop.set(); th.join(10)
    assert not errors, errors
    assert j.measurement_status != 'reader_error', j.logger.msgs
    assert not [m for l, m in j.logger.msgs if l == 'E'], j.logger.msgs
    done = [d for d in j.engine.doses if d.cycle_end is not None]
    assert len(done) >= 10 and all(d.reason != 'pending' for d in done)
    assert sum(d.valid for d in done) >= len(done) - 2


# ------------------------------------------------------------------ soak load report + monitor


