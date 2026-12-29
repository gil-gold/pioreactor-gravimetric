"""One warning when D stays far from the set D for a whole averaging window; not again until D was back near the set D
or the set D changed, also over a restart of the job."""
import json
import pytest
from test_job_contract import _job
from test_restart_continues_d import BASE, CYC, fresh

TEXT = 'medium than set, over the last'


def r_(d, unc=1., hours=12., **k): return {'status': 'ok', 'effective_d_h': d, 'uncertainty_pct': unc, 'hours': hours, 'window_h': 12., 'mean_ml': .25, **k}
def said(j): return [m for l, m in j.logger.msgs if l == 'W' and TEXT in m]


def test_one_warning_and_what_it_says():
    j = _job()[3]
    for _ in range(5): j._check_deviation(r_(.08), .1)
    assert len(said(j)) == 1 and '20 % less medium' in said(j)[0] and 'last 12 h (0.250 mL per dose)' in said(j)[0] and 'was not changed' in said(j)[0]


def test_too_much_medium_is_reported_as_well():
    j = _job()[3]; j._check_deviation(r_(.115), .1); assert len(said(j)) == 1 and '15 % more' in said(j)[0]


@pytest.mark.parametrize('case', [('small', r_(.092)), ('uncertain', r_(.088, unc=5.)), ('half a window', r_(.08, hours=6.)), ('hidden', r_(None, status='collecting'))])
def test_no_warning_without_a_reason(case):
    j = _job()[3]; j._check_deviation(case[1], .1); assert not said(j), case[0]


def test_no_set_d_or_switched_off_gives_no_warning():
    j = _job()[3]; j._check_deviation(r_(.05), None); j._check_deviation(r_(.05), 0.); assert not said(j)
    j = _job(deviation_warn_pct=0)[3]; j._check_deviation(r_(.05), .1); assert not said(j)


def test_it_is_armed_again_only_when_d_came_back_near_the_set_d():
    j = _job()[3]; j._check_deviation(r_(.08), .1); j._check_deviation(r_(.093), .1); j._check_deviation(r_(.08), .1); assert len(said(j)) == 1        # 7 %: not back yet
    j._check_deviation(r_(.097), .1); j._check_deviation(r_(.08), .1); assert len(said(j)) == 2


def low(size=.2):
    """9 normal doses, then the pump gives a third less than set (not weak enough to be a LOW FEED)."""
    r = fresh(BASE()); r.cfg.with_name('state.json').unlink(missing_ok=True); c = json.loads(r.cfg.read_text()); c['deviation_warn_pct'] = 20; r.cfg.write_text(json.dumps(c))
    r.start(); r.pwm(False); r.dose = size; r.run(8 * CYC); return r


def test_in_a_run_once_and_not_again_after_a_restart():
    r = low(); assert len(said(r.j)) == 1 and not [m for _, m in r.j.logger.msgs if 'weak or empty' in m]
    assert json.loads(r.cfg.with_name('state.json').read_text())['experiments']['exp1']['deviation_reported'] is True
    r.stop(); r.start(); r.pwm(False); r.run(3 * CYC); assert r.j.card_vs_set.endswith(' (\u221233 %)') and not said(r.j)


def test_a_new_set_d_arms_it_again():
    r = low(); r.set = (.31, 10.0, 'chemostat'); r.settings(); r.run(9 * CYC); assert len(said(r.j)) == 2
