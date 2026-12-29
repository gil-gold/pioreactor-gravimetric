"""Tests for verify_install.py: DB/column check and the MQTT->DB self-test logic, using a
temp sqlite DB and a fake publish() that stores rows through the plugin's leader parsers
(standing in for Pioreactor's mqtt_to_db_streaming). Off-target."""
from pathlib import Path
import importlib.util, json, os, sqlite3, tempfile
import pytest

PLUGIN = Path(os.environ.get('GRAV_PLUGIN_DIR') or Path(__file__).resolve().parents[1])
SQL = (PLUGIN / 'pioreactor_gravimetric' / 'additional_sql.sql').read_text()


def _vi():
    spec = importlib.util.spec_from_file_location('vi', PLUGIN / 'tools' / 'verify_install.py')
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


def _db(sql=SQL):
    p = Path(tempfile.mkdtemp()) / 'pioreactor.sqlite'
    c = sqlite3.connect(p); c.executescript(sql); c.close(); return str(p)


def _streaming_publish(db_path, mangle=None):
    from pioreactor_gravimetric import leader
    table = {s: (p, t) for s, p, t in leader.SINKS}
    def publish(topic, payload):
        if mangle: payload = mangle(payload)
        parser, t = table[topic.rsplit('/', 1)[1]]
        row = parser(topic, payload)
        c = sqlite3.connect(db_path); c.execute(f"INSERT INTO {t} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", list(row.values())); c.commit(); c.close()
    return publish


def test_db_check_detects_missing_table_and_column():
    vi = _vi()
    assert vi.check_db(_db(), SQL)['ok']
    broken = SQL.replace('reservoir_number INTEGER\n);', 'x INTEGER\n);', 1)
    res = vi.check_db(_db(broken), SQL)
    assert not res['ok'] and res['tables']['gravimetric_doses']['missing_columns'] == ['reservoir_number']
    res = vi.check_db(_db('CREATE TABLE other(a);'), SQL)
    assert not res['ok'] and not res['tables']['gravimetric_d_summary']['present']


def test_selftest_roundtrip_stores_null_not_zero():
    vi = _vi(); db = _db()
    res = vi.selftest(db, 'pio-test', 'pio-live', '_grav_selftest_20261221', _streaming_publish(db), sleep=lambda s: None)
    assert res['ok'], res
    assert res['dose_rows'] == [(0, None)] and res['summary_rows'][0][1:] == (None, None)
    assert res['export_view_rows'] == [('selftest_invalid', None)] and res['chart_view_points'] == 0


def test_selftest_catches_a_dose_stored_as_valid_with_zero():
    vi = _vi(); db = _db()
    res = vi.selftest(db, 'pio-test', 'pio-live', '_grav_selftest_y', _streaming_publish(db, mangle=lambda p: p.replace('"valid": false', '"valid": true')), sleep=lambda s: None)
    assert not res['ok']


@pytest.mark.parametrize('where', ['dose', 'd_summary'])
def test_selftest_detects_a_zero_written_for_invalid(where):
    """A streaming path that turned null into 0 must be caught, in either table."""
    vi = _vi(); db = _db(); good = _streaming_publish(db); key = ('_grav_selftest_x', 'pio-test', 't')
    def bad(topic, payload):
        if not topic.endswith('/' + where): return good(topic, payload)
        c = sqlite3.connect(db)
        if where == 'dose': c.execute("INSERT INTO gravimetric_doses (experiment,pioreactor_unit,timestamp,valid,measured_ml) VALUES (?,?,?,0,0.0)", key)
        else: c.execute("INSERT INTO gravimetric_d_summary (experiment,pioreactor_unit,timestamp,status,effective_d_h) VALUES (?,?,?,'collecting',0.0)", key)
        c.commit(); c.close()
    res = vi.selftest(db, 'pio-test', 'pio-live', '_grav_selftest_x', bad, sleep=lambda s: None)
    assert not res['ok'] and 'NULL' in res['error']


def test_selftest_refuses_live_unit_and_real_experiment_names():
    vi = _vi(); db = _db(); pub = _streaming_publish(db)
    with pytest.raises(ValueError): vi.selftest(db, 'pio-live', 'pio-live', '_grav_selftest_x', pub)
    with pytest.raises(ValueError): vi.selftest(db, 'pio-test', None, '_grav_selftest_x', pub)
    with pytest.raises(ValueError): vi.selftest(db, 'worker8', 'worker6,worker7, worker8,worker9', '_grav_selftest_x', pub)
    assert vi.selftest(db, 'grav_virtual', 'worker6,worker7,worker8,worker9', '_grav_selftest_x', pub, sleep=lambda s: None)['ok']
    sqlite3.connect(db).execute('DELETE FROM gravimetric_doses').connection.commit()
    with pytest.raises(ValueError): vi.selftest(db, 'pio-test', 'pio-live', 'Ecoli_chemostat_Dec', pub)
    assert sqlite3.connect(db).execute('SELECT COUNT(*) FROM gravimetric_doses').fetchone()[0] == 0


def test_selftest_times_out_when_streaming_did_not_store():
    vi = _vi(); db = _db()
    res = vi.selftest(db, 'pio-test', 'pio-live', '_grav_selftest_x', lambda t, p: None, wait_s=3, poll=1, sleep=lambda s: None)
    assert not res['ok'] and 'restart' in res['error']


def test_db_check_is_read_only():
    import hashlib
    vi = _vi(); db = _db(); h = hashlib.sha256(Path(db).read_bytes()).hexdigest()
    vi.check_db(db, SQL)
    assert hashlib.sha256(Path(db).read_bytes()).hexdigest() == h


def test_the_check_expects_exactly_what_the_plugin_ships():
    import re
    vi = _vi(); pkg = PLUGIN / 'pioreactor_gravimetric'
    assert {a for a in vi.ASSETS if a.endswith('.yaml')} == {str(p.relative_to(pkg)).replace('\\', '/') for p in pkg.rglob('*.yaml')} and all((pkg / a).exists() for a in vi.ASSETS)
    assert set(vi.TABLES) == set(re.findall(r'CREATE (?:TABLE|VIEW) IF NOT EXISTS (\w+)', SQL))
