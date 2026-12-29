"""A weak dose (below 60 % of the last normal ones, relative to what the pump reported) is low_delivery: its value
is kept in the record, and it is left out of D like a dose that did not arrive at all. The card: test_card.py,
after a bottle change: test_line_filling.py."""
import math, random, sys
import pytest
from pioreactor_gravimetric.core import Cal, DoseEngine, FEED_INTERRUPTED

INTERVAL = 1980; PUMP = 5


def sim(sizes, reported=.3, frac=None, actions=(), noise=.003, seed=3):
    """One dose per entry of `sizes` (g actually leaving the bottle into the culture)."""
    e = DoseEngine(Cal(0, 1, 1, 20), settle_s=15, min_plateau_s=60)
    e.min_signal_sd_g = 2e-4; e.window_hours = 6; e.min_events = 2; e.max_uncertainty_pct = 50
    if frac is not None: e.low_delivery_frac = frac
    starts = [600 + k * INTERVAL for k in range(len(sizes))]
    acts = dict(actions); rnd = random.Random(seed)
    rep = reported if isinstance(reported, (list, tuple)) else [reported] * len(sizes)
    for s in range(0, starts[-1] + INTERVAL):
        if s in acts: acts[s](e)
        if s in starts:
            k = starts.index(s); e.pump(s, True)
            if rep[k] is not None: e.reported(s + .1, rep[k])
            e.pump(s + PUMP, False)
        left = sum(sz * min(1, max(0, (s + .5 - st) / PUMP)) for st, sz in zip(starts, sizes))
        e.add_mass(s + .5, 500 - left + rnd.gauss(0, noise))
        if s % 60 == 0: e.finalize_due()
    e.flush(); e.pump(starts[-1] + INTERVAL, True); e.finalize_due()
    return e, [d for d in e.doses if d.start in starts], starts


def not_in_d(e, d):
    """The dose has a cycle, but no amount: its time is left out too, it is not counted as 0."""
    return [m for s, _, m in e.cycles() if abs(s * 3600 - d.start) < .01] == [None]


def test_steady_doses_are_never_flagged_even_at_84_percent_of_the_median():
    # the replays' steady doses are >= 84 % of the median; a 0.25 g pump that dips to 0.21 g is ok
    e, d, _ = sim([.25, .25, .26, .24, .21, .25, .25])
    assert [x.reason for x in d] == ['ok'] * 7


def test_low_dose_is_flagged_keeps_its_value_and_is_left_out_of_d():
    e, d, st = sim([.25] * 4 + [.08, .14] + [.25] * 4)
    r = [x.reason for x in d]
    assert r[4] == r[5] == 'low_delivery', r
    for x in d[4:6]:
        assert x.valid and x.measured_ml == pytest.approx(x.m4_g)      # value kept (never 0, never hidden)
        assert not_in_d(e, x)              # ... but not a culture dose for D
    s = e.summary(st[-1] + INTERVAL - 1)
    assert s['doses_total'] - s['doses'] >= 2 and s['effective_d_h'] is not None


def test_first_doses_use_the_reported_volume_as_reference():
    """The first weak doses came after only 2 normal ones."""
    e, d, _ = sim([.25, .25, .076, .139, .25])
    assert [x.reason for x in d] == ['ok', 'ok', 'low_delivery', 'low_delivery', 'ok']
    assert d[2].m4_ref == 1.0                                         # fallback: the reported volume


def test_a_long_stall_stays_flagged_the_reference_does_not_follow_it_down():
    e, d, _ = sim([.25] * 4 + [.0] * 6 + [.25] * 2)
    r = [x.reason for x in d]
    assert r[4:10] == ['low_delivery'] * 6 and r[10:] == ['ok', 'ok'], r


def test_variable_doses_follow_the_reported_volume():
    sizes = [.25, .5, .12, .37, .2, .6, .15]
    e, d, _ = sim(sizes, reported=[s / .83 for s in sizes])           # the pump reports each commanded volume
    assert [x.reason for x in d] == ['ok'] * 7


def test_unreported_doses_use_the_m4_median():
    e, d, _ = sim([.25] * 4 + [.1, .25], reported=None)
    assert [x.reason for x in d][3:] == ['ok', 'low_delivery', 'ok']


def test_switch_off_and_configurable_fraction():
    e, d, _ = sim([.25] * 4 + [.14], frac=0)
    assert d[4].reason == 'ok' and d[4].m4_ref is None
    e, d, _ = sim([.25] * 4 + [.14], frac=.5)                         # 0.14/0.25 = 56 % > 50 %
    assert d[4].reason == 'ok'


def test_dose_not_delivered_is_the_same_state_for_d():
    assert set(FEED_INTERRUPTED) == {'low_delivery', 'dose_not_delivered'}
    e, d, _ = sim([.25, .25, .25, .25], frac=0)
    x = d[-1]; x.reason = 'dose_not_delivered'
    assert not_in_d(e, x) and x.measured_ml is not None


def test_job_reads_the_parameters_from_config():
    import test_job_contract as jc
    e = jc._job()[3].engine; assert (e.low_delivery_frac, e.low_delivery_n, e.low_delivery_min, e.line_fill_s) == (.6, 5, 3, 12 * 3600)
    e = jc._job(low_delivery_frac=0, line_fill_h=6)[3].engine; assert (e.low_delivery_frac, e.line_fill_s) == (0, 6 * 3600)


def test_intermittent_refill_reference_is_not_eroded():
    """A sequence like the ones seen after a bottle change:
    weak, weak, normal, normal, then no drop x3. The flag closes at the first normal dose and opens
    again; the reference (median of normal doses) never follows the interrupted ones down."""
    m4 = [.25, .25, .075, .14, .245, .245, -.005, -.01, -.03, .25]
    e, d, _ = sim(m4)
    r = [x.reason for x in d]
    assert r[:2] == ['ok', 'ok'] and r[4:6] == ['ok', 'ok'], r
    assert all(x in FEED_INTERRUPTED for x in r[2:4] + r[6:8]) and r[9] == 'ok', r
    assert r[8] in FEED_INTERRUPTED + ('unstable_baseline',), r          # 3rd no-drop: M4 curvature QC may reject it
    assert d[2].m4_ref == 1.0                                          # < 3 normal doses: reported volume
    assert d[7].m4_ref == pytest.approx(.2475 / .3, rel=.05)           # median of the 4 normal doses only
    assert all(not_in_d(e, x) for x in d[2:4] + d[6:8])
    assert all(x.measured_ml is not None for x in d if x.valid)       # valid: value kept; invalid: None, never 0
