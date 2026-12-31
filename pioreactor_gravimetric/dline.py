"""The effective dilution rate D, computed from the stored doses.

One rule, used in two places that must agree (tests/test_dline.py compares them on random feeds):
- here, on the Worker: the number on the card;
- in additional_sql.sql, view gravimetric_d_points on the leader: the whole line on the chart, so a
  changed averaging window redraws the past as well.

The rule, at the end of every dosing cycle (a cycle = one media dose to the next):
1. take the cycles that ended in the last `window_h` hours, since the last change of the set D;
2. leave out invalid and interrupted doses with their time, and any pause (a cycle much longer than
   the usual one): what the feed was then is not known, and it is never counted as 0;
3. regression: the slope of cumulative measured mL against cumulative feeding time = mL/h;
   D = slope / culture volume;
4. show it only when at least half of the window was measured (and min_cycles doses), the newest
   good dose is recent, and the uncertainty is within the limit. Otherwise there is no number.
The uncertainty is one standard error of that slope from the scatter of the doses, widened for
correlated errors (lag 1) and for few doses (Student t / 1.96)."""
from __future__ import annotations
import math, statistics

PAUSE = 2.5            # x the median cycle: longer = the feed (or the measurement) was interrupted
MISSED = 1.5           # the same limit for a regular feed (chemostat): twice the cycle = a dose nobody saw
REGULAR = .8           # a feed is regular when this share of its cycles is within 10 % of the median
MIN_COVERAGE = .5      # of the window must be measured
MAX_CYCLE_CV = .25     # above it (turbidostat, manual doses) every dose in the window must be valid
RECENT_CYCLES = 3      # the newest valid dose is at most this many cycles old
TOL_H = 1 / 3600       # window edge, so that clock jitter does not move a cycle in or out
DELIVERY_MIN = 5       # good doses before the pump delivery is drawn (again)


def t_factor(df):
    """Student t(0.975, df) / 1.96 (Cornish-Fisher series; within 0.3 % for df >= 4)."""
    return (1.96 + 2.3724 / df + 2.8226 / df ** 2 + 2.556 / df ** 3) / 1.96


def usable(cycles):
    """(cycles without pauses, median cycle) from [(start_h, end_h, ml or None)] of one set D."""
    if not cycles: return [], None
    med = statistics.median(e - s for s, e, _ in cycles)
    share = sum(abs(e - s - med) < .1 * med for s, e, _ in cycles) / len(cycles)
    return [c for c in cycles if c[1] - c[0] <= (MISSED if share >= REGULAR else PAUSE) * med], med


def slope(ms, ts):
    """OLS slope of the cumulative mL against the cumulative hours, origin included."""
    x = y = 0.; xs = [0.]; ys = [0.]
    for m, t in zip(ms, ts): x += t; y += m; xs.append(x); ys.append(y)
    n = len(xs); mx = sum(xs) / n; my = sum(ys) / n
    return sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / sum((a - mx) ** 2 for a in xs)


def std_error(ms, ts):
    """Standard error (mL/h) of slope(); None with fewer than 3 doses."""
    n = len(ms)
    if n < 3: return None
    T = sum(ts); k = sum(ms) / T; e = [m - k * t for m, t in zip(ms, ts)]; ss = sum(x * x for x in e)
    if ss <= 0: return 0.
    r = sum(a * b for a, b in zip(e, e[1:])) / ss; r = min(.9, max(0., r + (1 + 4 * max(r, 0.)) / n))
    c2 = 6 * (n * n + 2 * n + 2) / (5 * n * (n + 1) * (n + 2)) / (T / n) ** 2      # sum of squared weights of the slope
    return math.sqrt(ss / (n - 1) * c2 * (1 + r) / (1 - r)) * t_factor(n - 1)


def at(cycles, end, window_h, min_cycles, max_pct):
    """D rate at time `end` (h). cycles: [(start_h, end_h, ml or None)] since the last set D change, in order.
    rate_ml_h and the uncertainty are always given when they can be computed; `status` says whether
    they may be shown ('ok')."""
    good, med = usable(cycles); good = [c for c in good if c[1] <= end + TOL_H]
    out = {'status': 'collecting', 'rate_ml_h': None, 'se_ml_h': None, 'uncertainty_pct': None, 'doses': 0, 'doses_total': 0,
           'hours': 0., 'hours_needed': None, 'window_h': window_h, 'mean_ml': None, 'sd_ml': None, 'cycle_h': med}
    if not good: return out
    w = max(window_h, (min_cycles + 1) * med); win = [c for c in good if c[1] >= end - w - TOL_H]
    used = [c for c in win if c[2] is not None]; ts = [c[1] - c[0] for c in used]; ms = [c[2] for c in used]
    out.update(window_h=w, hours_needed=MIN_COVERAGE * w, doses=len(used), doses_total=len(win), hours=sum(ts))
    if used:
        out['mean_ml'] = statistics.fmean(ms); out['rate_ml_h'] = slope(ms, ts)
        if len(ms) > 1: out['sd_ml'] = statistics.stdev(ms)
        out['se_ml_h'] = std_error(ms, ts)
        if out['se_ml_h'] is not None and out['rate_ml_h'] > 0: out['uncertainty_pct'] = 100 * out['se_ml_h'] / out['rate_ml_h']
    last = max((c[1] for c in used), default=None)
    if last is None or end - last > RECENT_CYCLES * med + TOL_H:
        if win and (used or len(win) >= RECENT_CYCLES): out['status'] = 'no_recent_good_dose'
        return out
    allt = [c[1] - c[0] for c in win]
    if len(allt) > 1 and statistics.pstdev(allt) / statistics.fmean(allt) > MAX_CYCLE_CV and len(used) < len(win): out['status'] = 'irregular'; return out
    if len(used) < min_cycles or out['hours'] < MIN_COVERAGE * w - TOL_H: return out
    if out['uncertainty_pct'] is None or out['uncertainty_pct'] > max_pct: out['status'] = 'uncertain'; return out
    out['status'] = 'ok'
    return out

def now(cycles, t, window_h, min_cycles, max_pct):
    """D for the card at time `t` (h): the value at the end of the last finished cycle, so the card and
    the end of the chart's line agree; hidden when no good dose has come for RECENT_CYCLES cycles."""
    if not cycles: return at([], t, window_h, min_cycles, max_pct)
    out = at(cycles, cycles[-1][1], window_h, min_cycles, max_pct); good = [c[1] for c in cycles if c[2] is not None]
    if out['cycle_h'] and good and t - good[-1] > (RECENT_CYCLES + 1) * out['cycle_h']: out['status'] = 'no_recent_good_dose'
    return out

def delivery(cycles, t, window_h, min_cycles, since):
    """1.3, the chart 'Pump delivery, % of set': (end_h, percent) at the end of the last finished cycle, or None.
    100 x the mean measured dose / the mean set dose, of the doses behind D in the averaging window: the 'mean dose, set'
    of the card. One difference: it starts again after a bottle change and after line filling, so that one bottle is not
    averaged with the next. The same rule is in additional_sql.sql, view gravimetric_pump_delivery (tests/test_delivery.py
    compares them). cycles: [(start_h, end_h, (ml, set_ml) or None)]; since: only doses from this time on count."""
    good, med = usable(cycles)
    if not good: return None
    end = cycles[-1][1]; w = max(window_h, (min_cycles + 1) * med)
    used = [c for c in good if c[2] is not None and c[1] >= end - w - TOL_H and c[0] >= since]
    if len(used) < DELIVERY_MIN or end - used[-1][1] > RECENT_CYCLES * med + TOL_H or t - used[-1][1] > (RECENT_CYCLES + 1) * med: return None
    return end, 100 * sum(c[2][0] for c in used) / sum(c[2][1] for c in used)
