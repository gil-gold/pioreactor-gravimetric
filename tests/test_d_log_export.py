"""The Export page (6 datasets) and the history: every row written by an older version is still there and still
exported, and the new SQL only adds objects."""
import re, sqlite3, zipfile
from pathlib import Path
import pytest
from test_job_contract import PKG, leader_db, insert, store
from test_restart_continues_d import BASE

SW = PKG.parents[1]; NEW = (PKG / 'additional_sql.sql').read_text(encoding='utf-8')


def datasets():
    import yaml
    return {p.name: yaml.safe_load(p.read_text(encoding='utf-8')) for p in (PKG / 'exportable_datasets').glob('*.yaml')}


def rows(db, q, *a): c = db.execute(q, a); k = [d[0] for d in c.description]; return [dict(zip(k, r)) for r in c]


def old_rows(db):
    """A 1.1 summary with a D, one without, one without partners in the two side tables; doses and events."""
    for i, (st, d, sd) in enumerate([('ok', .044, .045), ('d_uncertain', None, .045), ('warming_up', None, None)]):
        k = dict(experiment='e', pioreactor_unit='u', timestamp=f'2026-12-28T0{i}:15:00Z'); insert(db, 'gravimetric_feed_rates', **k, status=st, effective_d_h=d, valid_events=5, total_events=6)
        if i < 2:
            insert(db, 'gravimetric_feed_rates_pw', **k, status=st, set_d_h=sd, culture_volume_ml=20., volume_source='bioreactor', pump_timing='pwm')
            for m, u in (('p2p', 1.2), ('pw', 9.9)): insert(db, 'gravimetric_d_quality', **k, method=m, status=st, window_h=3., d_uncertainty_pct=u)
    insert(db, 'gravimetric_reservoir_events', experiment='e', pioreactor_unit='u', timestamp='2026-12-28T01:00:00Z', reservoir_number=2, reason='manual_replacement', new_mass_g=480.)
    insert(db, 'gravimetric_setpoint_events', experiment='e', pioreactor_unit='u', timestamp='2026-12-28T02:00:00Z', previous_set_d_h=.045, new_set_d_h=.09)


def test_the_six_datasets_read_existing_objects():
    d = datasets(); db = leader_db(); assert set(d) == {'doses.yaml', 'effective_d.yaml', 'events.yaml', 'feed_rates.yaml', 'reservoir_mass.yaml', 'waste.yaml'} and len({x['dataset_name'] for x in d.values()}) == 6
    for f, x in d.items():
        cols = {r[1] for r in db.execute(f"PRAGMA table_info({x['table']})")}; assert {'experiment', 'pioreactor_unit', x['default_order_by'], *x['timestamp_columns']} <= cols, f
        db.execute(f"SELECT * FROM {x['table']} WHERE experiment=? AND pioreactor_unit=? ORDER BY {x['default_order_by']}", ('e', 'u')).fetchall()


def test_d_as_shown_has_the_old_and_the_new_rows():
    db = leader_db(); old_rows(db); store(db, BASE().j.sent); table = datasets()['feed_rates.yaml']['table']
    old = rows(db, f"SELECT * FROM {table} WHERE experiment='e' ORDER BY timestamp"); new = rows(db, f"SELECT * FROM {table} WHERE experiment='exp1' ORDER BY timestamp")
    assert [(r['status'], r['effective_d_h'], r['set_d_h']) for r in old] == [('ok', .044, .045), ('d_uncertain', None, .045), ('warming_up', None, None)]          # hidden: empty, never 0
    r = old[0]; assert (r['d_uncertainty_pct'], r['window_hours'], r['culture_volume_ml'], r['doses_used'], r['doses_total'], r['volume_source']) == (1.2, 3., 20., 5, 6, 'bioreactor')
    assert len(new) == len(BASE().summaries()) and new[-1]['status'] == 'ok' and new[-1]['effective_d_h'] == pytest.approx(.081, rel=.01) and new[-1]['set_d_h'] == pytest.approx(.09)
    assert not [r for r in old + new if r['effective_d_h'] == 0]


def test_the_events_list_has_both_kinds():
    db = leader_db(); old_rows(db); r = rows(db, 'SELECT * FROM gravimetric_events ORDER BY timestamp'); assert [x['event'] for x in r] == ['reservoir_replaced', 'setpoint_changed']
    assert r[0]['new_mass_g'] == 480. and r[0]['new_set_d_h'] is None and r[1]['new_set_d_h'] == .09 and r[1]['reservoir_number'] is None


def test_the_sql_never_removes_anything():
    code = re.sub(r'--[^\n]*', '', NEW); assert not re.search(r'\b(DROP|ALTER|DELETE|REPLACE)\b', code, re.I)
    outside = re.sub(r'CREATE TRIGGER.*?END;', '', code, flags=re.S); assert not re.search(r'\b(INSERT|UPDATE)\b', outside, re.I)
    assert all('IF NOT EXISTS' in s for s in outside.split(';') if s.strip()) and re.findall(r'CREATE TRIGGER (?:IF NOT EXISTS )?(\w+)', code) == ['gravimetric_set_d_color', 'gravimetric_set_dose_color']
