#!/usr/bin/env python3
"""Post-install verification for pioreactor-gravimetric.

  # Worker (non-live) or Leader, read-only:
  python3 verify_install.py --role worker --expect 1.3.0 --output verify_worker.json
  python3 verify_install.py --role leader --expect 1.3.0 --output verify_leader.json

  # Leader only, OPTIONAL, WRITES test rows to the leader DB (needs explicit approval):
  python3 verify_install.py --role leader --expect 1.3.0 \
      --selftest-unit <NON-LIVE worker> --live-unit <LIVE worker> \
      --selftest-experiment _grav_selftest_YYYYMMDD

Read-only part: installed version, plugin entry point, packaged UI/export/SQL assets,
`pio run gravimetric_feed --help`, leader DB tables/columns (sqlite mode=ro).
Self-test: publishes one INVALID dose and one INVALID summary record (all D values
null) for the test unit/experiment over MQTT, waits for the leader's mqtt_to_db
streaming to store them, and checks the DB holds NULL (never 0). It refuses an
experiment name not starting with _grav_selftest and a unit equal to --live-unit.
It does not check the web UI or the Export page: those are manual steps (README).
Exit 0 = all checks passed, 1 = a check failed.
"""
import argparse, importlib, importlib.metadata, json, sqlite3, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

DIST = 'pioreactor-gravimetric'; PKG = 'pioreactor_gravimetric'
TABLES = ('gravimetric_doses', 'gravimetric_d_summary', 'gravimetric_reservoir_mass', 'gravimetric_reservoir_events',
          'gravimetric_setpoint_events', 'gravimetric_chart_colors', 'gravimetric_waste_doses', 'gravimetric_waste_mass', 'gravimetric_in_out',
          'gravimetric_feed_rates', 'gravimetric_doses_pw', 'gravimetric_feed_rates_pw', 'gravimetric_d_quality', 'gravimetric_dose_flags',  # data of development builds, still read
          'gravimetric_d_points', 'gravimetric_d_line_v2', 'gravimetric_pump_delivery', 'gravimetric_pump_delivery_line', 'gravimetric_d_log', 'gravimetric_events',  # views: charts and export
          'gravimetric_d_layers', 'gravimetric_pct_nominal', 'gravimetric_feed_summary', 'gravimetric_d_chart', 'gravimetric_dilution')  # views of development builds
LEGACY_DISTS = ('pioreactor-gravimetric-handoff',)   # development name; must be uninstalled first
# contract test: equals the yaml files the wheel ships
ASSETS = ('additional_sql.sql', 'additional_config.ini', 'calibration.py', 'dline.py', 'waste.py', 'exportable_datasets/waste.yaml', 'optional_ui/gravimetric_waste.yaml', 'exportable_datasets/effective_d.yaml', 'ui/jobs/gravimetric_feed.yaml',
          'ui/charts/gravimetric_d.yaml', 'ui/charts/gravimetric_pump_delivery.yaml', 'exportable_datasets/doses.yaml', 'exportable_datasets/feed_rates.yaml',
          'exportable_datasets/reservoir_mass.yaml', 'exportable_datasets/events.yaml')
SELFTEST_PREFIX = '_grav_selftest'


def expected_columns(sql_text):
    db = sqlite3.connect(':memory:'); db.executescript(sql_text)
    return {t: [r[1] for r in db.execute(f'PRAGMA table_info({t})')] for t in TABLES}


def check_db(db_path, sql_text):
    out = {'ok': True, 'tables': {}}
    want = expected_columns(sql_text)
    try:
        con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    except Exception as e:
        return {'ok': False, 'error': f'cannot open {db_path} read-only: {e}'}
    try:
        for t, cols in want.items():
            have = [r[1] for r in con.execute(f'PRAGMA table_info({t})')]
            missing = sorted(set(cols) - set(have))
            n = con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] if have else None
            out['tables'][t] = {'present': bool(have), 'missing_columns': missing, 'rows': n}
            if not have or missing: out['ok'] = False
    finally:
        con.close()
    return out


def selftest_records(unit, experiment):
    ts = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    base = f'pioreactor/{unit}/{experiment}/gravimetric_feed/'
    # the number fields deliberately carry 0.0: the leader must still store NULL
    dose = {'timestamp': ts, 'valid': False, 'reason': 'selftest_invalid', 'measured_ml': 0.0, 'reported_ml': 0.3, 'reservoir_number': 1}
    summ = {'timestamp': ts, 'status': 'selftest_invalid', 'effective_d_h': 0.0, 'd_uncertainty_pct': None, 'doses_used': 0, 'doses_total': 1}
    return [(base + 'dose', json.dumps(dose)), (base + 'd_summary', json.dumps(summ))]


def selftest(db_path, unit, live_unit, experiment, publish, wait_s=20.0, poll=1.0, sleep=time.sleep):
    if not experiment.startswith(SELFTEST_PREFIX):
        raise ValueError(f'self-test experiment must start with {SELFTEST_PREFIX}')
    live = {u.strip() for u in (live_unit or '').split(',') if u.strip()}
    if not unit or not live or unit in live:
        raise ValueError('refusing: --selftest-unit must be given and must not be one of --live-unit (comma-separated list of ALL units in live experiments)')
    for topic, payload in selftest_records(unit, experiment):
        publish(topic, payload)
    res = {'ok': False, 'experiment': experiment, 'unit': unit}
    waited = 0.0
    while waited <= wait_s:
        con = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
        try:
            d = con.execute('SELECT valid, measured_ml FROM gravimetric_doses WHERE experiment=? AND pioreactor_unit=?', (experiment, unit)).fetchall()
            s = con.execute('SELECT status, effective_d_h, mean_dose_ml FROM gravimetric_d_summary WHERE experiment=? AND pioreactor_unit=?', (experiment, unit)).fetchall()
            lg = con.execute('SELECT status, effective_d_h FROM gravimetric_d_log WHERE experiment=? AND pioreactor_unit=?', (experiment, unit)).fetchall()
            pc = con.execute("SELECT COUNT(*) FROM gravimetric_d_line_v2 WHERE experiment=? AND (pioreactor_unit=? OR pioreactor_unit LIKE ?)", (experiment, unit, unit + ' | %')).fetchone()[0]
        finally:
            con.close()
        if d and s:
            res.update(dose_rows=d, summary_rows=s, export_view_rows=lg, chart_view_points=pc, waited_s=waited)
            res['ok'] = (all(v == 0 and m is None for v, m in d) and all(x[1] is None and x[2] is None for x in s)
                         and len(lg) == len(s) and all(x[1] is None for x in lg) and pc == 0)
            if not res['ok']: res['error'] = 'invalid record stored with a number (expected NULL)'
            return res
        sleep(poll); waited += poll
    res['error'] = f'rows not in DB after {wait_s} s: is mqtt_to_db_streaming running and did it load the plugin (restart needed)?'
    return res


def default_publish(topic, payload):
    from pioreactor.pubsub import publish  # uses the cluster's MQTT settings/auth
    publish(topic, payload, qos=1)


def run(role, expect, db_path=None, cli=True, selftest_args=None, publish=default_publish):
    r = {'role': role, 'checks': {}, 'errors': [], 'warnings': []}
    def chk(name, ok, detail=None):
        r['checks'][name] = {'ok': bool(ok), **({'detail': detail} if detail is not None else {})}
        if not ok: r['errors'].append(name + (f': {detail}' if detail is not None else ''))
    try: ver = importlib.metadata.version(DIST)
    except importlib.metadata.PackageNotFoundError: ver = None
    chk('installed_version', ver == expect, ver)
    legacy = {}
    for dn in LEGACY_DISTS:
        try: legacy[dn] = importlib.metadata.version(dn)
        except importlib.metadata.PackageNotFoundError: pass
    chk('no_legacy_plugin_installed', not legacy, legacy or None)
    try:
        eps = importlib.metadata.entry_points()
        group = eps.select(group='pioreactor.plugins') if hasattr(eps, 'select') else eps.get('pioreactor.plugins', [])
        chk('entry_point', any(e.value.strip() == PKG for e in group), [e.value for e in group])
    except Exception as e:
        chk('entry_point', False, str(e))
    sql_text = None
    try:
        pkg = importlib.import_module(PKG); root = Path(pkg.__file__).parent
        missing = [a for a in ASSETS if not (root / a).exists()]
        chk('packaged_assets', not missing, missing or str(root))
        sql_text = (root / 'additional_sql.sql').read_text()
        chk('package_version_attr', getattr(pkg, '__version__', None) == expect, getattr(pkg, '__version__', None))
        # the package records import problems instead of hiding them
        errs = dict(getattr(pkg, 'IMPORT_ERRORS', {}) or {})
        cal_err = errs.pop('calibration', None)
        chk('plugin_modules_import', not errs, errs or None)
        try:
            calmod = importlib.import_module(PKG + '.calibration')
            reg = getattr(calmod, 'REGISTERED', False)
            r['calibration_protocol'] = {'registered': reg, 'error': cal_err or getattr(calmod, 'REGISTRATION_ERROR', None)}
            if not reg and role == 'worker':
                r['warnings'].append('media_scale calibration protocol not registered with Pioreactor (is this Pioreactor 26.13 or newer?): ' + str(r['calibration_protocol']['error']))
        except Exception as e:
            r['warnings'].append(f'calibration module: {e}')
    except Exception as e:
        chk('import_package', False, str(e))
    if cli:
        try:
            p = subprocess.run(['pio', 'run', 'gravimetric_feed', '--help'], capture_output=True, text=True, timeout=60)
            chk('cli_command', p.returncode == 0 and '--config-path' in p.stdout, (p.stdout + p.stderr)[-300:])
        except Exception as e:
            chk('cli_command', False, str(e))
    if role == 'leader':
        if db_path is None:
            try:
                from pioreactor.config import config
                db_path = config.get('storage', 'database')
            except Exception as e:
                chk('db_path', False, str(e))
        if db_path and sql_text:
            res = check_db(db_path, sql_text); r['db'] = res
            chk('db_tables', res.get('ok'), res.get('error'))
        if selftest_args and db_path:
            try:
                res = selftest(db_path, publish=publish, **selftest_args); r['selftest'] = res
                chk('selftest_null_not_zero', res['ok'], res.get('error'))
            except Exception as e:
                chk('selftest_null_not_zero', False, str(e))
    r['not_checked'] = ['web UI job card and charts render', 'Export page lists and exports the 6 datasets', 'live pump timing', 'measurement accuracy']
    return r


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--role', choices=('leader', 'worker'), required=True); p.add_argument('--expect', default='1.3.0')
    p.add_argument('--db'); p.add_argument('--no-cli', action='store_true'); p.add_argument('--output', default='gravimetric_verify.json')
    p.add_argument('--selftest-unit'); p.add_argument('--live-unit'); p.add_argument('--selftest-experiment')
    a = p.parse_args(argv)
    st = None
    if a.selftest_unit or a.selftest_experiment:
        if a.role != 'leader': p.error('self-test runs on the leader only')
        st = {'unit': a.selftest_unit, 'live_unit': a.live_unit, 'experiment': a.selftest_experiment or ''}
    r = run(a.role, a.expect, a.db, not a.no_cli, st)
    Path(a.output).write_text(json.dumps(r, indent=2, default=str) + '\n'); print(json.dumps(r, indent=2, default=str))
    return 1 if r['errors'] else 0


if __name__ == '__main__':
    sys.exit(main())
