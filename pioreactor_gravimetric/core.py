"""The scale's own part of the plugin: from grams over time to one measured dose per pump run.

Method (M4): the step of a dose is found in the data around the pump start; a straight line is
fitted to the 120 s before it and to the 120 s after it (15 s are left out on each side), and the
dose is the difference of the two lines at the step. A dose is refused - never set to 0 - when
something else happened in those windows (a knock, a bottle change, a bent baseline, missing data).
The dilution rate itself is computed from the doses in dline.py."""
from __future__ import annotations
from dataclasses import dataclass
from collections import deque
import math, statistics
from . import dline

@dataclass
class Cal:
    zero_counts: float
    counts_per_g: float
    density_g_ml: float
    culture_volume_ml: float
    def grams(self, raw):
        return (raw-self.zero_counts)/self.counts_per_g

@dataclass
class Dose:
    start: float
    stop: float|None=None
    measured_ml: float|None=None
    # None = Pioreactor published no add_media report for this dose (never 0)
    reported_ml: float|None=None
    valid: bool=False
    reason: str='pending'
    noise_g: float|None=None
    cycle_end: float|None=None
    pre_duration_s: float|None=None
    post_duration_s: float|None=None
    pre_slope_g_s: float|None=None
    post_slope_g_s: float|None=None
    rejected_fraction: float|None=None
    pre_n: int|None=None
    post_n: int|None=None
    # a pump run that is not a culture dose (pump calibration)
    excluded: str|None=None
    # raw step (g) and its position in the data; kept for replays even when the dose is refused
    m4_g: float|None=None
    m4_step_t: float|None=None
    m4_ref: float|None=None         # reference measured/reported ratio of the low_delivery test
    m4_shift_s: float|None=None
    m4_window_step_g: float|None=None
    m4_curvature_g: float|None=None

# Doses that keep their measured value but are not culture doses for D: the feed was interrupted
# (low_delivery, dose_not_delivered), or the line was filling after a bottle change (line_filling).
FEED_INTERRUPTED=('low_delivery','dose_not_delivered')
NOT_FOR_D=FEED_INTERRUPTED+('line_filling',)


class DoseEngine:
    """Turns mass samples and pump times into measured doses.

    Samples may arrive at ~10 Hz; they are reduced to one median per second. A dose is measured
    ~3 min after its pump run, or at the next pump start if that comes first."""
    def __init__(self, cal, settle_s=15., guard_s=5., min_plateau_s=60.,
                 window_hours=12., min_events=5, max_uncertainty_pct=10., outlier_sigma=6.,
                 outlier_floor_g=.03, min_inlier_fraction=.70,
                 max_fit_residual_sd_g=.06, disturbance_step_g=.15,
                 persistent_step_points=5, history_hours=6.,
                 step_qc_g=.03, step_qc_window_s=60., step_qc_min_points=20,
                 step_qc_edge_points=6, step_qc_sigma=6.):
        self.cal=cal
        self.settle_s=float(settle_s); self.guard_s=float(guard_s)
        self.min_plateau_s=float(min_plateau_s)
        self.window_hours=float(window_hours); self.min_events=int(min_events); self.max_uncertainty_pct=float(max_uncertainty_pct)
        self.outlier_sigma=float(outlier_sigma); self.outlier_floor_g=float(outlier_floor_g)
        self.min_inlier_fraction=float(min_inlier_fraction)
        self.max_fit_residual_sd_g=float(max_fit_residual_sd_g)
        self.min_signal_sd_g=0.            # the job sets 2e-4 g (0.2 mg; measured 1 Hz noise: a few mg in a quiet place, ~40 mg on a busy desk)
        self.disturbance_step_g=float(disturbance_step_g)
        self.persistent_step_points=int(persistent_step_points)
        self.history_s=max(float(history_hours)*3600, self.window_hours*3600+3600)
        self.samples=deque()  # 1 Hz median points: (t, mass_g)
        self.doses=deque(maxlen=5000); self.active=None
        self.segment_start=None; self.change_points=deque(maxlen=100)
        self._bucket_sec=None; self._bucket=[]
        self._recent=deque(maxlen=60)
        self._step_candidate=None
        self.disturbance_count=0
        self._disturbance_ignore_until=-1e18
        self._pending_reports=[]
        self._last_reservoir_t=None    # last bottle change (detected or by the button)
        self.new_bottle_t=None         # the same without a bottle that was only lifted: the pump delivery starts again
        # step QC next to the pump, see _plateau_step
        self.step_qc_g=float(step_qc_g); self.step_qc_window_s=float(step_qc_window_s)
        self.step_qc_min_points=int(step_qc_min_points)
        self.step_qc_edge_points=int(step_qc_edge_points)
        self.step_qc_sigma=float(step_qc_sigma)
        self.rate_change_t=None    # the dosing set point changed at this time: D starts again
        # a bottle swapped or refilled without pressing the button is detected
        # from a persistent step of >= refill_step_g; events wait in auto_reservoir
        self.refill_step_g=20.;self.auto_reservoir=[];self._lift_from=None
        self._due=[]
        # first round of a dose split into rounds, see _find_step
        self.anchor_back_s=60.;self.anchor_fwd_s=15.;self.anchor_h_s=10;self.anchor_min_drop_g=.05;self.anchor_mad_k=3.5
        # M4: the step is
        # located in the data around the pump start (steepest m4_anchor_h_s drop, 5 s
        # median-smoothed, within [-m4_anchor_back_s, +m4_anchor_fwd_s]); a straight line
        # on the m4_w_s ending m4_gap_s before the step and a line on the m4_w_s starting
        # m4_gap_s after step + ramp, each evaluated at its edge; dose = before - after.
        # QC: another step inside the M4 windows -> invalid (window_step); fewer than
        # m4_min_frac of the 1 Hz points in a window -> invalid (insufficient_window);
        # a step below not_delivered_g is kept as measured and flagged dose_not_delivered
        # (a stalled pump stays in D as ~0, it is never hidden or set to 0).
        self.m4_w_s=120;self.m4_gap_s=15;self.m4_ramp_s=5;self.m4_min_frac=.8
        self.m4_anchor_back_s=60;self.m4_anchor_fwd_s=15;self.m4_anchor_h_s=10
        # low_delivery: a dose whose M4 / pump-reported volume is below
        # low_delivery_frac x the median of the same ratio over the last low_delivery_n normal
        # ('ok') doses (at least low_delivery_min; before that the reference ratio is 1 = the
        # reported volume) is low_delivery: value kept, left out of D (feed interrupted: line
        # refilling after a bottle change, clog, stall). Without a report the M4 itself is used.
        # Recordings: steady doses are >= 84 % of the median, weak ones below 60 %. 0 switches it off.
        self.low_delivery_frac=.6;self.low_delivery_n=5;self.low_delivery_min=3
        self.line_fill_s=12*3600.
        self.not_delivered_g=.1;self.m4_step_qc_g=.03;self.m4_curv_g=.01;self.m4_curv_sigma=6.

    def add_mass(self,t,mass):
        sec=int(t)
        if self._bucket_sec is None:
            self._bucket_sec=sec
        if sec!=self._bucket_sec:
            # the bucket is taken before _add_1hz (which may measure a dose -> flush)
            b,bs=self._bucket,self._bucket_sec
            self._bucket_sec=sec; self._bucket=[]
            if b:self._add_1hz(float(bs)+0.5, statistics.median(b))
        self._bucket.append(float(mass))

    def flush(self):
        if self._bucket:
            b=self._bucket;self._bucket=[]
            self._add_1hz(float(self._bucket_sec)+0.5, statistics.median(b))

    def _add_1hz(self,t,mass):
        if self.segment_start is None:self.segment_start=t
        self.samples.append((t,mass))
        cutoff=t-self.history_s
        while self.samples and self.samples[0][0]<cutoff:self.samples.popleft()
        self._detect_persistent_step(t,mass)
        self._recent.append((t,mass))
        if not self.defer_finalize:self.measure_early(t)

    def _detect_persistent_step(self,t,mass):
        if len(self._recent)<15:return
        baseline=statistics.median(v for _,v in list(self._recent)[-15:])
        delta=mass-baseline
        # during a pump run (and its settling) only a reservoir-sized step is looked
        # for: a pump moves ~0.3 g, a refill/swap >= refill_step_g (found in the mockup
        # run: a refill that started while the pump ran was never detected)
        if (self.active is not None or t<self._disturbance_ignore_until) and abs(delta)<self.refill_step_g:return
        if abs(delta)<=self.disturbance_step_g:
            self._step_candidate=None;return
        sign=1 if delta>0 else -1
        if self._step_candidate is None or self._step_candidate['sign']!=sign:
            self._step_candidate={'t':t,'sign':sign,'n':1,'baseline':baseline}
        else:
            self._step_candidate['n']+=1
        if self._step_candidate['n']>=self.persistent_step_points:
            cp=self._step_candidate['t']; self.change_points.append(cp); self.disturbance_count+=1
            base=self._step_candidate['baseline'];self._step_candidate=None
            if abs(delta)>=self.refill_step_g:
                if sign<0:
                    self._lift_from=base                # bottle taken off: remember its level
                else:
                    ref=self._lift_from if self._lift_from is not None else base
                    kind='refill' if mass-ref>=self.refill_step_g else 'lift'   # same bottle back = lift
                    # the operator pressed 'reservoir replaced' just before swapping: the
                    # swap is that same replacement (settling restarts, no second count)
                    if self._last_reservoir_t is not None and 0<=cp-self._last_reservoir_t<=600:kind='after_reset'
                    self._lift_from=None
                    self.auto_reservoir.append({'t':cp,'kind':kind,'previous_level_g':ref,'new_level_g':mass})
                    self.reservoir_replaced(cp,kind!='lift')   # pending doses abandoned, creep settling starts

    # Pioreactor 26.x splits one dose into rounds of max_subdose mL
    # (add_media, pause 5 s, remove_waste x2, next round). Pump runs whose start
    # is within pump_merge_s of the previous run's stop are one dose: they share
    # no quiet plateau, so treating them separately invalidated every round.
    # Between rounds: 5 s pause + waste (1x + multiplier x) runs, ~10-20 s.
    pump_merge_s=30.

    # The job sets defer_finalize=True so that pump() - called on the
    # MQTT thread - only records times; the (tens to hundreds of ms) fit runs later on
    # the reader thread in finalize_due(). Direct use (tests, replay) finalizes inline.
    defer_finalize=False

    def finalize_due(self):
        due=getattr(self,'_due',None)
        if self.samples:self.measure_early(self.samples[-1][0])
        if not due:return 0
        n=0
        while due:
            d=due.pop(0);self.flush();self._measure(d,d.cycle_end);n+=1
        return n

    def pump(self,t,on):
        if not hasattr(self,'_due'):self._due=[]
        if on and self.active is None and self.doses and self.doses[-1].stop is not None \
                and self.doses[-1].cycle_end is None and self.doses[-1].reason=='pending' \
                and t-self.doses[-1].stop<=self.pump_merge_s:
            d=self.doses[-1];d.rounds=getattr(d,'rounds',1)+1
            self.active=d;d.stop=None
            self._attach_pending_reports(d)
            return
        if on and self.active is None:
            # The next pump start closes the previous cycle and supplies the end
            # of its post-dose quiet plateau.
            if self.doses and self.doses[-1].cycle_end is None:
                self.doses[-1].cycle_end=t
                if self.defer_finalize:self._due.append(self.doses[-1])   # finalized by finalize_due()
                else:self._measure(self.doses[-1], t)
            self.active=Dose(t); self.doses.append(self.active)
            self._attach_pending_reports(self.active)
        elif not on and self.active is not None:
            self.active.stop=t; self.active=None
            self._disturbance_ignore_until=t+self.settle_s+5

    # A dosing_events message may arrive shortly BEFORE the PWM-on
    # message (Pioreactor publishes the dosing event around pump start; order is
    # not guaranteed over MQTT). Match by time window in both directions and
    # hold an early report until the pump start arrives.
    report_match_s=15.

    def reported(self,t,ml):
        best=None
        for d in reversed(self.doses):
            lo=d.start-self.report_match_s
            hi=(d.stop if d.stop is not None else t)+self.report_match_s
            if lo<=t<=hi:
                if best is None or abs(d.start-t)<abs(best.start-t):best=d
            if d.start<t-3600:break
        if best is not None:
            best.reported_ml=(best.reported_ml or 0.)+ml;return True
        self._pending_reports.append((t,ml))
        self._pending_reports=[(a,b) for a,b in self._pending_reports if a>=t-self.report_match_s]
        return False

    def _attach_pending_reports(self,d):
        keep=[]
        for a,ml in self._pending_reports:
            if abs(a-d.start)<=self.report_match_s:d.reported_ml=(d.reported_ml or 0.)+ml
            else:keep.append((a,ml))
        self._pending_reports=keep

    def exclude_run(self,t,reason='pump_calibration'):
        """The media pump run active at t (or started within the
        last pump_merge_s) is not a culture dose - e.g. a pump calibration into a
        beaker. It is kept for the record (valid False, reason) but left out of D,
        and the culture cycle around it runs from one culture dose to the next."""
        d=self.active
        if d is None:
            d=next((x for x in reversed(self.doses) if t-x.start<=self.pump_merge_s),None)
        if d is None:return False
        d.excluded=reason;d.valid=False;d.reason=reason;d.measured_ml=None
        return True

    def _culture_cycles(self):
        """{dose: cycle end} for finalized culture doses; a cycle ends at the start
        of the next CULTURE dose (excluded runs in between do not end it)."""
        out={};ds=self.doses
        for i,d in enumerate(ds):
            if d.excluded or d.reason=='pending' or d.cycle_end is None:continue
            end=d.cycle_end;j=i+1
            while end is not None and j<len(ds) and ds[j].excluded:
                end=ds[j].cycle_end;j+=1          # extend over the excluded run(s)
            if end is not None:out[id(d)]=(d,end)
        return out

    def rate_changed(self,t):
        """Iteration 4: the dosing set point (exchange volume / interval) changed at t.
        D windows start again from t: a cycle that started before t belongs to the
        old rate and is never averaged with the new one."""
        self.rate_change_t=t

    def reservoir_replaced(self,t,new_bottle=True):
        abandoned=0
        if new_bottle:self.new_bottle_t=t
        if self.active is not None:
            self.active.stop=t;self.active.valid=False
            self.active.reason='reservoir_replaced_during_pump'
            self.active=None;abandoned+=1
        for d in self.doses:
            if d.reason=='pending':
                d.valid=False;d.reason='reservoir_replaced_before_finalize';abandoned+=1
        self.change_points.append(t);self.segment_start=t
        self._recent.clear();self._step_candidate=None
        self._last_reservoir_t=t
        return abandoned

    def _points(self,a,b):
        return [(t,v) for t,v in self.samples if a<=t<=b]

    @staticmethod
    def _ols(points):
        mt=statistics.mean(t for t,_ in points); my=statistics.mean(v for _,v in points)
        den=sum((t-mt)**2 for t,_ in points)
        slope=0. if den==0 else sum((t-mt)*(v-my) for t,v in points)/den
        intercept=my-slope*mt
        return intercept,slope

    def _robust_fit(self,a,b):
        pts=self._points(a,b)
        if b-a<self.min_plateau_s or len(pts)<max(20,int(self.min_plateau_s*.5)):
            raise ValueError('insufficient_plateau')
        vals=[v for _,v in pts]; med=statistics.median(vals)
        mad=statistics.median(abs(v-med) for v in vals)
        robust_sigma=1.4826*mad
        limit=max(self.outlier_floor_g,self.outlier_sigma*robust_sigma)
        kept=[p for p in pts if abs(p[1]-med)<=limit]
        if len(kept)<20 or len(kept)/len(pts)<self.min_inlier_fraction:
            raise ValueError('too_many_outliers')
        # First fit, then one residual-based robust rejection pass. This handles
        # slow drift while rejecting short shelf/table shocks.
        a0,b0=self._ols(kept)
        residuals=[v-(a0+b0*t) for t,v in kept]
        rmed=statistics.median(residuals)
        rmad=statistics.median(abs(r-rmed) for r in residuals)
        rsigma=1.4826*rmad
        rlimit=max(self.outlier_floor_g,self.outlier_sigma*rsigma)
        kept2=[p for p,r in zip(kept,residuals) if abs(r-rmed)<=rlimit]
        if len(kept2)<20 or len(kept2)/len(pts)<self.min_inlier_fraction:
            raise ValueError('too_many_outliers')
        intercept,slope=self._ols(kept2)
        resid=[v-(intercept+slope*t) for t,v in kept2]
        sd=statistics.stdev(resid) if len(resid)>1 else 0.
        if sd>self.max_fit_residual_sd_g:raise ValueError('noisy_plateau')
        # a live load cell never reads the same value for a
        # minute; a flat line is a frozen HX711 or a broken wire, not 'no change'
        if sd<self.min_signal_sd_g:raise ValueError('flat_signal')
        rejected=1-len(kept2)/len(pts)
        return {'intercept':intercept,'slope':slope,'residual_sd':sd,
                'rejected_fraction':rejected,'n':len(kept2),'duration_s':b-a}

    @staticmethod
    def _predict(fit,t):return fit['intercept']+fit['slope']*t

    def _plateau_step(self,a,b,fit,edge):
        """Largest persistent level shift inside a plateau, or None.

        Residuals of ALL points (outliers included) from the robust line are
        scanned with two adjacent windows of up to step_qc_window_s; a shift is
        median(right)-median(left). Medians ignore short spikes (they stay the
        job of the outlier filter). The edge used for the dose (end of PRE,
        start of POST) gets a separate check of its last/first
        step_qc_edge_points against the line, because a step a few seconds
        from the pump has no room for a full window and would otherwise be
        rejected as outliers and silently ignored. Threshold:
        max(step_qc_g, step_qc_sigma * SE), SE from the plateau residual SD.
        """
        if self.step_qc_g<=0:return None
        pts=self._points(a,b)
        r=[v-self._predict(fit,t) for t,v in pts]
        n=len(r); sd=fit['residual_sd']
        W=max(self.step_qc_min_points,int(self.step_qc_window_s))
        m=self.step_qc_min_points
        def thr(nl,nr):
            return max(self.step_qc_g,self.step_qc_sigma*1.2533*sd*math.sqrt(1/nl+1/nr))
        worst=None
        for i in range(m,n-m+1,max(1,m//4)):
            left=r[max(0,i-W):i]; right=r[i:i+W]
            delta=statistics.median(right)-statistics.median(left)
            if abs(delta)>thr(len(left),len(right)) and (worst is None or abs(delta)>abs(worst)):
                worst=delta
        E=self.step_qc_edge_points
        if n>=E+m:
            seg=r[-E:] if edge=='end' else r[:E]
            off=statistics.median(seg)
            lim=max(self.step_qc_g,self.step_qc_sigma*1.2533*sd/math.sqrt(E))
            if abs(off)>lim and (worst is None or abs(off)>abs(worst)):
                worst=off
        return worst

    def _crosses_change_point(self,a,b,ignore=None):
        # strict lower bound: a change point exactly at the start of a segment is not inside it.
        # `ignore` = (lo, hi) of the dose's own anchored step; a change point there
        # is the dose itself, seen by the detector because the pump time came late.
        return any(a<cp<=b and not (ignore and ignore[0]<=cp<=ignore[1]) for cp in self.change_points)

    def _find_step(self,t,until=None):
        """Start time of the dose step near pump time t, or None. Uses the 1 Hz
        points in [t-anchor_back_s, t+anchor_fwd_s] (+ the drop length), up to `until`
        (data not yet received is not looked at)."""
        if self.anchor_back_s<=0:return None
        H=int(self.anchor_h_s)
        hi=t+self.anchor_fwd_s+H+3
        if until is not None:hi=min(hi,until)
        pts=self._points(t-self.anchor_back_s-3,hi)
        if len(pts)<H+6:return None
        ts=[p[0] for p in pts];vs=[p[1] for p in pts]
        sm=[statistics.median(vs[max(0,i-2):i+3]) for i in range(len(vs))]
        cand=[]
        for i in range(len(sm)-H):
            if not (t-self.anchor_back_s<=ts[i]<=t+self.anchor_fwd_s):continue
            if ts[i+H]-ts[i]>H+2:continue              # a gap in the data: not a 10 s drop
            cand.append((sm[i+H]-sm[i],i))
        if not cand:return None
        low=min(c[0] for c in cand)
        # a step must stand out of the window's own 10 s changes (robust: the step itself
        # is a minority of the windows), so that noise on a busy bench is not taken for one
        dds=[c[0] for c in cand];med=statistics.median(dds)
        mad=statistics.median(abs(x-med) for x in dds)
        if low>-max(self.anchor_min_drop_g,self.anchor_mad_k*1.4826*mad):return None
        # the FIRST window with >= 80 % of the steepest drop: a dose split into rounds
        # (add_media, pause, waste, next round) starts at its first round, not the steepest
        # (every round but the last is a full max_subdose; 80 % keeps an earlier noise dip out)
        dd,i0=next(c for c in cand if c[0]<=.8*low)
        # onset inside that window: the last point before the level has fallen by 10 % of
        # the drop (the window start itself lies up to H - pump length early, which would
        # eat into settle_s after the pump)
        j=i0
        while j<i0+H and sm[j+1]>sm[i0]+.1*dd:j+=1
        return ts[j]

    def _m4_due_t(self,d):
        """Time (s) after which the whole M4 post window of d exists, plus the
        persistent-step detector's lag (a step in the last seconds of the window must
        already be a change point): step <= start + anchor_fwd, window end = step + ramp
        + gap + W."""
        ramp=max(self.m4_ramp_s,round(d.stop-d.start))
        return d.start+self.m4_anchor_fwd_s+ramp+self.m4_gap_s+self.m4_w_s+self.persistent_step_points+20

    def measure_early(self,now):
        """Measure the last dose as soon as its post window is complete (~3 min after the pump), not
        only at the next pump start. A bottle lifted later in the cycle then no longer voids it."""
        if not self.doses or self.active is not None:return None
        d=self.doses[-1]
        if d.stop is None or d.cycle_end is not None or d.reason!='pending':return None
        if now<self._m4_due_t(d):return None
        self.flush()
        self._measure(d,float('inf'))
        return d if d.reason!='pending' else None

    # ------------------------------------------------------------------ M4, the dose itself
    def _m4_grid(self,lo,hi):
        """{second index: mass} for the 1 Hz points with index in [lo, hi). Index i is the
        second whose median is stored at time i + 0.5 (add_mass), i.e. the row index of
        the offline 1 s series."""
        out={}
        for t,v in self.samples:
            i=int(round(t-.5))
            if lo<=i<hi:out[i]=v
        return out

    def _m4_anchor(self,p):
        """Offline anchor (research/real70_r.anchor): start of the steepest
        m4_anchor_h_s drop of the 5 s centred rolling median within
        [p - back - 5, p + fwd + h + 5). Returns the step index, or None when the window
        has fewer than 40 seconds of data range (offline falls back to p - 30 there; here
        the dose is then insufficient)."""
        B,F,H=int(self.m4_anchor_back_s),int(self.m4_anchor_fwd_s),int(self.m4_anchor_h_s)
        g=self._m4_grid(p-B-5,p+F+H+5)
        if not g:return None
        a0=max(p-B-5,min(g));a1=min(p+F+H+5,max(g)+1)
        if a1-a0<40:return None
        raw=[g.get(i) for i in range(a0,a1)]
        sm=[]
        for j in range(len(raw)):
            w=[v for v in raw[max(0,j-2):j+3] if v is not None]
            sm.append(statistics.median(w) if w else None)
        best=None
        for i in range(len(sm)-H):
            if sm[i] is None or sm[i+H] is None:continue
            dd=sm[i+H]-sm[i]
            if best is None or dd<best[0]:best=(dd,i)
        return None if best is None else a0+best[1]

    def _m4_line(self,g,a,b,at):
        """OLS line through the points with index in [a, b), evaluated at index `at`;
        (value, residual sd, n) or None when fewer than m4_min_frac of the points exist."""
        pts=[(i-at,g[i]) for i in range(a,b) if i in g]
        if len(pts)<self.m4_min_frac*(b-a) or len(pts)<3:return None
        icpt,slope=self._ols(pts)
        res=[v-(icpt+slope*x) for x,v in pts]
        sd=math.sqrt(sum(r*r for r in res)/(len(res)-2)) if len(res)>2 else 0.
        return icpt,sd,len(pts)

    def _m4_step_test(self,pts):
        """Largest level shift inside one M4 window, or None. Model y = a + b*t +
        c*[t >= t_k] for every split k with >= step_qc_min_points/2 points on each side;
        flagged when |c| > max(m4_step_qc_g, step_qc_sigma * SE(c)). SE(c) from the
        model's residual SD, inflated by the lag-1 autocorrelation of the residuals of
        the plain line (real scale noise is not white: sqrt((1+r)/(1-r)), r in [0, .9]).
        A linear drift is the b term and is never a step."""
        if self.m4_step_qc_g<=0:return None
        n=len(pts);m=max(5,self.step_qc_min_points//2)
        if n<2*m+3:return None
        t0=pts[0][0];ts=[t-t0 for t,_ in pts];ys=[v for _,v in pts]
        my=sum(ys)/n;ys=[v-my for v in ys]
        icpt,slope=self._ols(list(zip(ts,ys)))
        res=[v-(icpt+slope*t) for t,v in zip(ts,ys)]
        ss=sum(r*r for r in res)
        r1=max(0.,min(.9,sum(res[i]*res[i+1] for i in range(n-1))/ss)) if ss>0 else 0.
        infl=math.sqrt((1+r1)/(1-r1))
        St=sum(ts);Stt=sum(t*t for t in ts);Sy=sum(ys);Sty=sum(t*y for t,y in zip(ts,ys));Syy=sum(y*y for y in ys)
        nr=0;Str=0.;Syr=0.;worst=None
        for k in range(n-1,m-1,-1):
            nr+=1;Str+=ts[k];Syr+=ys[k]
            if nr<m or k<m:continue
            M=((n,St,nr),(St,Stt,Str),(nr,Str,nr));rhs=(Sy,Sty,Syr)
            det=(M[0][0]*(M[1][1]*M[2][2]-M[1][2]*M[2][1])-M[0][1]*(M[1][0]*M[2][2]-M[1][2]*M[2][0])
                 +M[0][2]*(M[1][0]*M[2][1]-M[1][1]*M[2][0]))
            if abs(det)<1e-12:continue
            inv=[[(M[(j+1)%3][(i+1)%3]*M[(j+2)%3][(i+2)%3]-M[(j+1)%3][(i+2)%3]*M[(j+2)%3][(i+1)%3])/det for j in range(3)] for i in range(3)]
            beta=[sum(inv[i][j]*rhs[j] for j in range(3)) for i in range(3)]
            rss=max(0.,Syy-sum(beta[i]*rhs[i] for i in range(3)))
            se=math.sqrt(rss/(n-3)*max(0.,inv[2][2]))*infl
            c=beta[2]
            if abs(c)>max(self.m4_step_qc_g,self.step_qc_sigma*se) and (worst is None or abs(c)>abs(worst)):worst=c
        return worst

    def _m4_curvature(self,pts,at):
        """(delta, se) - how much a quadratic through the window disagrees with the
        M4 line at the evaluation time `at`. A slow wander (seen on a desk in the daytime, +-50-100 mg over
        ~5 min) is not a line over 120 s: without this check M4 reported such doses valid
        and up to 100 mg off. se is the white-noise SE of delta with sigma from the first
        differences (MAD/0.6745/sqrt 2), which a wander does not inflate."""
        n=len(pts)
        if n<10:return None
        tc=sum(t for t,_ in pts)/n;sc=max(1.,max(abs(t-tc) for t,_ in pts))
        xs=[(t-tc)/sc for t,_ in pts];ys=[v for _,v in pts];xa=(at-tc)/sc
        def fit(deg):
            k=deg+1
            A=[[sum(x**(i+j) for x in xs) for j in range(k)] for i in range(k)]
            b=[sum(y*x**i for x,y in zip(xs,ys)) for i in range(k)]
            # Gauss-Jordan inverse (k <= 3)
            M=[row[:]+[1. if i==j else 0. for j in range(k)] for i,row in enumerate(A)]
            for c in range(k):
                p=max(range(c,k),key=lambda r:abs(M[r][c]))
                if abs(M[p][c])<1e-12:return None
                M[c],M[p]=M[p],M[c];pv=M[c][c];M[c]=[v/pv for v in M[c]]
                for r in range(k):
                    if r!=c:
                        f=M[r][c];M[r]=[a-f*bb for a,bb in zip(M[r],M[c])]
            inv=[row[k:] for row in M]
            beta=[sum(inv[i][j]*b[j] for j in range(k)) for i in range(k)]
            v=[xa**i for i in range(k)]
            return sum(bi*vi for bi,vi in zip(beta,v)),sum(v[i]*inv[i][j]*v[j] for i in range(k) for j in range(k))
        q=fit(2);l=fit(1)
        if q is None or l is None:return None
        dif=[ys[i+1]-ys[i] for i in range(n-1)];md=sorted(dif)[len(dif)//2]
        mad=sorted(abs(x-md) for x in dif)[len(dif)//2]
        sig=mad/.6745/math.sqrt(2)
        return q[0]-l[0],sig*math.sqrt(max(0.,q[1]-l[1]))

    def _measure(self,d,next_pump_start):
        """M4 (see the top of this file): fills measured_ml / valid / reason once."""
        if d.reason!='pending' or d.stop is None:return
        W,G=int(self.m4_w_s),int(self.m4_gap_s)
        p=int(round(d.start))
        ramp=max(int(self.m4_ramp_s),int(round(d.stop-d.start)))
        # a dose split into rounds (Pioreactor max_subdose): the offline anchor would take
        # the steepest round, leaving earlier rounds in the PRE window. Its first round is
        # the step of _find_step (first window with >= 80 % of the steepest drop), else the pump time.
        if getattr(d,'rounds',1)>1:
            s=self._find_step(d.start)
            ps=int(round(s-.5)) if s is not None else p
            ramp=max(ramp,int(round(d.stop-(s if s is not None else d.start))))
        else:
            ps=self._m4_anchor(p)
        if ps is None:
            d.valid=False;d.reason='insufficient_window';return
        d.m4_step_t=ps+.5;d.m4_shift_s=ps-p
        a0,a1=ps-G-W,ps-G;b0=ps+ramp+G;b1=b0+W
        idx=list(self.doses).index(d)
        prev=next((self.doses[j] for j in range(idx-1,-1,-1) if self.doses[j].stop is not None),None)
        g=self._m4_grid(a0,b1)
        pre=self._m4_line(g,a0,a1,ps);post=self._m4_line(g,b0,b1,ps+ramp)
        if pre is not None and post is not None:d.m4_g=pre[0]-post[0]
        # windows must not reach into the previous dose or the next pump
        floor=(prev.stop+self.settle_s) if prev is not None else None
        if pre is None or post is None or (floor is not None and a0+.5<floor) or b1-.5>next_pump_start-self.guard_s:
            d.valid=False;d.reason='insufficient_window';return
        if self.segment_start is not None and a0+.5<self.segment_start:
            d.valid=False;d.reason='insufficient_window';return
        # another step inside the M4 windows (the dose's own step - seen by the detector
        # when the pump time comes late - is ignored)
        own=(ps+.5-self.guard_s,ps+ramp+.5+self.settle_s+5)
        if self._crosses_change_point(a0+.5,b1-.5,own):
            d.valid=False;d.reason='window_step';return
        # a frozen / flat signal is not a measured zero (a stalled pump still shows the
        # scale's own noise): floor min_signal_sd_g (, the job sets 0.2 mg)
        if pre[1]<self.min_signal_sd_g or post[1]<self.min_signal_sd_g:
            d.valid=False;d.reason='flat_signal';return
        # a step below the detector's 0.15 g inside a window. A straight line through a
        # 120 s window absorbs ~3/4 of a step in its middle, so the residual scan of
        # _plateau_step sees only ~1/4 of it: fit the step explicitly (line + level shift
        # at every split, m4_step_test); the edge check of _plateau_step stays for steps
        # in the last/first seconds next to the pump.
        for lo,hi,at,edge in ((a0,a1,ps,'end'),(b0,b1,ps+ramp,'start')):
            pts=[(i+.5,g[i]) for i in range(lo,hi) if i in g]
            st=self._m4_step_test(pts)
            if st is not None:
                d.valid=False;d.reason='window_step';d.m4_window_step_g=st;return
            if self.m4_curv_g>0:
                cv=self._m4_curvature(pts,at+.5)
                if cv is not None and abs(cv[0])>max(self.m4_curv_g,self.m4_curv_sigma*cv[1]):
                    d.valid=False;d.reason='unstable_baseline';d.m4_curvature_g=cv[0];return
            icpt,slope=self._ols(pts)
            res=[v-(icpt+slope*t) for t,v in pts]
            fit={'intercept':icpt,'slope':slope,'residual_sd':math.sqrt(sum(r*r for r in res)/max(1,len(res)-2))}
            if self._plateau_step(lo+.5,hi-.5,fit,edge) is not None:
                d.valid=False;d.reason='window_step';return
        mass=d.m4_g
        noise=math.hypot(pre[1]/math.sqrt(pre[2]),post[1]/math.sqrt(post[2]))
        if mass< -max(.05,3*noise):
            d.valid=False;d.reason='mass_increase';return
        d.measured_ml=mass/self.cal.density_g_ml;d.noise_g=noise
        d.pre_duration_s=float(W);d.post_duration_s=float(W)
        d.pre_n=pre[2];d.post_n=post[2];d.rejected_fraction=0.
        d.valid=True;d.reason='dose_not_delivered' if mass<self.not_delivered_g else 'ok'
        if self.low_delivery_frac>0:
            ref,ratio=self._low_delivery_ref(d)
            d.m4_ref=ref
            if ref is not None and ratio<self.low_delivery_frac*ref:d.reason='low_delivery'
        self._line_filling(d)

    def _line_filling(self,d):
        """After a bottle change air travels through the line and the culture gets little or nothing.
        Measured twice: it began 2-3 h after the change, after normal doses, and
        lasted up to 8 h. So a weak or empty dose within line_fill_s of a bottle change is marked
        line_filling. It is left out of D exactly like low_delivery; the job warns when many come in
        a row, because then it may be a clog."""
        t=self._last_reservoir_t
        if d.reason in FEED_INTERRUPTED and t is not None and 0<=d.start-t<=self.line_fill_s:d.reason='line_filling'

    def _ratio(self,d):
        """M4 per pump-reported gram (density from the calibration), or the M4 itself when
        the pump volume was not reported."""
        if d.reported_ml:return d.m4_g/(d.reported_ml*self.cal.density_g_ml)
        return d.m4_g

    def _low_delivery_ref(self,d):
        """(reference ratio, this dose's ratio). Reference = median ratio of the
        last low_delivery_n 'ok' doses before d (same kind: reported or not); with fewer than
        low_delivery_min of them, 1.0 (the reported volume) for a reported dose, else None."""
        rep=bool(d.reported_ml);hist=[]
        for x in reversed(list(self.doses)):
            if x is d or x.start>=d.start or x.excluded or x.reason!='ok' or x.m4_g is None:continue
            if bool(x.reported_ml)!=rep:continue
            hist.append(self._ratio(x))
            if len(hist)>=self.low_delivery_n:break
        if len(hist)>=self.low_delivery_min:return statistics.median(hist),self._ratio(d)
        return (1.0,self._ratio(d)) if rep else (None,None)

    def stable_mass(self,now,seconds=60.):
        if self.active is not None:return None
        try:
            fit=self._robust_fit(now-seconds,now)
            return self._predict(fit,now)
        except ValueError:return None

    def recent_mass(self,now,seconds=5.):
        """Median of the 1 Hz points of the last `seconds` (display/reservoir event only)."""
        pts=[v for t,v in self.samples if t>=now-seconds]
        return statistics.median(pts) if pts else None

    def finalize_tail(self,now):
        """When the job stops: measure the last dose with the data there is (it would otherwise wait
        for the next pump start). Its cycle stays open: the next dose after a restart closes it."""
        if self.active is not None or not self.doses:return None
        d=self.doses[-1]
        if d.cycle_end is not None or d.stop is None or d.reason!='pending':return None
        self.flush();self._measure(d,now)
        return d

    def cycles(self):
        """The dosing cycles behind D, for dline.py: [(start_h, end_h, ml or None)] since the last
        change of the set D. None = the dose is not known or not a culture dose; it is never 0."""
        lo=self.rate_change_t
        return [(d.start/3600,e/3600,d.measured_ml if d.valid and d.reason not in NOT_FOR_D else None)
                for d,e in self._culture_cycles().values() if lo is None or d.start>=lo]

    def delivery(self,now,set_ml):
        """Pump delivery in % of the set dose, see dline.delivery. The set dose of a dose is the volume the pump
        reported for it (set_ml when it reported none)."""
        lo=self.rate_change_t;since=self.new_bottle_t;out=[]
        for d,e in self._culture_cycles().values():
            if lo is not None and d.start<lo:continue
            if d.reason=='line_filling':since=d.start if since is None else max(since,d.start)
            ok=d.valid and d.reason not in NOT_FOR_D;s=d.reported_ml or set_ml
            out.append((d.start/3600,e/3600,(d.measured_ml,s) if ok and s else None))
        return dline.delivery(out,now/3600,self.window_hours,self.min_events,-math.inf if since is None else since/3600) if out else None

    def last_cycle_end(self):
        c=list(self._culture_cycles().values());return c[-1][1] if c else None

    def summary(self,now):
        """D now (dline.py), with the culture volume of the calibration applied."""
        r=dline.now(self.cycles(),now/3600,self.window_hours,self.min_events,self.max_uncertainty_pct)
        vol=self.cal.culture_volume_ml;ok=r['status']=='ok'
        if ok and not (vol and vol>0):r['status']='no_culture_volume';ok=False
        r['effective_d_h']=r['rate_ml_h']/vol if ok else None
        return r
