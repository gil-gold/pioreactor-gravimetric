"""Contract tests for the plugin's static assets and leader parsers . Off-target: sqlite in memory, YAML files, AST scan.
They do NOT prove that the installed Pioreactor UI/export actually reads these files."""
from pathlib import Path
import ast, json, os, sqlite3
import pytest

PLUGIN = Path(os.environ.get('GRAV_PLUGIN_DIR') or Path(__file__).resolve().parents[1])
PKG = PLUGIN / 'pioreactor_gravimetric'

from pioreactor_gravimetric.leader import dose_parser, d_summary_parser, SINKS
from pioreactor_gravimetric.core import Cal, DoseEngine
from pioreactor_gravimetric import configuration
from test_job_contract import leader_db, _job, _FakeSerial, _chemostat, _sched

try:
    import yaml
except ImportError:  # PyYAML is not needed on the Pi, only for these checks
    yaml = None

PARSERS = SINKS


def _db():
    return leader_db()               # runs the SQL twice: a re-install changes nothing


def _cols(db, table):
    return {r[1] for r in db.execute(f'PRAGMA table_info({table})')}


def _yaml(p):
    if yaml is None: pytest.skip('PyYAML not installed')
    return yaml.safe_load(p.read_text())


def _insert(db, table, row):
    db.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", list(row.values()))


def test_every_message_of_a_real_run_fits_its_table():
    """Not hand-made samples: the messages a job run publishes, through the parsers into the tables."""
    starts = [600 + 600 * k for k in range(8)]; job, clock, p, j = _job(publish_interval_s=300, window_hours=.5, min_events=2, weight_interval_s=300)
    sched = _sched(starts) + [(3050., lambda j: j.set_reservoir_reset(True))]
    for t0, dur in ((2., 10.), (4000., 8.)):
        for k, v in (('exchange_volume_ml', .3), ('duration', dur), ('automation_name', 'chemostat')):
            t0 += .01; sched.append((t0, lambda j, k=k, v=v: j._on_automation(_msg(k, v))))
    fake = _FakeSerial(job, clock, _chemostat(starts), 5400, sched); job.SerialJSON = fake; fake.j = j; j._reader(); db = _db(); seen = set()
    for topic, payload, _ in j.sent:
        kind = topic.rsplit('/', 1)[1]
        if kind == 'dilution': continue
        parser, table = {s: (p, t) for s, p, t in PARSERS}[kind]; row = parser(topic, payload); seen.add(kind)
        assert set(row) <= _cols(db, table), (table, set(row) - _cols(db, table))
        assert row['pioreactor_unit'] == 'w1' and row['experiment'] == 'exp1' and row['timestamp'].endswith('Z')
        _insert(db, table, row)
    assert seen == {s for s, _, _ in PARSERS}


def _msg(k, v):
    import types
    return types.SimpleNamespace(topic=f'pioreactor/w1/exp1/dosing_automation/{k}', payload=json.dumps({'value': v}).encode())


def test_invalid_records_store_null_never_zero():
    db = _db()
    dose = dose_parser('pioreactor/w1/e/gravimetric_feed/dose', json.dumps(
        {'timestamp': 't', 'valid': False, 'reason': 'mechanical_disturbance', 'measured_ml': 0.0, 'reported_ml': .3}))
    assert dose['valid'] == 0 and dose['measured_ml'] is None
    _insert(db, 'gravimetric_doses', dose)
    for status in ('collecting', 'uncertain', 'no_culture_volume', None):
        s = d_summary_parser('pioreactor/w1/e/gravimetric_feed/d_summary', json.dumps({'timestamp': 't', 'status': status, 'effective_d_h': 0.0}))
        assert s['effective_d_h'] is None and s['mean_dose_ml'] is None and s['set_d_h'] is None and s['doses_used'] is None
        _insert(db, 'gravimetric_d_summary', s)
    assert db.execute('SELECT COUNT(*) FROM gravimetric_d_summary WHERE effective_d_h IS NOT NULL').fetchone()[0] == 0
    assert db.execute('SELECT measured_ml FROM gravimetric_doses').fetchone()[0] is None
    # a non-finite or non-numeric value is NULL too
    s = d_summary_parser('pioreactor/w1/e/gravimetric_feed/d_summary', json.dumps({'timestamp': 't', 'status': 'ok', 'effective_d_h': 'nan', 'set_d_h': True, 'mean_dose_ml': 'x'}))
    assert s['effective_d_h'] is None and s['set_d_h'] is None and s['mean_dose_ml'] is None


@pytest.mark.parametrize('key,want', [('gravimetric_d', ('gravimetric_d_line_v2', 'gravimetric_feed/dilution', 'd_h')),
                                      ('gravimetric_pump_delivery', ('gravimetric_pump_delivery_line', 'gravimetric_feed/delivery', 'pct'))])
def test_a_chart_reads_an_existing_view_and_the_topic_the_job_publishes(key, want):
    db = _db(); c = _yaml(PKG / 'ui' / 'charts' / f'{key}.yaml')
    assert c['chart_key'] == key and c['source'] == 'pioreactor_gravimetric' and {'timestamp', 'experiment', 'pioreactor_unit', c['data_source_column']} <= _cols(db, c['data_source'])
    assert (c['data_source'], c['mqtt_topic'], c['payload_key']) == want
    assert c['mqtt_topic'].split('/')[1] not in {s for s, _, _ in SINKS}                                     # live points are not stored


def test_every_enabled_chart_has_a_yaml_and_vice_versa():
    ini = (PKG / 'additional_config.ini').read_text().splitlines()
    enabled = {l.split('=')[0].strip() for l in ini if '=' in l}
    keys = {_yaml(f)['chart_key'] for f in (PKG / 'ui' / 'charts').glob('*.yaml')}
    assert enabled == keys


def test_exportable_datasets_point_to_existing_tables_and_columns():
    db = _db()
    files = sorted((PKG / 'exportable_datasets').glob('*.yaml'))
    assert len(files) == 6
    tables = set()
    for f in files:
        d = _yaml(f)
        cols = _cols(db, d['table'])
        assert cols, (f.name, d['table'])
        assert d['default_order_by'] in cols
        assert set(d.get('timestamp_columns', [])) <= cols
        assert d['has_experiment'] and d['has_unit'] and {'experiment', 'pioreactor_unit'} <= cols
        tables.add(d['table'])
    # two datasets read a VIEW; every parser table still exists (no DROP) and the views
    # only read parser tables. Tables no longer in Export stay in the DB and in the views.
    assert tables == {'gravimetric_doses', 'gravimetric_d_points', 'gravimetric_d_log', 'gravimetric_reservoir_mass', 'gravimetric_events', 'gravimetric_in_out'}
    existing = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {t for _, _, t in PARSERS} <= existing


def test_additional_config_is_minimal_and_does_not_touch_pumps():
    txt = (PKG / 'additional_config.ini').read_text()
    sections = [l.strip() for l in txt.splitlines() if l.strip().startswith('[')]
    # 1.0: ONLY [ui.*]. Pioreactor 26.13 writes non-ui sections into every unit's unit_config.ini,
    # overwriting existing keys on each install; the job falls back to its default path instead.
    assert sections == ['[ui.overview.charts]']
    for forbidden in ('[PWM]', 'dosing', 'automation', 'stirring', 'od_reading'):
        assert forbidden not in txt


def test_no_actuator_imports_and_only_own_namespace_publishing():
    for f in PKG.glob('*.py'):
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ''
                if mod.startswith('pioreactor.calibrations'):
                    # 1.0: only calibration.py may touch the calibration framework, and only to
                    # READ the active calibration and REGISTER its own protocol
                    assert f.name in ('calibration.py', 'calibration_session.py'), (f.name, mod)   # v1.1: the UI session (Pioreactor's session API)
                    # v1.1: + list_of_calibrations_by_device (read-only, k migration) and the UI session API
                    allowed = {'load_active_calibration', 'CalibrationProtocol', 'list_of_calibrations_by_device',
                               'ReviewDataStep', 'column', 'select_rows', 'SessionContext', 'SessionStep', 'StepRegistry',
                               'fields', 'run_session_in_cli', 'steps', 'CalibrationSession', 'CalibrationStep', 'utc_iso_timestamp'}
                    assert {a.name for a in node.names} <= allowed, (f.name, [a.name for a in node.names])
                    continue
                assert not mod.startswith(('pioreactor.actions', 'pioreactor.automations', 'pioreactor.utils.pwm', 'pioreactor.hardware')), (f.name, mod)
            if isinstance(node, ast.Import):
                for a in node.names:
                    assert not a.name.startswith(('pioreactor.actions', 'pioreactor.automations', 'RPi', 'gpiozero', 'lgpio')), (f.name, a.name)
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                v = node.value
                # read-only subscriptions to three dosing_automation SETTINGS are allowed;
                # nothing may address a /set topic (that would command the automation)
                assert not v.endswith('/set') and '/set' not in v, (f.name, v)
                if '/dosing_automation/' in v:
                    assert v.rsplit('/', 1)[1] in ('exchange_volume_ml', 'duration', 'automation_name'), (f.name, v)
                    assert f.name == 'job.py'
    src = (PKG / 'job.py').read_text()
    # every publish goes through _publish_record -> own job namespace, plus (iteration 5)
    # the chart-layer points: own job namespace, unit level = '<unit> | <layer>'
    assert src.count('self.publish(') == 3   # records + the live points of the two charts
    for topic in ('dilution', 'delivery'): assert f"self.publish(f'pioreactor/{{name}}/{{self.experiment}}/{{self.job_name}}/{topic}'" in src
    # the dosing_automation and bioreactor topics are only ever subscribed to, never published
    for line in src.splitlines():
        if '/dosing_automation/' in line or '/bioreactor/' in line:
            assert 'subscribe_and_callback' in line and 'publish' not in line.replace('subscribe_and_callback', ''), line
    assert "self.publish(f'pioreactor/{self.unit}/{self.experiment}/{self.job_name}/{suffix}'" in src


def test_configuration_rejects_template_and_unsafe_values():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    tmpl = json.loads((PLUGIN / 'example_config.json').read_text())
    p = tmp / 'c.json'; p.write_text(json.dumps(tmpl))
    with pytest.raises(ValueError, match='REPLACE_ME'): configuration.load(p)   # the placeholder port (culture 0 is allowed with the bioreactor source)
    good = dict(tmpl, counts_per_g=1265.0, culture_volume_ml=15.0, zero_counts=31000, serial_port='/dev/serial/by-id/usb-scale')
    p.write_text(json.dumps(good)); assert configuration.load(p)['counts_per_g'] == 1265.0
    for bad in ({'counts_per_g': float('nan')}, {'culture_volume_ml': -1}, {'density_g_ml': 0}, {'counts_per_g': .5}):
        p.write_text(json.dumps(dict(good, **bad)).replace('NaN', '"nan"'))
        with pytest.raises(ValueError): configuration.load(p)
    missing = dict(good); missing.pop('device_id'); p.write_text(json.dumps(missing))
    with pytest.raises(ValueError): configuration.load(p)


def test_leader_registration_import_only_needs_used_names():
    tree = ast.parse((PKG / 'leader.py').read_text())
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or '').startswith('pioreactor') for a in n.names}
    assert imported == {'register_source_to_sink', 'TopicToParserToTable'}, 'an unused import can disable DB registration'


def test_d_chart_axis_starts_at_zero():
    # Pioreactor passes y_axis_domain to the chart as the least range to show; data above it still widens the axis
    text = (PKG / 'ui' / 'charts' / 'gravimetric_d.yaml').read_text(encoding='utf-8')
    line = [x for x in text.splitlines() if x.startswith('y_axis_domain:')]
    assert line == ['y_axis_domain: [0, 0.01]']
