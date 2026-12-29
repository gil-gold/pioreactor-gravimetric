"""D continues after the job is restarted.

The culture doses behind D are kept in dose_history.json next to
config.json, and are loaded at the next start when they still describe the same feed:
- same unit and experiment, same scale calibration and media density;
- the last dose is at most max(3 dosing cycles, 30 min) old - the same limit after which a running
  job says no_recent_doses. After a longer stop nothing is known about the feed in between.
The set D is compared by the job when Pioreactor's retained dosing settings arrive.
The last dose before the stop has no cycle yet; the first dose after the restart closes it. If doses
were given while the job was off, that cycle is too long and dline.py leaves it out.
Times are wall-clock in the file and the job's monotonic clock in the engine. An invalid dose
stays invalid (measured None), never 0. Any doubt about the file = start fresh."""
from __future__ import annotations
import math, statistics
from .core import Dose

VERSION=2                      # 1 = written by development builds (more fields, without the last dose): read as well
KEEP_MIN=20
FIELDS=('measured_ml','reported_ml','reason','m4_g','noise_g')


def snapshot(engine,now,wall,key,last_set):
    """The file content (the caller holds the engine lock)."""
    off=wall-now;lo=engine.rate_change_t
    cyc=[(d,e) for d,e in engine._culture_cycles().values() if d.stop is not None and (lo is None or d.start>=lo)]
    cyc=[x for i,x in enumerate(cyc) if x[0].start>=now-engine.history_s or i>=len(cyc)-KEEP_MIN]
    last=engine.doses[-1] if engine.doses else None
    if last is not None and last.cycle_end is None and last.stop is not None and last.reason!='pending' and not last.excluded and (lo is None or last.start>=lo):cyc.append((last,None))
    starts=[d.start for d in engine.doses if not d.excluded]
    return {'version':VERSION,'key':key,'set':list(last_set) if last_set else None,
            'last_start':starts[-1]+off if starts else None,
            'doses':[{'start':d.start+off,'stop':d.stop+off,'cycle_end':None if e is None else e+off,'valid':bool(d.valid),
                      **{k:getattr(d,k) for k in FIELDS}} for d,e in cyc]}


def _num(v):
    if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v):raise ValueError(f'bad number {v!r}')
    return float(v)


def restore(data,now,wall,key):
    """(doses, last_set, why): doses for the engine, or ([], None, reason) to start fresh."""
    try:
        if not isinstance(data,dict) or data.get('version') not in (1,VERSION):return [],None,'no earlier doses'
        if data.get('key')!=key:return [],None,'other experiment, calibration or density'
        off=now-wall;out=[];prev=None
        for i,r in enumerate(data['doses']):
            a,b=_num(r['start']),_num(r['stop']);e=None if r['cycle_end'] is None and i==len(data['doses'])-1 else _num(r['cycle_end'])
            if not a<=b<=(b if e is None else e)<=wall or (prev is not None and a<prev-1e-3):raise ValueError('times out of order')
            prev=e;d=Dose(a+off,b+off);d.cycle_end=None if e is None else e+off
            for k in FIELDS:setattr(d,k,r[k])
            d.valid=r['valid'] is True;d.measured_ml=_num(r['measured_ml']) if d.valid else None
            for k in ('reported_ml','m4_g'):
                if r[k] is not None:_num(r[k])
            if not isinstance(d.reason,str) or d.reason=='pending':raise ValueError('bad reason')
            d.published=True                       # already in the database
            out.append(d)
        if not out:return [],None,'no earlier doses'
        last=_num(data['last_start']);age=wall-last
        limit=max(3*statistics.median([d.cycle_end-d.start for d in out if d.cycle_end is not None] or [0.]),1800.)
        if age<0:return [],None,'the clock went back'
        if age>limit:return [],None,f'the last dose was {age/60:.0f} min ago (limit {limit/60:.0f} min)'
        s=data.get('set')
        if s is not None:
            if not (isinstance(s,list) and len(s)==3 and isinstance(s[0],str)):raise ValueError('bad set')
            s=(s[0],_num(s[1]),_num(s[2]))
        return out,s,f'{len(out)} doses, the last dose {age/60:.0f} min ago'
    except Exception as e:
        return [],None,f'file not usable ({type(e).__name__}: {e})'
