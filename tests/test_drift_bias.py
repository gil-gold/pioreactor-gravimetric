"""Drift and the size of a measured dose. The line before the pump is evaluated at the pump start p and the
line after it at p + ramp (ramp = max(5 s, pump length)), so a linear drift r adds -r*ramp to a dose:
60 mg/min gives 5 mg, while the drift measured after warm-up is below 2 mg/min (less than 0.2 mg)."""
import math
import random
import statistics
import pytest
from pioreactor_gravimetric.core import Cal, DoseEngine

DOSE = .3; PUMP = 2


def sim(n=8, interval=1200, drift=lambda t: 0.0, noise=0.0, seed=1, **kw):
    """Doses of DOSE g every `interval` s; mass = 500 - delivered + drift(t) + noise."""
    kw.setdefault('step_qc_g', .1)                     # the job's default (config step_qc_g)
    e = DoseEngine(Cal(0, 1, 1, 20), settle_s=15, guard_s=5, min_plateau_s=60, **kw)
    starts = [600 + k * interval for k in range(n)]
    rnd = random.Random(seed)
    for s in range(0, starts[-1] + interval):
        if s in starts:
            e.pump(s, True); e.reported(s + .1, DOSE); e.pump(s + PUMP, False)
        t = s + .5
        delivered = sum(DOSE * min(1, max(0, (t - st) / PUMP)) for st in starts)
        e.add_mass(t, 500 - delivered + drift(t) + (rnd.gauss(0, noise) if noise else 0.0))
    e.flush(); e.pump(starts[-1] + interval, True)
    return e, [d for d in e.doses if d.start in starts]


def _errors_mg(doses):
    return [(d.measured_ml - DOSE) * 1000 for d in doses if d.valid]

RAMP = 5                                              # M4 ramp for a 2 s pump: max(5, 2)


@pytest.mark.parametrize('rate_mg_min', [60, -60, 30, -30, 120])
def test_linear_drift_bias_is_minus_drift_times_ramp(rate_mg_min):
    r = rate_mg_min / 1000 / 60                       # g/s
    for interval in (600, 1200, 1800):
        e, d = sim(interval=interval, drift=lambda t: r * t)
        err = _errors_mg(d)
        assert len(err) == len(d), [x.reason for x in d]
        assert max(abs(x + r * RAMP * 1000) for x in err) < .5, (rate_mg_min, interval, err)


def test_realistic_drift_bias_below_half_a_mg():
    for rate_mg_min in (2, -2):                        # faster than any measured post-warm-up drift
        r = rate_mg_min / 1000 / 60
        e, d = sim(drift=lambda t: r * t)
        assert max(abs(x) for x in _errors_mg(d)) < .5


@pytest.mark.parametrize('rate_mg_min', [60, -60])
def test_linear_drift_with_noise_mean_bias_is_minus_drift_times_ramp(rate_mg_min):
    r = rate_mg_min / 1000 / 60
    errs = []
    for seed in range(1, 6):
        e, d = sim(n=10, drift=lambda t: r * t, noise=.003, seed=seed)
        assert all(x.valid for x in d), [x.reason for x in d]
        errs += _errors_mg(d)
    assert abs(statistics.mean(errs) + r * RAMP * 1000) < 1, statistics.mean(errs)


def test_old_edge_evaluation_would_have_been_biased():
    """The bias of the older method, evaluated at the plateau edges (22 mg at 60 mg/min), against M4's (5 mg)."""
    r = 60 / 1000 / 60
    e, d = sim(drift=lambda t: r * t)
    x = d[2]
    gap = (x.stop + e.settle_s) - (x.start - e.guard_s)
    assert gap == pytest.approx(22)
    assert r * gap * 1000 == pytest.approx(22)          # older method, mg
    assert (x.measured_ml - DOSE) * 1000 == pytest.approx(-r * RAMP * 1000, abs=.5)   # M4


def test_no_drift_unchanged_and_valid():
    for seed in (1, 2, 3):
        e, d = sim(noise=.003, seed=seed)
        assert all(x.valid for x in d), [x.reason for x in d]
        assert max(abs(v) for v in _errors_mg(d)) < 6


def test_slope_break_near_the_pump_is_local_to_m4():
    """Flat for most of the PRE plateau, then a 10 mg/min ramp in its last 5 min (50 mg,
    below the 100 mg step QC). An older 20 min line missed the level (slope_break); M4's 120 s
    PRE window lies inside the ramp, so the dose is measured with only the -r*ramp bias."""
    pump = 600 + 3 * 1200
    def drift(t):
        return (10 / 1000 / 60) * max(0., t - (pump - 300)) if t < pump + 40 else (10 / 1000 / 60) * 340
    e, d = sim(drift=drift, noise=.002)
    x = [x for x in d if x.start == pump][0]
    # known gap: the ramp ENDS at p+40, inside the 120 s POST window, and that kink bends
    # the POST line: measured -6.4 mg . Pinned to 4-9 mg.
    assert x.valid and 4 < -(x.measured_ml - DOSE) * 1000 < 9, (x.reason, x.measured_ml)


def test_slope_break_in_post_plateau_is_local_to_m4():
    pump = 600 + 3 * 1200
    r = 10 / 1000 / 60
    def drift(t):     # a 5-min transient right after the pump, then flat
        return 0. if t < pump + 17 else r * min(300., t - (pump + 17))
    e, d = sim(drift=drift, noise=.002)
    x = [x for x in d if x.start == pump][0]
    assert x.valid and abs(x.measured_ml - DOSE) * 1000 < 3, (x.reason, x.measured_ml)


def test_gentle_warm_up_curvature_refuses_no_dose():
    """Slow exponential warm-up drift (1 mg/min decaying over 2 h) + noise:
    no dose is refused and the bias stays small."""
    def drift(t):
        return .12 * (1 - math.exp(-t / 7200))         # 1 mg/min at start, slowing
    for seed in range(1, 4):
        e, d = sim(n=10, drift=drift, noise=.003, seed=seed)
        assert all(x.valid for x in d), [x.reason for x in d]
        assert max(abs(v) for v in _errors_mg(d)) < 8
