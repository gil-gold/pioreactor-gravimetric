"""Raw counts to grams: fit, choice of the curve, the calibration protocol, and which calibration a job uses."""
import json, os, sqlite3, sys, tempfile, threading, time as _time, types
from pathlib import Path
import pytest
import test_job_contract as jc
from test_job_contract import _job, _chemostat, _sched, _spy, _published, _StallingSerial, leader_db, store
from pioreactor_gravimetric import calibration as calm
from pioreactor_gravimetric.core import Cal, DoseEngine, Dose


def _points(fn, grams):
    return [fn(g) for g in grams], list(grams)


def test_two_point_calibration_reproduces_the_old_formula_and_says_linearity_unchecked():
    counts, grams = _points(lambda g: 81234 + 1256.5 * g, (0, 200))
    r = calm.analyze(counts, grams)
    assert r['counts_per_g'] == pytest.approx(1256.5) and r['zero_counts'] == pytest.approx(81234)
    assert r['sensitivity_variation_pct'] is None and 'NOT checked' in calm.describe(r)


def test_linear_cell_keeps_a_straight_line():
    counts, grams = _points(lambda g: 81234 + 1256.5 * g, (0, 100, 200, 300, 450))
    r = calm.analyze(counts, grams)
    assert r['chosen_degree'] == 1 and r['sensitivity_variation_pct'] < 1e-6 and r['dose_error_mg_if_linear'] < 1e-6


def test_nonlinear_cell_is_measured_and_corrected():
    # sensitivity drifts 2 % from 0 to 500 g (counts = a g + b g^2)
    a = 1256.5; b = a * .02 / 1000
    counts, grams = _points(lambda g: 81234 + a * g + b * g * g, (0, 100, 200, 300, 500))
    r = calm.analyze(counts, grams)
    assert r['chosen_degree'] == 2
    assert r['sensitivity_variation_pct'] == pytest.approx(2, rel=.05)
    assert r['dose_error_mg_if_linear'] == pytest.approx(3, rel=.1)     # 0.3 g * 2 % / 2
    conv = calm.Conversion(r['quadratic'], 'x')
    # a 0.3 g dose at 480 g and at 20 g both come out right with the quadratic
    for load in (480, 20):
        c1 = 81234 + a * load + b * load ** 2; c0 = 81234 + a * (load - .3) + b * (load - .3) ** 2
        assert conv.grams(c1) - conv.grams(c0) == pytest.approx(.3, abs=.0003)


def test_conversion_never_uses_another_scales_calibration():
    cfg = {'device_id': 'scale-01', 'zero_counts': 100.0, 'counts_per_g': 1000.0}
    good = types.SimpleNamespace(scale_device_id='scale-01', calibration_name='c1', curve_data_=types.SimpleNamespace(coefficients=[1 / 1250, -0.08]))
    conv, warn = calm.choose_conversion(cfg, good)
    assert conv.source == 'pioreactor:c1' and warn is None and conv.grams(1250 * 10 + 100) == pytest.approx(10.0)
    other = types.SimpleNamespace(scale_device_id='scale-02', calibration_name='c2', curve_data_=types.SimpleNamespace(coefficients=[1.0, 0.0]))
    conv, warn = calm.choose_conversion(cfg, other)
    assert conv.source.startswith('config.json') and 'scale-02' in warn and conv.grams(1100) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        calm.choose_conversion({'device_id': 'scale-01', 'zero_counts': 0, 'counts_per_g': 0}, None)


def test_job_converts_with_the_matching_pioreactor_calibration():
    job = jc._load_job()
    cal = types.SimpleNamespace(scale_device_id='scale-01', calibration_name='media-scale-scale-01',
                                curve_data_=types.SimpleNamespace(coefficients=[1 / 2000, 0.0]))
    old = calm.load_active; calm.load_active = lambda *a: cal
    try:
        j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg(device_id='scale-01', counts_per_g=0)))   # file not calibrated
    finally:
        calm.load_active = old
    assert j._conv.source == 'pioreactor:media-scale-scale-01' and j._conv.grams(2000) == pytest.approx(1.0)


def test_calibration_file_update_only_touches_the_same_scale():
    from pioreactor_gravimetric.configuration import save
    d = Path(tempfile.mkdtemp())
    p = d / 'config.json'; save({'device_id': 'scale-01', 'zero_counts': 0, 'counts_per_g': 0, 'x': 1}, p)
    counts, grams = _points(lambda g: 500 + 1000 * g, (0, 100, 250, 400))
    r = calm.analyze(counts, grams)
    assert 'not updated' in calm.update_config_file(p, r, 'scale-02')
    msg = calm.update_config_file(p, r, 'scale-01'); n = json.loads(p.read_text())
    assert 'updated' in msg and n['counts_per_g'] == pytest.approx(1000) and n['x'] == 1 and 'curve' not in n
    assert (d / 'config.json.bak').exists()


def test_interactive_points_flow():
    class S:
        def __init__(self): self.v = 1000
        def read(self, t): return [types.SimpleNamespace(raw=self.v)] * 10
    s = S(); clock = [0.0]
    answers = iter(['0', 'abc', '100', 'done'])
    def ask(q):
        a = next(answers)
        if a == '100': s.v = 101000
        return a
    old = calm.capture
    calm.capture = lambda ser, seconds=15.: old(ser, seconds=1., clock=lambda: clock.__setitem__(0, clock[0] + .01) or clock[0])
    try:
        c, g, sds = calm.interactive_points(s, ask, lambda m: None)
    finally:
        calm.capture = old
    assert g == [0.0, 100.0] and c == [1000, 101000]


def _calibration_with_pioreactor_stubs(prompts, serial_factory, storage):
    import importlib
    names = ['pioreactor', 'pioreactor.structs', 'pioreactor.calibrations', 'pioreactor.whoami', 'pioreactor.utils', 'pioreactor.utils.timing', 'click']
    saved = {k: sys.modules.get(k) for k in names}
    for k in names: sys.modules[k] = types.ModuleType(k)
    class CalibrationBase:                      # msgspec Struct stand-in: kw-only fields, class kwargs
        def __init_subclass__(cls, **kw): cls._struct_kw = kw
        def __init__(self, **kw):
            ann = {}
            for c in reversed(type(self).__mro__): ann.update(getattr(c, '__annotations__', {}))
            missing = [k for k in ann if k not in kw and not hasattr(type(self), k)]
            assert not missing, missing
            for k, v in kw.items(): setattr(self, k, v)
    CalibrationBase.__annotations__ = {'calibration_name': str, 'calibrated_on_pioreactor_unit': str, 'created_at': object,
                                       'curve_data_': object, 'x': str, 'y': str, 'recorded_data': dict}
    class PolyFitCoefficients:
        def __init__(self, coefficients): self.coefficients = coefficients
    sys.modules['pioreactor.structs'].CalibrationBase = CalibrationBase
    sys.modules['pioreactor.structs'].PolyFitCoefficients = PolyFitCoefficients
    sys.modules['pioreactor'].structs = sys.modules['pioreactor.structs']
    class CalibrationProtocol: pass
    sys.modules['pioreactor.calibrations'].CalibrationProtocol = CalibrationProtocol
    sys.modules['pioreactor.whoami'].get_unit_name = lambda: 'pio-test'
    sys.modules['pioreactor.utils.timing'].current_utc_datetime = lambda: '2026-12-22T00:00:00Z'
    ck = sys.modules['click']; it = iter(prompts); ck.echoed = []
    ck.prompt = lambda q, default=None, show_default=True, type=None: (lambda a: type(a) if type else a)(next(it))
    ck.echo = lambda m: ck.echoed.append(m)
    try:
        import pioreactor_gravimetric.configuration as conf
        import pioreactor_gravimetric.serial_reader as sr
        sys.modules.pop('pioreactor_gravimetric.calibration', None)
        cal = importlib.import_module('pioreactor_gravimetric.calibration')
        old = (conf.DEFAULT, conf.LEGACY, sr.SerialJSON, sr.list_ports)
        conf.DEFAULT = storage / 'gravimetric_feed' / 'config.json'; conf.LEGACY = []
        sr.SerialJSON = serial_factory; sr.list_ports = lambda: ['/dev/ttyUSB0']
        cal.capture = lambda ser, seconds=15.: ser.capture()
        cal.detect_device = lambda s: 'scale-07'
        try:
            assert cal.REGISTERED, getattr(cal, 'REGISTRATION_ERROR', None)
            assert issubclass(cal.MediaScaleMultiPoint, CalibrationProtocol) and cal.MediaScaleMultiPoint.target_device == 'media_scale'
            assert cal.GravimetricScaleCalibration._struct_kw == {'kw_only': True, 'tag': 'gravimetric_scale'}
            result = cal.MediaScaleMultiPoint().run('media_scale')
        finally:
            conf.DEFAULT, conf.LEGACY, sr.SerialJSON, sr.list_ports = old
        return result, ck.echoed
    finally:
        for k, v in saved.items():
            if v is None: sys.modules.pop(k, None)
            else: sys.modules[k] = v
        sys.modules.pop('pioreactor_gravimetric.calibration', None)
        importlib.import_module('pioreactor_gravimetric.calibration')


def test_pio_calibrations_protocol_first_time_creates_config_and_returns_a_calibration():
    storage = Path(tempfile.mkdtemp())
    a = 1256.5
    pts = iter([81234 + a * g for g in (0, 150, 300, 450)])
    class Ser:
        def __init__(self, *x): pass
        def __enter__(self): return self
        def __exit__(self, *x): pass
        def capture(self): return next(pts), 40.0, 150
    prompts = ['/dev/ttyUSB0', '25', '0', '150', '300', '450', 'done']
    home_cfg = Path.home() / '.pioreactor' / 'storage' / 'gravimetric_feed' / 'config.json'
    before = home_cfg.read_bytes() if home_cfg.exists() else None
    c, echoed = _calibration_with_pioreactor_stubs(prompts, Ser, storage)
    assert (home_cfg.read_bytes() if home_cfg.exists() else None) == before   # nothing written outside the test dir
    assert c.scale_device_id == 'scale-07' and c.calibrated_on_pioreactor_unit == 'pio-test'
    assert c.recorded_data['y'] == [0.0, 150.0, 300.0, 450.0] and len(c.curve_data_.coefficients) == 2
    assert c.curve_data_.coefficients[0] == pytest.approx(1 / a)
    cfg = json.loads((storage / 'gravimetric_feed' / 'config.json').read_text())
    assert cfg['device_id'] == 'scale-07' and cfg['counts_per_g'] == pytest.approx(a) and cfg['culture_volume_ml'] == 25.0
    assert any('sensitivity changes' in str(m) for m in echoed)
    # the job accepts this calibration for scale-07 only
    conv, warn = calm.choose_conversion(cfg, c)
    assert warn is None and conv.grams(81234 + a * 10) == pytest.approx(10.0)


def test_matching_calibration_without_polynomial_falls_back_instead_of_crashing():
    cfg = {'device_id': 'scale-01', 'zero_counts': 0.0, 'counts_per_g': 1000.0}
    spline = types.SimpleNamespace(scale_device_id='scale-01', calibration_name='s', curve_data_=types.SimpleNamespace(coefficients=[]))
    conv, warn = calm.choose_conversion(cfg, spline)
    assert conv is not None and conv.source.startswith('config.json') and 'no polynomial' in warn
    job = jc._load_job()
    old = calm.load_active; calm.load_active = lambda *a: spline
    try: j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg(device_id='scale-01')))
    finally: calm.load_active = old
    assert j._conv.source.startswith('config.json')


def test_ui_edit_after_a_calibration_keeps_the_new_calibration():
    job, clock, p, j = _job()
    d = json.loads(p.read_text())
    d['counts_per_g'] = 4000.0; d['calibration'] = {'n_points': 5}               # calibrated while the job runs
    p.write_text(json.dumps(d))
    j.set_d_window_hours(4)
    n = json.loads(p.read_text())
    assert n['counts_per_g'] == 4000.0 and n['calibration'] == {'n_points': 5}
    assert n['window_hours'] == 4
    assert json.loads((p.parent / 'config.json.bak').read_text())['counts_per_g'] == 4000.0


def test_one_mistyped_reference_mass_does_not_select_a_quadratic():
    lin = lambda g: 81234 + 1256.5 * g
    for masses in ((0, 100, 250, 500), (0, 100, 250, 400, 500)):
        grams = list(masses); counts = [lin(g) for g in grams]
        grams[masses.index(250)] = 250.5                                         # typed 0.5 g off (0.2 %)
        r = calm.analyze(counts, grams, reading_noise_g=.01)
        assert r['chosen_degree'] == 1, (masses, r['quadratic_rejected_because'], r['sensitivity_variation_pct'])
        conv = calm.Conversion(r['linear'], 'x')
        for load in (100, 1500, 2500):                                           # dose error stays tiny
            dose = conv.grams(lin(load)) - conv.grams(lin(load - .3))
            assert dose == pytest.approx(.3, rel=.003)


def test_real_curvature_with_measurement_noise_still_selects_the_quadratic():
    a = 1256.5; b = a * .02 / 500
    import random; rnd = random.Random(1)
    grams = [0, 100, 200, 300, 400, 500]
    counts = [81234 + a * g + b * g * g + rnd.gauss(0, a * .005) for g in grams]   # 5 mg repeatability
    r = calm.analyze(counts, grams, reading_noise_g=.005)
    assert r['chosen_degree'] == 2 and r['sensitivity_variation_pct'] == pytest.approx(4, rel=.1)


def test_curve_is_not_extrapolated_outside_the_calibrated_range():
    a = 1256.5; b = a * .02 / 500
    f = lambda g: 81234 + a * g + b * g * g
    grams = [0, 100, 200, 300, 400, 500]
    r = calm.analyze([f(g) for g in grams], grams)
    assert r['chosen_degree'] == 2 and r['raw_range'] == [f(0), f(500)]
    conv = calm.Conversion(r['quadratic'], 'x', r['raw_range'])
    c1, c2, c3 = f(500) + 1e5, f(500) + 2e5, f(500) + 3e5
    g1, g2, g3 = conv.grams(c1), conv.grams(c2), conv.grams(c3)
    assert (g3 - g2) == pytest.approx(g2 - g1, rel=1e-9)                                          # straight beyond
    assert conv.out_of_range == 3
    assert conv.grams(f(250)) == pytest.approx(250, abs=1e-3) and conv.out_of_range == 3            # inside: the curve
    # the stored config keeps the range
    from pioreactor_gravimetric.configuration import save
    p = Path(tempfile.mkdtemp()) / 'config.json'; save({'device_id': 's', 'zero_counts': 0, 'counts_per_g': 0}, p)
    calm.update_config_file(p, r, 's')
    assert calm.conversion_from_config(json.loads(p.read_text())).range == tuple(r['raw_range'])


def test_failure_loading_the_pioreactor_calibration_is_logged():
    job = jc._load_job()
    def boom(device): raise RuntimeError('bad yaml')
    mod = types.ModuleType('pioreactor.calibrations'); mod.load_active_calibration = boom
    saved = sys.modules.get('pioreactor.calibrations'); sys.modules['pioreactor.calibrations'] = mod
    try: j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg()))
    finally:
        if saved is None: sys.modules.pop('pioreactor.calibrations', None)
        else: sys.modules['pioreactor.calibrations'] = saved
    assert any('bad yaml' in m for l, m in j.logger.msgs if l == 'W') and j._conv.source.startswith('config.json')
