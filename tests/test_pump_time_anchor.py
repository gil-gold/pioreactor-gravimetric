"""The step of a dose is located in the weight data, within [-60, +15] s of the pump time, so a pump message
that comes 25-30 s late still gives the right dose (it did on the real units). The published time stays the pump time."""
import random
import pytest
from pioreactor_gravimetric.core import Cal, DoseEngine

DOSE = .3; INTERVAL = 900; PUMP = 5


def sim(late=0., n=6, noise=.003, seed=2, sizes=None, dip=None, anchor=True, job_params=True, m4_anchor=True):
    """Doses of DOSE g at 900 s intervals; the engine is told about each `late` s after the step.
    dip = (offset_s, grams): a short noise dip that offset_s before each step (recovers in 4 s)."""
    kw = dict(step_qc_g=.1) if job_params else {}
    e = DoseEngine(Cal(0, 1, 1, 20), settle_s=15, min_plateau_s=60, **kw)
    e.min_signal_sd_g = 2e-4
    if not anchor: e.anchor_back_s = 0
    if not m4_anchor: e.m4_anchor_back_s = 0          # M4's own anchor
    rnd = random.Random(seed)
    steps = [900 + k * INTERVAL for k in range(n)]
    sizes = sizes or [DOSE] * n
    told = {int(s + late): (s, g) for s, g in zip(steps, sizes)}
    stop = {int(s + late + PUMP): 1 for s in steps}
    for sec in range(0, steps[-1] + INTERVAL):
        if sec in told: e.pump(sec, True); e.reported(sec + .1, .3)
        if sec in stop: e.pump(sec, False)
        t = sec + .5
        m = 500 - sum(g * min(1, max(0, (t - s) / PUMP)) for s, g in zip(steps, sizes))
        if dip:
            m -= sum(dip[1] for s in steps if 0 <= t - (s - dip[0]) < 4)
        e.add_mass(t, m + rnd.gauss(0, noise))
    e.flush(); e.pump(steps[-1] + INTERVAL, True)
    return e, steps, sizes


def told_doses(e, steps, late):
    by = {int(d.start): d for d in e.doses}
    return [by[int(s + late)] for s in steps]


def test_late_pump_time_is_anchored_to_the_step():
    e, steps, sizes = sim(late=25)
    ds = told_doses(e, steps, 25)
    for d, g in zip(ds[:-1], sizes):
        assert d.valid, d.reason
        assert d.measured_ml == pytest.approx(g, abs=.006)
        assert d.m4_shift_s == pytest.approx(-25, abs=5)


def test_without_anchoring_a_late_pump_time_rejects_every_dose():
    """Without the anchor the dose is wrong (guards the test above against a vacuous pass).
    M4 anchors in [-m4_anchor_back_s, +15] s; with no room back it refuses (no number)."""
    e, steps, _ = sim(late=25, anchor=False, m4_anchor=False)
    ds = told_doses(e, steps, 25)[:-1]
    assert not any(d.valid for d in ds) and all(d.measured_ml is None for d in ds), [d.reason for d in ds]


def test_right_pump_time_gives_a_small_shift_and_the_right_dose():
    e, steps, sizes = sim(late=0)
    for d in told_doses(e, steps, 0)[:-1]: assert d.valid and abs(d.m4_shift_s) <= 5 and d.measured_ml == pytest.approx(DOSE, abs=.006), (d.reason, d.m4_shift_s)


def test_published_dose_time_stays_the_pump_time():
    """start/stop are not moved: the published timestamp still joins Pioreactor's dosing_events"""
    e, steps, _ = sim(late=25)
    assert [int(d.start) for d in list(e.doses)[:len(steps)]] == [int(s + 25) for s in steps]


def test_no_step_keeps_the_pump_time_and_measures_about_zero():
    """a pump that delivered nothing (stall): no step is invented; ~0 is measured, never hidden"""
    e, steps, _ = sim(late=25, sizes=[DOSE, DOSE, 0., 0., DOSE, DOSE])
    ds = told_doses(e, steps, 25)
    for d in ds[2:4]:
        assert d.valid and d.reason in ('low_delivery', 'dose_not_delivered') and d.measured_ml == pytest.approx(0, abs=.01), (d.reason, d.measured_ml)


def test_an_earlier_noise_dip_is_not_taken_for_the_step():
    """a 4 s dip of 0.2 g, 20 s before each real step, does not move the step"""
    e, steps, _ = sim(late=0, dip=(20, .2))
    for d in told_doses(e, steps, 0)[:-1]:
        assert abs(d.m4_shift_s) <= 6 and (not d.valid or d.measured_ml == pytest.approx(DOSE, abs=.02)), (d.m4_shift_s, d.reason, d.measured_ml)


def test_late_rounds_dose_anchors_to_the_first_round():
    """26.x splits a dose into rounds; with a late time the anchor is the FIRST round"""
    e = DoseEngine(Cal(0, 1, 1, 20), settle_s=15, min_plateau_s=60, step_qc_g=.1); e.min_signal_sd_g = 2e-4
    rnd = random.Random(4); starts = [900, 1800, 2700, 3600]; late = 25
    rounds = [(s + k * 15, s + k * 15 + 2) for s in starts for k in range(3)]
    told = [(a + late, b + late) for a, b in rounds]
    for sec in range(0, 4500):
        for a, b in told:
            if sec == a: e.pump(a, True); e.reported(a + .1, .1)
            if sec == b: e.pump(b, False)
        t = sec + .5
        e.add_mass(t, 500 - sum(.1 * min(1, max(0, (t - a) / 2)) for a, b in rounds) + rnd.gauss(0, .003))
    e.flush(); e.pump(4500, True)
    d = [x for x in e.doses if x.start in [s + late for s in starts]]
    assert len(d) == 4
    for x in d[:3]:
        assert x.valid, x.reason
        assert x.measured_ml == pytest.approx(.3, abs=.008)
        assert x.m4_shift_s == pytest.approx(-late, abs=5)


def test_the_shift_is_in_the_dose_record_and_the_leader_ignores_it():
    import json
    import test_job_contract as jc
    from pioreactor_gravimetric import leader
    starts = [600 + 1200 * k for k in range(4)]
    job, clock, p, j = jc._job(publish_interval_s=300)
    fake = jc._FakeSerial(job, clock, jc._chemostat([s - 25 for s in starts]), starts[-1] + 1200, jc._sched(starts)); job.SerialJSON = fake; fake.j = j
    j._reader(); doses = jc._published(j, 'dose')
    assert len(doses) == 4 and all(d['valid'] and -35 <= d['step_shift_s'] <= -23 and d['measured_ml'] == pytest.approx(.3, abs=.003) for d in doses), doses
    a = json.dumps(doses[0]); b = json.dumps({k: v for k, v in doses[0].items() if k != 'step_shift_s'})
    assert leader.dose_parser('pioreactor/w1/exp1/gravimetric_feed/dose', a) == leader.dose_parser('pioreactor/w1/exp1/gravimetric_feed/dose', b)
