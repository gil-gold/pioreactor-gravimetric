"""The first calibration on a Pioreactor without config.json (or with the untouched template), from the UI: the one
connected scale is found, other ports are never opened, and config.json is written on Save only."""
import json, sys, types
import pytest
import test_scale_session as ts

K = 1264.759


class Port:
    """Stands for SerialJSON: records every open; one device id per port; `mass` is on the scale."""
    opened = []; devices = {'/dev/serial/by-id/A': ['scale-09']}; mass = 0.
    def __init__(self, port, baud, device_id): Port.opened.append(port); self.ids = Port.devices[port]
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def read(self, timeout): return [types.SimpleNamespace(device=d, raw=1000 + K * Port.mass + (i % 5 - 2)) for i, d in enumerate(self.ids * 5)]


class OnlyModules:
    """The stubs of test_scale_session, without its patched config functions: here the real ones are checked."""
    def __init__(self, mp): self.setitem, self.delitem, self.syspath_prepend = mp.setitem, mp.delitem, mp.syspath_prepend
    def setattr(self, *a): pass


def setup(monkeypatch, tmp_path, ports=('/dev/serial/by-id/A',), running=False, devices=None):
    C, S = ts._stub_pioreactor(OnlyModules(monkeypatch), running)
    import pioreactor_gravimetric.configuration as conf
    path = tmp_path / 'gravimetric_feed' / 'config.json'; monkeypatch.setattr(conf, 'DEFAULT', path); monkeypatch.setattr(conf, 'LEGACY', [])
    monkeypatch.setitem(sys.modules, 'pioreactor_gravimetric.serial_reader', types.SimpleNamespace(SerialJSON=Port, list_ports=lambda: list(ports)))
    Port.opened = []; Port.mass = 0.; Port.devices = devices or {'/dev/serial/by-id/A': ['scale-09']}
    clock = iter(range(10 ** 9)); monkeypatch.setattr(C, 'time', types.SimpleNamespace(monotonic=lambda: next(clock) * .5, strftime=lambda *a: 'utc', gmtime=lambda: None))
    for f in ('capture', 'detect_device'): monkeypatch.setattr(C, f, lambda *a, f=getattr(C, f), **k: f(*a, **{'clock': C.time.monotonic, **k}))
    return C, S, path


def walk(S, ses, masses=(100, 300, 500)):
    ctx = ts.Ctx(ses); step = S.Intro()
    ctx.inputs = ts.Inputs({}); step = step.advance(ctx); ctx.inputs = ts.Inputs({'mass_count': len(masses)}); step = step.advance(ctx)
    Port.mass = 0.; step = step.advance(ctx)
    for m in masses: ctx.inputs = ts.Inputs({'mass_g': m}); step = step.advance(ctx); Port.mass = m; step = step.advance(ctx)
    return ctx, step


def test_no_config_the_scale_is_found_and_config_is_written_on_save(monkeypatch, tmp_path):
    C, S, path = setup(monkeypatch, tmp_path); ses = S.start_scale_session('media_scale')
    assert ses.data['serial_port'] == '/dev/serial/by-id/A' and ses.data['device_id'] == 'scale-09' and not path.exists()
    ctx, step = walk(S, ses); assert type(step) is S.ReviewPoints and not path.exists()                       # nothing yet: a session can be left
    step.save(ctx, [0, 1, 2, 3]); c = json.loads(path.read_text())
    assert c['serial_port'] == '/dev/serial/by-id/A' and c['device_id'] == 'scale-09' and c['counts_per_g'] == pytest.approx(K, rel=1e-4) and len(ctx.stored) == 1
    import pioreactor_gravimetric.configuration as conf
    assert set(conf.REQUIRED) <= set(conf.load(str(path)))                                                      # the job starts with it


def test_the_untouched_template_counts_as_no_config(monkeypatch, tmp_path):
    C, S, path = setup(monkeypatch, tmp_path); path.parent.mkdir(); path.write_text(json.dumps({'serial_port': 'REPLACE_ME', 'device_id': 'REPLACE_ME'}))
    ses = S.start_scale_session('media_scale'); ctx, step = walk(S, ses); step.save(ctx, [0, 1, 2, 3]); assert json.loads(path.read_text())['device_id'] == 'scale-09'


@pytest.mark.parametrize('ports', [('/dev/serial/by-id/A', '/dev/serial/by-id/B'), ()])
def test_several_ports_or_none_are_refused_without_opening_any(monkeypatch, tmp_path, ports):
    C, S, path = setup(monkeypatch, tmp_path, ports)
    with pytest.raises(ValueError, match='leave only this scale' if ports else 'No scale found'): S.start_scale_session('media_scale')
    assert Port.opened == [] and not path.exists()


def test_nothing_is_opened_while_the_job_runs(monkeypatch, tmp_path):
    C, S, path = setup(monkeypatch, tmp_path, running=True)
    with pytest.raises(ValueError, match='Stop the gravimetric_feed job'): S.start_scale_session('media_scale')
    assert Port.opened == []


@pytest.mark.parametrize('ids', [[], ['a', 'b']])
def test_a_port_that_is_no_scale_is_reported_like_the_other_problems(monkeypatch, tmp_path, ids):
    """start_scale_session reports every problem as a ValueError (what Pioreactor does with another type was not checked here)."""
    C, S, path = setup(monkeypatch, tmp_path, devices={'/dev/serial/by-id/A': ids})
    with pytest.raises(ValueError): S.start_scale_session('media_scale')
    assert not path.exists()


def test_an_existing_config_is_used_as_it_is_and_no_port_is_searched(monkeypatch, tmp_path):
    C, S, path = setup(monkeypatch, tmp_path, ports=('/dev/serial/by-id/A', '/dev/serial/by-id/B')); path.parent.mkdir()
    old = {'serial_port': '/dev/serial/by-id/A', 'device_id': 'scale-09', 'zero_counts': 5, 'counts_per_g': 1000., 'culture_volume_ml': 17., 'density_g_ml': 1.0, 'window_hours': 7}; path.write_text(json.dumps(old))
    ses = S.start_scale_session('media_scale'); assert Port.opened == []
    ctx, step = walk(S, ses); assert json.loads(path.read_text()) == old
    step.save(ctx, [0, 1, 2, 3]); c = json.loads(path.read_text()); assert c['window_hours'] == 7 and c['culture_volume_ml'] == 17. and c['counts_per_g'] == pytest.approx(K, rel=1e-4)
    assert json.loads(path.with_name('config.json.bak').read_text()) == old
