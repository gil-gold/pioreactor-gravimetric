"""The optional second scale, under the waste bottle (job gravimetric_waste). SIMULATION ONLY: no waste
scale exists in the lab, so nothing here says how a real one behaves.

Checked: a waste run is a gain in weight; the bottle's own weight is shown as positive; emptying the
bottle is noticed and does not become a dose; media doses and D are not touched; both scales can never
share one USB port; the records reach their own tables and the in/out view."""
import importlib, json, random, sqlite3, sys, types
from pathlib import Path
import pytest
import test_job_contract as jc


def load_waste():
    job = jc._load_job(); saved = {k: sys.modules.get(k) for k in jc._STUBS}
    for k in jc._STUBS: sys.modules[k] = types.ModuleType(k)
    sys.modules['click'] = jc._Click()
    w = sys.modules['pioreactor.whoami']; w.get_unit_name = lambda: 'w1'; w.get_assigned_experiment_name = lambda u: 'exp1'
    sys.modules['pioreactor.cli.run'].run = jc._Run(); sys.modules.pop('pioreactor_gravimetric.waste', None)
    try: return job, importlib.import_module('pioreactor_gravimetric.waste')
    finally:
        for k, v in saved.items():
            if v is None: sys.modules.pop(k, None)
            else: sys.modules[k] = v


def make(cls, cfg):
    """The job with no other scale configured, whatever is in this computer's own ~/.pioreactor."""
    from pioreactor_gravimetric import configuration as c
    old = c.DEFAULT, c.LEGACY; c.DEFAULT, c.LEGACY = Path(cfg).with_name('none.json'), []
    try: return cls('w1', 'exp1', str(cfg))
    finally: c.DEFAULT, c.LEGACY = old


_RUNS = {}


def simulate(cls_name, **kw):
    """One run per set of conditions, shared by the tests that only read it."""
    k = (cls_name, *sorted(kw.items()))
    if k not in _RUNS: _RUNS[k] = _simulate(cls_name, **kw)
    return _RUNS[k]


def _simulate(cls_name, hours=9., sign=+1, empty_at=None, ml=.31):
    """Runs every 33 min on a noisy scale; the bottle gains (sign=+1) or loses `ml` grams each time."""
    job, waste = load_waste(); clock = [1000.]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0], time=lambda: 1.8e9 + clock[0])
    J = getattr(waste, cls_name, None) or getattr(job, cls_name)
    j = make(J, jc._cfg(media_channel='1' if sign > 0 else '3', density_g_ml=1.0))
    ser = types.SimpleNamespace(error_count=0, seq_gaps=0, bad_lines=0, last_error=None); rnd = random.Random(5)
    ch = '1' if sign > 0 else '3'; ev = 'remove_waste' if sign > 0 else 'add_media'; w = 200.; nxt = 1400.; stop = None; lift = None
    while clock[0] < 1000 + hours * 3600:
        clock[0] += 1.; t = clock[0]
        if t >= nxt:
            nxt += 1980; w += sign * ml; stop = t + 3
            j._on_pwm(jc._msg({'channels': {ch: 50}})); j._on_dose(jc._msg({'event': ev, 'volume_change': 2., 'source_of_event': 'dosing_automation:chemostat'}))
        if stop and t >= stop: stop = None; j._on_pwm(jc._msg({'channels': {}}))
        if empty_at and lift is None and t >= 1000 + empty_at * 3600: lift = t + 90; w -= 150
        on = 0. if lift and t < lift else w
        j._process(ser, [types.SimpleNamespace(t_monotonic=t, raw=1000 * (on + rnd.gauss(0, .006)))])
    return j


def doses(j): return [json.loads(p) for t, p, q in j.sent if t.endswith('/dose')]


def test_waste_run_is_a_gain_and_is_measured():
    j = simulate('GravimetricWaste'); d = [x for x in doses(j) if x['valid']]
    assert len(d) >= 14 and all(abs(x['measured_ml'] - .31) < .02 for x in d), d
    assert all('/gravimetric_waste/' in t for t, _, _ in j.sent)
    assert 200 < float(j.card_weight) < 206                                  # the weight itself is never shown negative
    w = [json.loads(p)['mass_g'] for t, p, _ in j.sent if t.endswith('/weight')]
    assert w and all(199 < x < 206 for x in w)
    lo, hi = [float(x) for x in j.card_rate.split(' \u00b1 ')]; assert abs(lo - .31 / .55) < .03 and 0 < hi < .05


def test_reported_waste_volume_is_not_a_weak_dose():
    """Pioreactor runs the waste pump longer than needed (reports 2 mL here, 0.31 arrives): never an alarm."""
    j = simulate('GravimetricWaste'); assert not [m for m in j.logger.msgs if m[0] in 'WE' and 'LOW FEED' in m[1]]
    assert {x['reason'] for x in doses(j)} <= {'ok'}, {x['reason'] for x in doses(j)}


def test_emptying_the_waste_bottle_is_noticed_and_is_no_dose():
    j = simulate('GravimetricWaste', empty_at=4.7); m = [x[1] for x in j.logger.msgs]
    assert any(x.startswith('Waste bottle') for x in m), m
    assert all(abs(x['measured_ml'] - .31) < .03 for x in doses(j) if x['valid']), doses(j)
    assert sum(x['valid'] for x in doses(j)) >= 12 and 50 < float(j.card_weight) < 60


def test_waste_job_says_nothing_about_d_or_colours():
    j = simulate('GravimetricWaste', hours=3)
    assert not [t for t, _, _ in j.sent if t.rsplit('/', 1)[1] in ('d_summary', 'dilution', 'chart_color', 'setpoint_event', 'reservoir_event')]
    assert not [k for k in type(j).published_settings if '_d' in k and k != 'card_dose'] and not any(v['settable'] for v in type(j).published_settings.values())


def test_media_job_ignores_waste_events_and_waste_channel():
    job, waste = load_waste(); j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg()))
    j._on_dose(jc._msg({'event': 'remove_waste', 'volume_change': 2.})); j._on_pwm(jc._msg({'channels': {'1': 50}}))
    assert j.engine.active is None and not j.engine.doses


def test_fault_clears_the_waste_card():
    j = _simulate('GravimetricWaste', hours=7.5); assert j.card_rate; j._fault('scale_disconnected')
    assert j.card_rate is None and j.card_weight is None and j.card_dose is None and j.card_status == 'Scale unplugged'


def test_two_scales_never_share_a_port(tmp_path, monkeypatch):
    from pioreactor_gravimetric import configuration as c
    media, wst = tmp_path / 'm.json', tmp_path / 'w.json'
    media.write_text(json.dumps({'serial_port': '/dev/a'})); wst.write_text(json.dumps({'serial_port': '/dev/b'}))
    monkeypatch.setattr(c, 'DEFAULT', media); monkeypatch.setattr(c, 'WASTE', wst); monkeypatch.setattr(c, 'LEGACY', [])
    assert c.other_scale_port('waste') == '/dev/a' and c.other_scale_port('media') == '/dev/b'
    assert c.same_port('/dev/a', '/dev/a') and not c.same_port('/dev/a', '/dev/b') and not c.same_port(None, None)
    job, waste = load_waste()
    for cls, p in ((job.GravimetricFeed, '/dev/b'), (waste.GravimetricWaste, '/dev/a')):
        with pytest.raises(ValueError, match='both set to'): cls('w1', 'exp1', str(jc._cfg(serial_port=p, media_channel='3')))


def test_find_scale_leaves_the_other_scale_alone():
    from pioreactor_gravimetric import calibration as cal
    opened = []
    class Ser:
        def __init__(s, p, b, d): opened.append(p)
        def __enter__(s): return s
        def __exit__(s, *a): pass
    old = cal.detect_device; cal.detect_device = lambda s: 'scale-02'
    try: r = cal.find_scale(lambda: ['/dev/x1', '/dev/x2'], Ser, other='/dev/x1', by_path=lambda: [])
    finally: cal.detect_device = old
    assert opened == ['/dev/x2'] and r == ('/dev/x2', 'scale-02')
    with pytest.raises(ValueError): cal.find_scale(lambda: ['/dev/x1'], Ser, other='/dev/x1', by_path=lambda: [])
    assert opened == ['/dev/x2']


def test_records_reach_their_own_tables_and_the_in_out_view():
    from pioreactor_gravimetric import leader
    db = jc.leader_db(); j = simulate('GravimetricWaste', hours=3); k = 1
    for t, p, _ in j.sent:
        for s, f, table in leader.WASTE_SINKS:
            if not t.endswith('/' + s): continue
            row = f(t, p.encode())
            if s == 'dose': row['timestamp'] = f'2026-12-29T{k:02d}:33:00.000Z'; k += 1        # the simulation's clock is not the wall clock
            jc.insert(db, table, **row)
    n = db.execute('select count(*) from gravimetric_waste_doses').fetchone()[0]; assert n >= 4
    assert db.execute('select count(*) from gravimetric_doses').fetchone()[0] == 0 and db.execute('select count(*) from gravimetric_d_line_v2').fetchone()[0] == 0
    ts, out = db.execute('select timestamp,measured_ml from gravimetric_waste_doses where valid=1 limit 1').fetchone()
    from datetime import datetime, timedelta
    m = (datetime.fromisoformat(ts.replace('Z', '+00:00')) - timedelta(minutes=1)).isoformat().replace('+00:00', 'Z')
    jc.insert(db, 'gravimetric_doses', experiment='exp1', pioreactor_unit='w1', timestamp=m, valid=1, reason='ok', measured_ml=.33)
    r = db.execute('select media_in_ml,waste_out_ml,in_minus_out_ml from gravimetric_in_out where media_in_ml is not null').fetchall()
    assert len(r) == 1 and r[0][0] == .33 and abs(r[0][2] - (.33 - out)) < 1e-9
