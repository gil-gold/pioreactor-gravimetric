"""The card in Pioreactor's UI: which fields, which are locked, and every text they can show."""
import re, sys, types
from pathlib import Path
import pytest
import test_job_contract as jc
from test_job_contract import PKG, _job
from test_restart_continues_d import BASE, CYC, fresh

MINUS, PM, MAX = '\u2212', '\u00b1', 22
NB = '\u00a0'


def ui():
    import yaml
    return yaml.safe_load((PKG / 'ui' / 'jobs' / 'gravimetric_feed.yaml').read_text(encoding='utf-8'))


def cls(): jc._load_job(); return sys.modules['pioreactor_gravimetric.job'].GravimetricFeed
def result(**k): return {'status': 'ok', 'effective_d_h': .0234, 'uncertainty_pct': 3., 'doses': 22, 'doses_total': 22, 'hours': 12.1, 'hours_needed': 6, 'window_h': 12, 'mean_ml': .254, 'sd_ml': .03, **k}
def card(j): return {k: getattr(j, k) for k in j.published_settings if k.startswith('card_')}


# ------------------------------------------------------------------ fields
def test_every_field_exists_in_the_job_and_only_settings_can_be_edited():
    y = {s['key']: s for s in ui()['published_settings']}; p = cls().published_settings
    assert set(y) == set(p) and len(y) == len(ui()['published_settings'])
    for k, s in y.items(): assert s['editable'] is p[k]['settable'], k                     # `editable: false` is what locks the field in the page
    assert {k for k in p if p[k]['settable']} == {'d_window_hours', 'culture_volume_ml', 'reservoir_reset'}
    assert all(hasattr(cls(), f'set_{k}') for k in p if p[k]['settable']) and not [k for k in p if not p[k]['settable'] and hasattr(cls(), f'set_{k}')]


def test_types_limits_and_labels():
    y = {s['key']: s for s in ui()['published_settings']}; p = cls().published_settings; job = sys.modules['pioreactor_gravimetric.job']
    for k, s in y.items():
        assert {'string': 'string', 'float': 'numeric', 'boolean': 'boolean'}[p[k]['datatype']] == s['type'] and p[k].get('unit') == s.get('unit'), k
        if s['display']: assert s['label'].startswith('Media scale: ')
        if s['editable']: assert len(s['description']) > 40                                  # an input explains itself
    assert (y['d_window_hours']['min'], y['d_window_hours']['max']) == job.BOUNDS['d_window_hours']
    assert y['culture_volume_ml']['min'] == 0 and y['culture_volume_ml']['max'] == job.BOUNDS['culture_volume_ml'][1]      # 0 = follow Pioreactor


def test_the_card_shows_only_four_fields():
    assert [s['key'] for s in ui()['published_settings'] if s['display']] == ['card_status', 'card_d', 'card_basis', 'd_window_hours']


# ------------------------------------------------------------------ texts
def test_values_when_d_is_known():
    j = _job()[3]; j._exchange_ml = .3; j._show(result(), .0273)
    assert card(j) | {'card_status': None, 'card_set_d': None, 'card_weight': None} == {
        'card_status': None, 'card_set_d': None, 'card_weight': None, 'card_d': f'0.0234{NB}{PM}{NB}0.0014 (target{NB}0.0273)', 'card_vs_set': f'0.0273 ({MINUS}14 %)', 'card_doubling': f'29.6 {PM} 1.7',
        'card_dose': '0.254, set 0.300', 'card_dose_sd': '0.030', 'card_basis': f'22 doses in 12 h (dose{NB}SD{NB}12{NB}%)'}
    j._show(result(effective_d_h=.03), .0273); assert j.card_vs_set == '0.0273 (+10 %)'
    j._exchange_ml = None; j._show(result(), None); assert j.card_vs_set is None and j.card_dose == '0.254' and j.card_d == f'0.0234{NB}{PM}{NB}0.0014'      # no set D: no target


def test_the_interval_is_the_95_percent_interval_of_the_mean():
    """Not the SD of the doses; the label says so, and for steady doses it equals Student t x the standard error."""
    from pioreactor_gravimetric import dline
    y = {s['key']: s for s in ui()['published_settings']}; assert '95% CI' in y['card_d']['label'] and 'SD' not in y['card_d']['label']
    j = _job()[3]; f = lambda **k: (j._show(result(**k), .0273), float(j.card_d.split(PM)[1].split(' (')[0]))[1]
    assert f() == pytest.approx(1.96 * .03 * .0234, abs=5e-5) and f(sd_ml=.3) == f()                       # only the standard error counts
    assert 1.96 * dline.t_factor(21) == pytest.approx(2.080, abs=.002)                                   # t(0.975, 21)


def test_no_dose_spread_from_too_few_doses():
    j = _job()[3]; j._show(result(status='collecting', effective_d_h=None, doses=2, doses_total=2, hours=1.1), .0273); assert j.card_basis == '2 doses in 1 h'


def test_a_d_over_less_than_the_averaging_time_says_so():
    j = _job()[3]
    for h, text in ((7.1, '13 doses in 7 h'), (10.7, '13 doses in 11 h'), (11.5, '13 doses in 12 h')):
        j._show(result(hours=h, doses=13, doses_total=13, window_h=12.), .0273); assert j.card_basis.split(' (')[0] == text


@pytest.mark.parametrize('status', ['collecting', 'uncertain', 'irregular', 'no_recent_good_dose', 'no_culture_volume'])
def test_hidden_values_are_empty_and_never_zero(status):
    j = _job()[3]; j._show(result(), .0273); j._show(result(status=status, effective_d_h=None, doses=0, doses_total=0, mean_ml=None, sd_ml=None, hours=0, uncertainty_pct=None), .0273)
    assert all(getattr(j, k) is None for k in sys.modules['pioreactor_gravimetric.job'].CARD_D if k not in ('card_vs_set', 'card_d')) and j.card_vs_set == '0.0273' and j.card_d == f'\u2014 (target{NB}0.0273)'   # the target is still told
    j._show(result(status=status, effective_d_h=None, doses=4, doses_total=6), .0273)        # the doses are still told
    assert j.effective_d_h is None and j.card_d == f'\u2014 (target{NB}0.0273)' and j.card_vs_set == '0.0273' and j.card_doubling is None and j.card_dose and j.card_basis == f'4 of 6 doses in 12 h (dose{NB}SD{NB}12{NB}%)'


def test_the_status_says_what_is_missing():
    j = _job()[3]; s = j._status_text; c = lambda **k: s(result(status='collecting', **k))
    assert c(hours_needed=None) == 'Wait, first doses' and c(hours=3.1) == 'Wait, 3.1 of 6 h' and c(hours=7, doses=3) == 'Wait, 3 of 5 doses'
    assert s(result(status='uncertain', uncertainty_pct=12.4)) == f'Uncertain, {PM}24 %' and s(result(status='uncertain', uncertainty_pct=None)) == 'Uncertain'
    j._status('ok', s(result())); assert j.card_status == 'Measuring' and j.measurement_status == 'ok'


def test_every_status_code_has_a_text_in_plain_words():
    src = (PKG / 'job.py').read_text(encoding='utf-8') + (PKG / 'dline.py').read_text(encoding='utf-8') + (PKG / 'core.py').read_text(encoding='utf-8')
    codes = set(re.findall(r"""['"]status['"]\]?\s*[:=]\s*'(\w+)'""", src)) | set(re.findall(r"_status\('(\w+)'\)", src)) | {'irregular', 'no_recent_good_dose', 'scale_no_data', 'scale_stuck', 'scale_disconnected', 'reader_error', 'ok'}
    own = {'collecting', 'uncertain'}; assert codes - own <= set(cls().STATUS_TEXT), codes
    assert all('_' not in t for t in cls().STATUS_TEXT.values())


def test_every_text_fits_the_field():
    j = _job()[3]; texts = list(cls().STATUS_TEXT.values()) + ['Bottle changed', 'Set D changed']
    texts += [j._status_text(result(status='collecting', hours=h, hours_needed=n, doses=d)) for h, n, d in ((23.9, 24, 99), (0, .125, 0), (30, 24, 4), (99.9, 144, 5))]
    texts += [j._status_text(result(status='uncertain', uncertainty_pct=u)) for u in (10.4, 100, 4321)]
    for d, u in ((.0012, 10), (.0234, 3), (.9999, 10), (1.234, 9.9), (12.345, 10)):
        for ml, sd in ((.0123, .0004), (.3, .1), (12.345, 1.234)):
            j._exchange_ml = ml; j._show(result(effective_d_h=d, uncertainty_pct=u, mean_ml=ml, sd_ml=sd, doses=2879, doses_total=2880, hours=48), .01); texts += [v for k, v in card(j).items() if k not in ('card_status',) and v]
    assert max(texts, key=len) and all(len(line) <= MAX for t in texts for line in t.replace(' (target', '\n(target').replace(' doses in', '\ndoses in').replace(' (dose', '\n(dose').split('\n')), sorted(texts, key=len)[-3:]


# ------------------------------------------------------------------ in a run
def test_the_card_of_a_steady_run():
    r = fresh(BASE()); r.start(); assert r.j.card_status == 'Starting' and r.j.card_d is None
    r.pwm(False); r.run(60); c = card(r.j)
    assert c['card_status'] == 'Measuring' and c['card_set_d'] == '0.0900' and c['card_d'].startswith('0.0808') and c['card_vs_set'] == f'0.0900 ({MINUS}10 %)'
    assert c['card_dose'] == '0.270, set 0.300' and re.fullmatch(r'\d (of \d )?doses in 1 h( \(dose\xa0SD\xa0\d+\xa0%\))?', c['card_basis']) and re.fullmatch(r'29\d\.\d', c['card_weight'])
    assert all(len(line) <= MAX for v in c.values() if v for line in v.replace(' (target', '\n(target').replace(' (dose', '\n(dose').split('\n'))      # the target and the dose SD may go to a second line


def test_the_mean_dose_and_its_sd_are_those_of_the_stored_doses():
    import json, statistics
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); s = r.summaries()[-1]; e = r.j.engine
    ms = [m for _, b, m in e.cycles() if m is not None][-s['doses_used']:]
    assert s['mean_dose_ml'] == pytest.approx(statistics.fmean(ms)) and s['dose_sd_ml'] == pytest.approx(statistics.stdev(ms))
    assert r.j.card_dose.startswith(f"{s['mean_dose_ml']:.3f}") and r.j.card_dose_sd == f"{s['dose_sd_ml']:.3f}"


def test_a_scale_fault_empties_the_card_and_it_fills_again():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); j = r.j
    for code, text in (('scale_disconnected', 'Scale unplugged'), ('scale_no_data', 'No scale data'), ('scale_stuck', 'Scale frozen'), ('reader_error', 'Scale error')):
        j._fault(code); c = card(j); assert c.pop('card_status') == text and c.pop('card_set_d') == '0.0900' and set(c.values()) == {None}, (code, c)
    j._receiving = True; r.run(20); assert j.card_status == 'Measuring' and j.card_d and j.card_weight


def test_the_set_d_change_clears_what_belongs_to_the_old_set_d():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); r.set = (.6, 10.0, 'chemostat'); r.settings(); j = r.j
    assert j.card_status == 'Set D changed' and j.card_set_d == '0.1800' and j.card_d is None and j.card_vs_set is None and j.card_dose is None and j.card_basis is None and j.card_weight
    r.run(20); assert j.card_status in ('Wait, first doses', 'Wait, 0 of 30 min') and j.card_d == f'\u2014 (target{NB}0.1800)' and j.card_vs_set == '0.1800'


def test_unchanged_values_are_not_published_again():
    r = fresh(BASE()); r.start(); r.pwm(False); r.run(60); n = {}
    old = type(r.j).__setattr__
    def spy(self, k, v):
        if k in self.published_settings: n[k] = n.get(k, 0) + 1
        old(self, k, v)
    type(r.j).__setattr__ = spy
    try: r.j._next_summary = 0; r.run(5)
    finally: type(r.j).__setattr__ = old
    assert not [k for k in n if k != 'card_weight'], n


def test_a_refused_value_is_explained_with_the_name_on_the_card():
    j = _job()[3]; job = sys.modules['pioreactor_gravimetric.job']; y = {s['key']: s['label'] for s in ui()['published_settings']}
    assert all(job.LABEL[k] == y[k] for k in job.BOUNDS)
    with pytest.raises(ValueError, match='"Media scale: averaging time" must be a number between 0.25 and 48, got 999. Nothing was changed.'): j.set_d_window_hours(999)
    with pytest.raises(ValueError, match='"Media scale: culture volume for D" must be a number'): j.set_culture_volume_ml(99999)
    assert j.engine.window_hours == 12 and j.engine.cal.culture_volume_ml == 20


def test_waiting_for_a_long_time_is_shown_in_whole_hours():
    j = _job()[3]; assert j._status_text(result(status='collecting', hours=10.2, hours_needed=12)) == 'Wait, 10 of 12 h'
    # fast doses, seen on a Pioreactor as 'Wait, 0.2 of 0.2 h' and '2 of 2 (0 of 0.5 h)'
    assert j._status_text(result(status='collecting', hours=.167, hours_needed=.25)) == 'Wait, 10 of 15 min'
    for h, text in ((.17, '3 doses in 10 min'), (.5, '3 doses in 30 min')): j._show(result(hours=h, doses=3, doses_total=3, window_h=.5), .18); assert j.card_basis.split(' (')[0] == text
