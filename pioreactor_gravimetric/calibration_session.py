"""Scale calibration from the UI, exactly like Pioreactor's
own pump / stirring calibrations (pioreactor/calibrations/protocols/*.py in 26.13): a
structured session (SessionStep classes in a StepRegistry), run from Calibrations -> device ->
Run calibration, and the same steps in the CLI through run_session_in_cli.

Flow (like Pioreactor's OD standards): intro -> how many masses -> zero (empty scale) ->
for each mass: type its grams, place it, measure -> review table with the fit and R^2 -> Save (Pioreactor's save also sets it Active). The plugin adds no UI of its own.

Hardware: the session's steps run on the unit itself (the unit API's Huey consumer, which loads
plugins at start-up), so the scale is read directly, as the pump protocol does in the CLI. The
gravimetric_feed job must be off (it holds the serial port): checked when the session starts.
A Pioreactor without config.json is fine: the connected scale is found, and config.json is written
together with the first calibration, on Save.
Only imported on a Pioreactor (calibration.py)."""
from __future__ import annotations
import time, uuid
from typing import Any, ClassVar

from pioreactor.calibrations.review import ReviewDataStep, column, select_rows
from pioreactor.calibrations.session_flow import SessionContext, SessionStep, StepRegistry, fields, run_session_in_cli, steps
from pioreactor.calibrations.structured_session import CalibrationSession, CalibrationStep, utc_iso_timestamp

from . import calibration as C

CAPTURE_S = 15.0


def _job(device: str) -> str:
    from .configuration import role_of
    return 'gravimetric_waste' if role_of(device) == 'waste' else 'gravimetric_feed'


def _job_running(job: str = 'gravimetric_feed') -> bool:
    from pioreactor.utils import is_pio_job_running
    r = is_pio_job_running([job])
    return bool(any(r) if isinstance(r, (list, tuple)) else r)


def _path(device: str):
    from .configuration import resolve, role_of
    return resolve(None, role=role_of(device))[0]


def _scale_config(device: str = C.DEVICE) -> tuple[str, dict]:
    from .configuration import load
    path = _path(device)
    try:
        return path, load(path)
    except Exception as e:
        raise ValueError(f'The scale settings cannot be read ({path}): {e}') from e


def _is_new(path) -> bool:
    """No config.json yet, or still the untouched template."""
    return not path.exists() or 'REPLACE_ME' in path.read_text(encoding='utf-8')


def _capture(ctx: SessionContext) -> tuple[float, float, int]:
    from .serial_reader import SerialJSON
    with SerialJSON(ctx.data['serial_port'], 115200, ctx.data['device_id']) as ser:
        return C.capture(ser, CAPTURE_S)


def start_scale_session(target_device: str) -> CalibrationSession:
    job = _job(target_device)
    if _job_running(job):
        raise ValueError(f'Stop the {job} job before calibrating the scale (it holds the serial port).')
    from .configuration import other_scale_port, role_of, same_port
    path = _path(target_device); other = other_scale_port(role_of(target_device))
    if _is_new(path):
        port, device = C.find_scale(other=other)
    else:
        cfg = _scale_config(target_device)[1]
        port, device = cfg['serial_port'], cfg['device_id']
        if same_port(port, other):
            raise ValueError(f'config.json of this scale and of the other scale have the same serial_port ({port}): correct serial_port in {path} (OPERATIONS, section 5).')
    now = utc_iso_timestamp()
    return CalibrationSession(session_id=str(uuid.uuid4()), protocol_name=C.PROTOCOL_NAME, target_device=target_device,
                              status='in_progress', step_id='intro',
                              data={'serial_port': port, 'device_id': device, 'counts': [], 'grams': [], 'sds': []},
                              created_at=now, updated_at=now)


def _record(ctx: SessionContext, grams: float) -> None:
    med, sd, _n = _capture(ctx)
    for k, v in (('counts', med), ('grams', grams), ('sds', sd)):
        ctx.data[k] = list(ctx.data[k]) + [float(v)]


MIN_MASSES = 2   # at least 2 different known masses besides the zero


def _distinct_masses(grams) -> int:
    return len({round(float(g), 6) for g in grams if float(g) > 0})


class Intro(SessionStep):
    step_id = 'intro'

    def render(self, ctx: SessionContext) -> CalibrationStep:
        return steps.info('Waste scale calibration' if _job(ctx.session.target_device) == 'gravimetric_waste' else 'Media scale calibration',
                          'Calibrate in the same setup used for the experiment (pan, guide, bottle holder). '
                          'You need solid reference masses, not water. Use at least 3 that span the reservoir '
                          'range (empty bottle to full bottle). 4-5 let the curve be checked for non-linearity. '
                          f'The {_job(ctx.session.target_device)} job must be off.')

    def advance(self, ctx: SessionContext) -> SessionStep | None:
        return Setup() if ctx.inputs.has_inputs else None


class Setup(SessionStep):
    step_id = 'setup'

    def render(self, ctx: SessionContext) -> CalibrationStep:
        return steps.form('Calibration setup',
                          'How many reference masses will you measure (not counting the empty scale)?',
                          [fields.int('mass_count', label='Number of reference masses', minimum=MIN_MASSES, default=3,
                                      min_error_msg=f'At least {MIN_MASSES} different masses are needed.')])

    def advance(self, ctx: SessionContext) -> SessionStep | None:
        ctx.data['mass_count'] = max(MIN_MASSES, ctx.inputs.int('mass_count'))
        return RecordZero()


class RecordZero(SessionStep):
    step_id = 'record_zero'

    def render(self, ctx: SessionContext) -> CalibrationStep:
        step = steps.action('Record zero',
                            f'Remove everything from the scale and take your hands away. Press Record zero: '
                            f'the scale is read for {CAPTURE_S:g} seconds.')
        step.metadata = {'primary_action_label': 'Record zero'}
        return step

    def advance(self, ctx: SessionContext) -> SessionStep | None:
        _record(ctx, 0.0)
        return ReferenceMass()


def _mass_title(ctx: SessionContext) -> str:
    n, total = len(ctx.data['grams']), int(ctx.data['mass_count'])      # the zero is grams[0]
    return f'Reference mass {n} of {total}' if n <= total else f'Reference mass {n}'


def _recorded_table(ctx: SessionContext) -> dict[str, Any]:
    return {'title': 'Recorded so far', 'columns': ['#', 'Mass (g)', 'Raw counts'],
            'rows': [['Empty' if i == 0 else str(i), g, round(c)]
                     for i, (g, c) in enumerate(zip(ctx.data['grams'], ctx.data['counts']))]}


class ReferenceMass(SessionStep):
    """The mass is typed BEFORE it is placed."""
    step_id = 'reference_mass'

    def render(self, ctx: SessionContext) -> CalibrationStep:
        step = steps.form(_mass_title(ctx), 'Enter the mass you are about to place. Do not place it yet.',
                          [fields.float('mass_g', label='Reference mass (g)', minimum=0.0001)])
        step.metadata = {'table': _recorded_table(ctx)}
        return step

    def advance(self, ctx: SessionContext) -> SessionStep | None:
        ctx.data['pending_mass_g'] = ctx.inputs.float('mass_g')
        return MeasureMass()


class MeasureMass(SessionStep):
    step_id = 'measure_mass'

    def render(self, ctx: SessionContext) -> CalibrationStep:
        g = float(ctx.data['pending_mass_g'])
        step = steps.action(f'{_mass_title(ctx)}: place {g:g} g',
                            f'Place only the {g:g} g mass on the scale, take your hands away and wait about 30 seconds. '
                            f'Then press Measure mass: the scale is read for {CAPTURE_S:g} seconds.')
        step.metadata = {'primary_action_label': 'Measure mass', 'table': _recorded_table(ctx)}
        return step

    def advance(self, ctx: SessionContext) -> SessionStep | None:
        _record(ctx, float(ctx.data['pending_mass_g']))
        ctx.data.pop('pending_mass_g', None)
        done = len(ctx.data['grams']) - 1 >= int(ctx.data['mass_count'])
        return ReviewPoints() if done and _distinct_masses(ctx.data['grams']) >= MIN_MASSES else ReferenceMass()


class ReviewPoints(ReviewDataStep):
    body = ('Check the points before saving. Uncheck a point that looks wrong (a hand on the scale, a '
            'mistyped mass) to leave it out of the curve.')
    preview_label = 'Recalculate curve'
    minimum_included_rows = 3      # zero + 2 masses

    def columns(self, ctx: SessionContext) -> list[dict[str, Any]]:
        return [column('mass', 'Reference mass (g)', editable=True, minimum=0),
                column('counts', 'Raw counts', precision=0)]

    def rows(self, ctx: SessionContext) -> list[dict[str, Any]]:
        return [{'mass': g, 'counts': c} for g, c in zip(ctx.data['grams'], ctx.data['counts'])]

    def apply_edits(self, ctx: SessionContext, index: int, row: dict[str, Any]) -> None:
        ctx.data['grams'][index] = float(row['mass'])

    def _report(self, ctx: SessionContext, included: list[int]) -> dict | None:
        try:
            return C.build_report(select_rows(ctx.data['counts'], included), select_rows(ctx.data['grams'], included),
                                  select_rows(ctx.data['sds'], included))
        except ValueError:
            return None

    def summary(self, ctx: SessionContext, included: list[int]) -> str | None:
        r = self._report(ctx, included)
        if r is None:
            return None
        xs = select_rows(ctx.data['counts'], included); ys = select_rows(ctx.data['grams'], included)
        cf = C.chosen_coefficients(r)
        res = '; '.join(f'{g:g} g: {1000 * (g - C.polyval(cf, c)):+.1f} mg' for c, g in zip(xs, ys))
        return C.describe(r) + f"\nR\u00b2 = {r['r_squared']:.6f}\nResiduals: {res}"

    def chart(self, ctx: SessionContext, included: list[int]) -> dict[str, Any] | None:
        xs = select_rows(ctx.data['counts'], included); ys = select_rows(ctx.data['grams'], included)
        series: dict[str, Any] = {'id': 'measured', 'label': 'Measured',
                                  'points': [{'x': float(x), 'y': float(y)} for x, y in zip(xs, ys)]}
        r = self._report(ctx, included)
        if r is not None:
            series['curve'] = {'type': 'poly', 'coefficients': C.chosen_coefficients(r)}
        return {'title': 'Calibration curve', 'x_label': 'Raw counts', 'y_label': 'Mass (g)', 'series': [series]}

    def save(self, ctx: SessionContext, included: list[int]) -> None:
        ys = select_rows(ctx.data['grams'], included)
        if not any(float(g) == 0 for g in ys) or _distinct_masses(ys) < MIN_MASSES:
            raise ValueError(f'Keep the zero and at least {MIN_MASSES} different reference masses to save.')
        r = self._report(ctx, included)
        if r is None:
            raise ValueError('Could not calculate the curve from these points.')
        from pioreactor.whoami import get_unit_name
        from .configuration import role_of, save
        cal = C.make_calibration(r, select_rows(ctx.data['counts'], included), select_rows(ctx.data['grams'], included),
                                 ctx.data['device_id'], get_unit_name(), role_of(ctx.session.target_device))
        path = _path(ctx.session.target_device)
        if _is_new(path):
            save(C.new_config(ctx.data['serial_port'], ctx.data['device_id']), path)
        C.update_config_file(path, r, ctx.data['device_id'])     # the linear fallback stays consistent
        link = ctx.store_calibration(cal, ctx.session.target_device)
        ctx.complete({'calibrations': [link]})


SCALE_STEPS: StepRegistry = {s.step_id: s for s in (Intro, Setup, RecordZero, ReferenceMass, MeasureMass, ReviewPoints)}


def run_in_cli(target_device: str):
    return run_session_in_cli(SCALE_STEPS, start_scale_session(target_device))[0]
