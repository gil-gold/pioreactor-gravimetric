"""The set D line gets a faded shade of the unit's colour (trigger gravimetric_set_d_color in Pioreactor's own colour
table) and never touches a colour somebody chose. The two Pioreactor tables have the columns of the leader's schema."""
import json
import pytest
from test_job_contract import leader_db, insert, store
from test_restart_continues_d import BASE, fresh

SET = 'worker7 | Set D'; LINE = 'Set dose (100 %)'


def db_(units=('worker7',), exp='e'):
    db = leader_db()
    for u in units: insert(db, 'experiment_worker_assignments', pioreactor_unit=u, experiment=exp, assigned_at='t')
    return db


def ask(db, unit='worker7', exp='e'): insert(db, 'gravimetric_chart_colors', experiment=exp, pioreactor_unit=unit, timestamp='t')
def choose(db, unit, color): db.execute('INSERT OR REPLACE INTO experiment_unit_colors VALUES (?,?,?)', ('e', unit, color))
def colors(db, exp='e'): return dict(db.execute('SELECT pioreactor_unit,color FROM experiment_unit_colors WHERE experiment=? AND pioreactor_unit<>?', (exp, LINE)))
def faded(c): return '#' + ''.join(f'{(256 + int(c[i:i + 2], 16)) // 2:02X}' for i in (1, 3, 5))


def test_the_default_colour_of_each_unit_is_faded():
    units = ['worker6', 'worker7', 'worker8']; db = db_(units)
    for u in units: ask(db, u)
    assert colors(db) == {f'{u} | Set D': faded(c) for u, c in zip(units, ('#0077BB', '#009988', '#CC3311'))}          # the unit's own row is not written


def test_a_chosen_unit_colour_is_faded_and_kept():
    db = db_(); choose(db, 'worker7', '#ee3377'); ask(db); assert colors(db) == {'worker7': '#ee3377', SET: faded('#EE3377')}


def test_the_set_d_line_follows_when_the_units_colour_changes():
    db = db_(); ask(db); choose(db, 'worker7', '#112233'); ask(db); assert colors(db)[SET] == faded('#112233')
    choose(db, 'worker7', '#445566'); ask(db); ask(db); assert colors(db)[SET] == faded('#445566')


def test_a_chosen_set_d_colour_is_never_changed():
    db = db_(); choose(db, SET, '#123456'); ask(db); choose(db, 'worker7', '#EE3377'); ask(db); assert colors(db)[SET] == '#123456'
    db = db_(); ask(db); choose(db, SET, '#ABCDEF'); ask(db); choose(db, 'worker7', '#EE3377'); ask(db); assert colors(db)[SET] == '#ABCDEF'          # chosen after ours


def test_a_removed_row_is_added_again():
    db = db_(); ask(db); db.execute('DELETE FROM experiment_unit_colors'); ask(db); assert colors(db) == {SET: faded('#0077BB')}


def test_a_colour_that_is_not_rrggbb_changes_nothing_and_fails_nothing():
    db = db_(); choose(db, 'worker7', 'teal'); ask(db); assert SET not in colors(db)
    db = db_(); ask(db); choose(db, 'worker7', 'teal'); ask(db); assert colors(db)[SET] == faded('#0077BB')
    choose(db, 'worker7', '#112233'); ask(db); assert colors(db)[SET] == faded('#112233')


def test_experiments_and_other_rows_are_separate():
    db = db_(); choose(db, 'worker8', '#010203'); insert(db, 'experiment_unit_colors', experiment='other', pioreactor_unit='worker7', color='#FFFFFF'); ask(db)
    assert colors(db) == {'worker8': '#010203', SET: faded('#0077BB')} and colors(db, 'other') == {'worker7': '#FFFFFF'}


def test_the_job_asks_at_the_start_and_every_hour():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); n = lambda: sum(t.endswith('/chart_color') for t, _, _ in r.j.sent); assert n() == 1
    r.run(3600); assert n() == 2
    db = leader_db(); store(db, [x for x in r.j.sent if x[0].endswith('/chart_color')]); assert colors(db, 'exp1') == {'w1 | Set D': faded('#0077BB')}


def test_the_100_line_is_grey_unless_somebody_chose_a_colour():
    grey = lambda db: db.execute('SELECT color FROM experiment_unit_colors WHERE experiment=? AND pioreactor_unit=?', ('e', LINE)).fetchall()
    db = db_(('worker6', 'worker7')); ask(db, 'worker6'); ask(db); assert grey(db) == [('#8A8A8A',)]
    choose(db, LINE, '#123456'); ask(db); assert grey(db) == [('#123456',)]
