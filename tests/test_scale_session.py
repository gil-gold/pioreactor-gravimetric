"""The scale calibration session, walked step by step against a minimal stand-in
for Pioreactor 26.13's session API (the real classes: calibrations/session_flow.py,
review.py, structured_session.py). Checks the flow, the guards, the fit/R^2 and what is saved."""
import importlib, sys, types
from pathlib import Path
import pytest

PLUGIN = Path(__file__).resolve().parents[1]
K = 1264.759


def _stub_pioreactor(monkeypatch, running=False):
    mods = {}
    def mod(name, **attrs):
        m = types.ModuleType(name); m.__dict__.update(attrs); mods[name] = m; return m

    class Struct:
        def __init__(self, **kw): self.__dict__.update(kw)
    class CalibrationBase(Struct):
        def __init_subclass__(cls, **kw): pass
    class PolyFitCoefficients(Struct): pass
    class CalibrationProtocol:
        def __init_subclass__(cls, **kw): pass
    class Step(Struct): pass
    class SessionStep: pass
    class ReviewDataStep(SessionStep):
        step_id = 'review_data'
    class Fields:
        @staticmethod
        def float(name, label, **kw): return {'name': name, 'label': label, **kw}
        @staticmethod
        def int(name, label, **kw): return {'name': name, 'label': label, **kw}
    class Steps:
        @staticmethod
        def info(t, b): return Step(kind='info', title=t, body=b, metadata={})
        @staticmethod
        def action(t, b): return Step(kind='action', title=t, body=b, metadata={})
        @staticmethod
        def form(t, b, f): return Step(kind='form', title=t, body=b, fields=f, metadata={})

    mod('pioreactor'); mod('pioreactor.calibrations', CalibrationProtocol=CalibrationProtocol,
                           list_of_calibrations_by_device=lambda d: [])
    mod('pioreactor.calibrations.registry', CalibrationProtocol=CalibrationProtocol)
    mod('pioreactor.structs', CalibrationBase=CalibrationBase, PolyFitCoefficients=PolyFitCoefficients)
    mod('pioreactor.calibrations.review', ReviewDataStep=ReviewDataStep,
        column=lambda key, label, **kw: {'key': key, 'label': label, **kw},
        select_rows=lambda v, inc: [v[i] for i in inc])
    mod('pioreactor.calibrations.session_flow', SessionContext=object, SessionStep=SessionStep, StepRegistry=dict,
        fields=Fields, steps=Steps, run_session_in_cli=lambda reg, s: ['cli'])
    mod('pioreactor.calibrations.structured_session', CalibrationSession=Struct, CalibrationStep=Step,
        utc_iso_timestamp=lambda: 't')
    mod('pioreactor.utils', is_pio_job_running=lambda names: [running])
    mod('pioreactor.utils.timing', current_utc_datetime=lambda: 'now')
    mod('pioreactor.whoami', get_unit_name=lambda: 'worker5')
    pioreactor = mods['pioreactor']; pioreactor.structs = mods['pioreactor.structs']
    for n, m in mods.items(): monkeypatch.setitem(sys.modules, n, m)
    monkeypatch.syspath_prepend(str(PLUGIN))
    for n in [n for n in sys.modules if n.startswith('pioreactor_gravimetric')]: monkeypatch.delitem(sys.modules, n)
    C = importlib.import_module('pioreactor_gravimetric.calibration')
    S = importlib.import_module('pioreactor_gravimetric.calibration_session')
    cfg = {'serial_port': '/dev/x', 'device_id': 'scale-01', 'counts_per_g': K, 'zero_counts': 0}
    monkeypatch.setattr(S, '_is_new', lambda path: False)            # a set-up scale, whatever this computer has in its home
    monkeypatch.setattr(S, '_scale_config', lambda *a: ('/tmp/config.json', dict(cfg)))
    monkeypatch.setattr(C, 'update_config_file', lambda *a: 'updated')
    return C, S


class Inputs:
    def __init__(self, raw=None): self.raw = raw or {}; self.has_inputs = raw is not None
    def float(self, name): return float(self.raw[name])
    def int(self, name): return int(self.raw[name])


class Ctx:
    def __init__(self, session): self.session = session; self.data = session.data; self.stored = []; self.done = None
    def store_calibration(self, cal, device): self.stored.append((cal, device)); return {'device': device, 'calibration_name': cal.calibration_name}
    def complete(self, result): self.done = result


def test_protocol_is_registered_with_the_session_steps(monkeypatch):
    C, S = _stub_pioreactor(monkeypatch)
    P = C.MediaScaleMultiPoint
    assert C.REGISTERED and P.target_device == C.DEVICE and P.protocol_name == 'multi_point'
    assert list(P.step_registry) == ['intro', 'setup', 'record_zero', 'reference_mass', 'measure_mass', 'review_data']
    assert P().run(C.DEVICE) == 'cli'                               # CLI runs the same steps


def test_both_scales_are_direct_subclasses_of_pioreactors_protocol(monkeypatch):
    """Pioreactor lists CalibrationProtocol.__subclasses__(): a subclass of a subclass is not offered in the
    UI (or the waste scale is missing from Calibrations)."""
    C, S = _stub_pioreactor(monkeypatch)
    found = {p.target_device: p for p in sys.modules['pioreactor.calibrations'].CalibrationProtocol.__subclasses__()}
    assert set(found) == {'media_scale', 'waste_scale'} and all(p.protocol_name == 'multi_point' and p.title and p.requirements and p.step_registry for p in found.values())


def test_session_refuses_to_start_while_the_job_holds_the_port(monkeypatch):
    C, S = _stub_pioreactor(monkeypatch, running=True)
    with pytest.raises(ValueError, match='gravimetric_feed'):
        C.MediaScaleMultiPoint.start_session(C.DEVICE)


def test_full_flow_zero_masses_review_save(monkeypatch):
    C, S = _stub_pioreactor(monkeypatch)
    reads = iter([(0., 2., 75), (K * 100, 3., 75), (K * 250.0002, 3., 75), (K * 500, 3., 75)])
    monkeypatch.setattr(S, '_capture', lambda ctx: next(reads))
    s = C.MediaScaleMultiPoint.start_session(C.DEVICE)
    assert s.step_id == 'intro' and s.data['device_id'] == 'scale-01'
    ctx = Ctx(s); R = S.SCALE_STEPS
    ctx.inputs = Inputs(None); assert R['intro']().advance(ctx) is None      # waits for the user
    ctx.inputs = Inputs({}); step = R['intro']().advance(ctx); assert step.step_id == 'setup'
    f = step.render(ctx).fields[0]; assert f['minimum'] == 2 and f['default'] == 3
    ctx.inputs = Inputs({'mass_count': 3}); step = step.advance(ctx); assert step.step_id == 'record_zero'
    assert step.render(ctx).metadata['primary_action_label'] == 'Record zero'
    step = step.advance(ctx); assert step.step_id == 'reference_mass'
    for i, g in enumerate((100, 250, 500), 1):
        view = step.render(ctx); assert view.title == f'Reference mass {i} of 3' and 'Do not place it yet' in view.body
        assert len(view.metadata['table']['rows']) == i
        ctx.inputs = Inputs({'mass_g': g}); step = step.advance(ctx); assert step.step_id == 'measure_mass'
        assert len(ctx.data['grams']) == i                          # typing the mass reads nothing
        view = step.render(ctx); assert f'place {g} g' in view.title and view.metadata['primary_action_label'] == 'Measure mass'
        ctx.inputs = Inputs({}); step = step.advance(ctx)
    assert isinstance(step, S.ReviewPoints) and ctx.data['grams'] == [0., 100., 250., 500.]
    inc = [0, 1, 2, 3]
    assert len(step.rows(ctx)) == 4 and step.columns(ctx)[0]['editable']
    summary = step.summary(ctx, inc); assert 'R\u00b2 = 1.0000' in summary and 'counts/g' in summary
    ch = step.chart(ctx, inc); assert ch['series'][0]['curve']['coefficients'][0] == pytest.approx(1 / K, rel=1e-6)
    step.save(ctx, inc)
    (cal, dev), = ctx.stored
    assert dev == C.DEVICE and cal.scale_device_id == 'scale-01' and cal.recorded_data['y'] == [0., 100., 250., 500.]
    assert ctx.done == {'calibrations': [{'device': C.DEVICE, 'calibration_name': cal.calibration_name}]}


def _mass(ctx, step, g):
    ctx.inputs = Inputs({'mass_g': g}); step = step.advance(ctx)
    ctx.inputs = Inputs({}); return step.advance(ctx)


def test_the_chosen_number_of_masses_is_measured_and_never_fewer_than_two(monkeypatch):
    C, S = _stub_pioreactor(monkeypatch)
    monkeypatch.setattr(S, '_capture', lambda ctx: (0., 2., 75))
    s = C.MediaScaleMultiPoint.start_session(C.DEVICE); ctx = Ctx(s)
    ctx.inputs = Inputs({'mass_count': 1}); step = S.Setup().advance(ctx); assert ctx.data['mass_count'] == 2
    step = step.advance(ctx)
    step = _mass(ctx, step, 100); assert step.step_id == 'reference_mass'            # only 2 points: ask for more
    step = _mass(ctx, step, 200); assert step.step_id == 'review_data'


def test_migration_gives_the_same_grams_as_config(monkeypatch):
    C, S = _stub_pioreactor(monkeypatch)
    cfg = {'device_id': 'scale-01', 'counts_per_g': K, 'zero_counts': 1234.5}
    m = C.migration_record(cfg)
    a = C.conversion_from_config(cfg); b = C.Conversion(m['coefficients'], 'pioreactor:x')
    assert all(abs(a.grams(x) - b.grams(x)) < 1e-12 for x in (0, 1234.5, 4e5, 9e5))
    assert C.migration_record({'device_id': 'scale-01', 'counts_per_g': 0, 'zero_counts': 0}) is None   # not calibrated: nothing
    assert C.migration_record({'counts_per_g': K, 'zero_counts': 0}) is None                             # no device id: nothing


def test_save_needs_the_zero_and_two_different_masses(monkeypatch):
    """Tare + at least 2 DIFFERENT known masses before Save; residuals shown."""
    C, S = _stub_pioreactor(monkeypatch)
    reads = iter([(0., 2., 75), (K * 100, 3., 75), (K * 100, 3., 75), (K * 300, 3., 75)])
    monkeypatch.setattr(S, '_capture', lambda ctx: next(reads))
    s = C.MediaScaleMultiPoint.start_session(C.DEVICE); ctx = Ctx(s)
    ctx.inputs = Inputs({'mass_count': 2}); step = S.Setup().advance(ctx).advance(ctx)
    for g in (100, 100):                                       # the same mass twice is ONE mass
        step = _mass(ctx, step, g); assert step.step_id == 'reference_mass'
    assert step.render(ctx).title == 'Reference mass 3'
    step = _mass(ctx, step, 300); assert isinstance(step, S.ReviewPoints)
    assert S.ReviewPoints.minimum_included_rows == 3
    assert 'Residuals: 0 g: ' in step.summary(ctx, [0, 1, 2, 3]) and ' mg' in step.summary(ctx, [0, 1, 2, 3])
    for bad in ([1, 2, 3], [0, 1, 2]):                         # no zero / only one distinct mass
        with pytest.raises(ValueError, match='zero and at least 2'):
            step.save(ctx, bad)
    assert not ctx.stored
    step.save(ctx, [0, 1, 3]); assert len(ctx.stored) == 1
