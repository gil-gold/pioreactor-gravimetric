"""Bottle swaps, spikes, steps, rounds and a wandering baseline, on synthetic weight data. Tests named
test_known_gap_* pin a documented weakness (so a change is noticed); they are no claims of correctness."""
import random
import pytest
from pioreactor_gravimetric.core import Cal, DoseEngine

DOSE = .3; INTERVAL = 600; PUMP = 2


def sim(n=6, disturb=lambda t: 0.0, actions=(), noise=.003, seed=1, **kw):
    e = DoseEngine(Cal(0, 1, 1, 20), settle_s=15, min_plateau_s=60, **kw)
    starts = [600 + k * INTERVAL for k in range(n)]
    acts = dict(actions); rnd = random.Random(seed)
    for s in range(0, starts[-1] + INTERVAL):
        if s in acts: acts[s](e)
        if s in starts:
            e.pump(s, True); e.reported(s + .1, DOSE); e.pump(s + PUMP, False)
        t = s + .5
        delivered = sum(DOSE * min(1, max(0, (t - st) / PUMP)) for st in starts)
        e.add_mass(t, 500 - delivered + disturb(t) + rnd.gauss(0, noise))
    e.flush(); e.pump(starts[-1] + INTERVAL, True)
    return e, [d for d in e.doses if d.start in starts]


def err(d): return d.measured_ml - DOSE


def assert_no_valid_wrong(doses, tol=.01):
    for d in doses:
        if d.valid: assert abs(err(d)) < tol, (d.start, err(d))
        else: assert d.measured_ml is None, (d.start, d.reason)   # invalid never a number (never 0)


def swap(ts, dM=162.0, creep=None):
    def f(t):
        if ts - 60 <= t < ts: return -150.0
        if t >= ts: return dM + (creep(t - ts) if creep else 0.0)
        return 0.0
    return f


def test_first_dose_after_reservoir_replacement_is_not_lost_to_its_own_change_point():
    # swap mid-plateau after dose 1; button pressed 120 s after the new bottle; no hold
    ts = 1200 + 300
    e, d = sim(n=7, disturb=swap(ts), actions=[(ts + 120, lambda e: e.reservoir_replaced(ts + 120))])
    # dose 1 is measured by M4 ~3 min after its pump, before the lift (240 s after it)
    assert d[0].valid and d[1].valid and abs(err(d[1])) < .01, (d[1].reason, d[1].measured_ml)
    assert d[2].valid, d[2].reason          # an older version rejected it as mechanical_disturbance
    assert_no_valid_wrong(d)


def test_known_gap_creep_after_a_new_bottle_biases_the_first_doses_by_a_few_mg():
    """The creep of the scale after a load change (log model fitted to a real recording, x3) is a slope during
    the 5 s ramp: 5-8 mg in the first cycles of a 486 g bottle, less than 3 % of a 0.3 g dose."""
    import math
    ts = 1200 + 300; creep = lambda tau: -3 * 1.41 * math.log1p(tau / 3106)
    e, d = sim(n=8, disturb=swap(ts, 486, creep), actions=[(ts + 120, lambda e: e.reservoir_replaced(ts + 120))])
    assert d[2].valid and .003 < abs(err(d[2])) < .010, err(d[2])
    assert all(abs(err(x)) < .010 for x in d if x.valid)


def test_swap_without_button_is_caught_by_step_detector():
    # review 3 (m9): the swap is detected as a new reservoir (+12 g against the old
    # bottle) and starts the same settling as the button
    ts = 1200 + 300
    e, d = sim(n=7, disturb=swap(ts))
    assert d[1].valid                             # measured before the lift
    assert all(x.valid for x in d[2:7])           # the segment restarts at the swap: the next dose is clean
    assert [a['kind'] for a in e.auto_reservoir] == ['refill']
    assert e.auto_reservoir[0]['new_level_g'] - e.auto_reservoir[0]['previous_level_g'] == pytest.approx(162, abs=.5)
    assert_no_valid_wrong(d)


def test_bottle_lifted_and_put_back_is_settling_not_a_new_reservoir():
    ts = 1200 + 300
    e, d = sim(n=7, disturb=swap(ts, dM=0.0))
    assert [a['kind'] for a in e.auto_reservoir] == ['lift']
    assert_no_valid_wrong(d)


def test_button_pressed_before_lifting_still_rejects_the_lift():
    ts = 1200 + 300
    e, d = sim(n=8, disturb=swap(ts), actions=[(ts - 90, lambda e: e.reservoir_replaced(ts - 90))])
    assert d[1].valid and abs(err(d[1])) < .01                    # M4 was final before the press
    assert d[3].valid                                     # d[2] may be valid now: its plateau starts after the swap
    assert [a['kind'] for a in e.auto_reservoir] == ['after_reset']        # not counted twice
    assert_no_valid_wrong(d)


def test_short_spikes_up_to_4s_are_filtered():
    for dur, amp in ((1, 50.0), (3, 50.0), (4, 5.0)):
        e, d = sim(disturb=lambda t, dur=dur, amp=amp: amp if any(s + 300 <= t < s + 300 + dur for s in range(600, 4200, 600)) else 0.0)
        assert all(x.valid for x in d), (dur, [x.reason for x in d])
        assert_no_valid_wrong(d, .005)


def test_excursion_inside_an_m4_window_invalidates_that_dose_only():
    # M4 uses ~2.5 min on each side of the pump; an excursion there (pre: 1100, post:
    # 1260) invalidates that dose, one between the windows (1500) changes nothing
    for a in (1100, 1260):
        e, d = sim(disturb=lambda t, a=a: 5.0 if a <= t < a + 10 else 0.0)
        assert not d[1].valid and d[1].reason == 'window_step', (a, d[1].reason)
        assert all(x.valid for i, x in enumerate(d) if i != 1)
        assert_no_valid_wrong(d)
    e, d = sim(disturb=lambda t: 5.0 if 1500 <= t < 1510 else 0.0)
    assert all(x.valid for x in d)
    assert_no_valid_wrong(d)


def test_persistent_step_above_threshold_invalidates():
    e, d = sim(disturb=lambda t: .5 if t >= 1260 else 0.0)            # inside dose 1's post window
    assert not d[1].valid and all(x.valid for i, x in enumerate(d) if i != 1), [x.reason for x in d]
    assert_no_valid_wrong(d)
    e, d = sim(disturb=lambda t: .5 if t >= 1500 else 0.0)            # between windows: both levels are local
    assert all(x.valid for x in d), [x.reason for x in d]
    assert_no_valid_wrong(d, .005)


def test_sub_threshold_step_is_caught_by_plateau_step_qc():
    """a 0.05-0.14 g step (< disturbance_step_g 0.15) was accepted by an older version
    (replay: valid doses up to 136 mg wrong). Now both doses sharing the plateau are
    invalid (plateau_step, or too_many_outliers when the step is far above the noise)
    and carry no number; the others stay valid."""
    # the step inside an M4 window (post 1280, pre 1100) is fitted explicitly (line +
    # level shift, _m4_step_test); before it, 0.04-0.14 g steps gave valid doses 19-65 mg off
    for te in (1280, 1100):
        for size in (.04, .05, .10, .14, -.07):
            e, d = sim(disturb=lambda t, s=size, te=te: s if t >= te else 0.0)
            assert not d[1].valid and d[1].reason == 'window_step', (te, size, [x.reason for x in d])
            assert all(x.valid for i, x in enumerate(d) if i != 1), (te, size)
            assert_no_valid_wrong(d)


def test_step_close_to_the_pump_edge_is_caught():
    """Steps 9-25 s before the next pump (end of a PRE plateau, no room for a full window;
    guard_s=5 so 4+ shifted points of the last 6) and 3-10 s after a POST plateau starts.
    Steps closer than ~8 s to the pump start are in the same class as a step during the
    pump (see test_known_gap_step_during_pump...)."""
    # the M4 pre window ends 15 s before the pump, the post window starts 20 s after
    # it; a step inside the windows' edges is caught (the 15 s gaps: test_known_gap_step_in_m4_gap)
    for te in (1200 - 25, 1200 - 50, 600 + 2 + 15 + 3, 600 + 2 + 15 + 10, 640):
        e, d = sim(disturb=lambda t, te=te: .08 if t >= te else 0.0)
        assert not d[1].valid or abs(err(d[1])) < .02, (te, d[1].reason, d[1].measured_ml)
        assert not d[0].valid or abs(err(d[0])) < .02, (te, d[0].reason, d[0].measured_ml)
        assert_no_valid_wrong(d, .02)


def test_step_qc_keeps_clean_doses_and_slow_drift():
    # 2 mg/min drift (much faster than the real night) and noise 3 mg: nothing flagged
    e, d = sim(disturb=lambda t: -2e-3 * t / 60)
    assert all(x.valid for x in d), [x.reason for x in d]
    assert_no_valid_wrong(d, .005)


def test_step_qc_can_be_disabled():
    e, d = sim(disturb=lambda t: .10 if t >= 1500 else 0.0, step_qc_g=0)
    assert d[1].valid and d[2].valid


def test_known_gap_step_in_m4_gap():
    """a step in the 15 s before the pump (or the 15 s after it) is between M4's
    windows and adds to the dose, like a step during the pump. Same class as the next test."""
    for te in (1200 - 12, 1200 - 9):
        e, d = sim(disturb=lambda t, te=te: .08 if t >= te else 0.0)
        assert d[1].valid and err(d[1]) == pytest.approx(-.08, abs=.005)


def test_known_gap_step_during_pump_is_indistinguishable_from_delivery():
    """A 0.05 g tubing/force step at pump time adds directly to the dose. Unobservable by
    design; must be bounded physically."""
    e, d = sim(disturb=lambda t: -.05 * min(1, max(0, (t - 1200) / PUMP)))
    assert d[1].valid and err(d[1]) == pytest.approx(.05, abs=.005)


def test_a_refused_dose_makes_no_zero_in_d():
    e, d = sim(n=8, disturb=lambda t: 5.0 if 1260 <= t < 1270 else 0.0, window_hours=1.5)
    assert [m for _, _, m in e.cycles()].count(None) == 1 and all(m is None or m > .28 for _, _, m in e.cycles())
    s = e.summary(600 + 8 * INTERVAL - 1); assert s['status'] == 'ok' and s['effective_d_h'] == pytest.approx(DOSE * 6 / 20, rel=.02)
    s = sim(n=2, window_hours=.5, min_events=2)[0].summary(1900); assert s['status'] != 'ok' and s['effective_d_h'] is None


def test_refill_that_starts_while_the_pump_runs_is_still_detected():
    """Found with the UI mockup run: the step detector was muted during pumping."""
    def refill_at_pump(t): return 150.0 if t >= 1800 else 0.0          # 1800 = a pump start
    e, d = sim(n=8, disturb=refill_at_pump)
    assert [a['kind'] for a in e.auto_reservoir] == ['refill']
    assert not d[2].valid                                                # the dose during the refill
    assert all(x.valid for x in d[3:8])
    assert_no_valid_wrong(d)


def test_bottle_change_before_the_dose_was_measured_abandons_it():
    e, d = sim(n=7, actions=[(1260, lambda e: e.reservoir_replaced(1260))])
    assert d[1].reason == 'reservoir_replaced_before_finalize' and not d[1].valid and d[1].measured_ml is None and d[2].valid


def test_missing_culture_volume_gives_none_not_zero():
    e, d = sim(n=8, window_hours=.5, min_events=2); e.cal.culture_volume_ml = 0
    s = e.summary(600 + 7 * INTERVAL + 1); assert s['status'] == 'no_culture_volume' and s['effective_d_h'] is None


def test_a_wandering_baseline_refuses_the_dose():
    """60 mg with a 5 min period (a busy desk): not a straight line over 2 minutes, the dose could be 100 mg off."""
    import math
    e, d = sim(n=4, disturb=lambda t: .06 * math.sin(2 * math.pi * t / 300))
    assert all(not x.valid and x.reason == 'unstable_baseline' and x.measured_ml is None for x in d[:3]), [x.reason for x in d]


def test_subdose_rounds_are_one_dose():
    """26.x chemostat: dose split into rounds (add_media, 5 s pause, waste x2, next round)."""
    e = DoseEngine(Cal(0, 1, 1, 20), settle_s=15, min_plateau_s=60)
    rnd = random.Random(3); starts = [600, 1200, 1800, 2400]
    runs = [(s + k * 15, s + k * 15 + 2) for s in starts for k in range(3)]   # 3 rounds of 0.1 g, 15 s apart
    for sec in range(0, 3000):
        for a, b in runs:
            if sec == a: e.pump(a, True); e.reported(a + .1, .1)
            if sec == b: e.pump(b, False)
        t = sec + .5
        m = 500 - sum(.1 * min(1, max(0, (t - a) / 2)) for a, b in runs)
        e.add_mass(t, m + rnd.gauss(0, .003))
    e.flush(); e.pump(3000, True)
    d = [x for x in e.doses if x.start in starts]
    assert len(d) == 4 and all(getattr(x, 'rounds', 1) == 3 for x in d)
    for x in d[:3]:
        assert x.valid, x.reason
        assert x.measured_ml == pytest.approx(.3, abs=.006)
        assert x.reported_ml == pytest.approx(.3)
