"""Scale calibration: multi-point, per scale, with a linearity report.

Why multi-point: a dose is a mass DIFFERENCE (~0.3 g) measured at whatever load the
reservoir has at that moment (a full bottle early, an almost empty one weeks later).
What matters is the local sensitivity (counts per gram) at that load. A two-point
calibration assumes it is the same everywhere. With >= 3 points spanning the
reservoir's range we fit a straight line AND a quadratic, report how much the
sensitivity changes across the range, and convert that into the error it would
cause on one dose. If it matters, the quadratic is used.

Where it is stored:
- Pioreactor calibration framework (device 'media_scale', type 'gravimetric_scale'),
  run with `pio calibrations run --device media_scale`; listed with the pump and OD
  calibrations (`pio calibrations list`). The calibration carries the scale's
  device_id: a calibration is used only with the scale it was made on, so a scale
  moved to another Pioreactor is never converted with someone else's numbers.
- The plugin's config.json always keeps a linear fallback (zero_counts,
  counts_per_g) and, when chosen, the quadratic ('curve').
Pure functions here have no Pioreactor dependency (tested off-target).
"""
from __future__ import annotations
import json, math, statistics, time
from pathlib import Path

DEVICE='media_scale'
WASTE_DEVICE='waste_scale'    # the optional second scale: its own calibrations, its own config.json
TYPE_TAG='gravimetric_scale'
PROTOCOL_NAME='multi_point'
DOSE_G=.3                    # typical dose used to express errors
SENS_VAR_FOR_QUADRATIC=.005  # the curvature must matter: sensitivity varies > 0.5 % over the range
# the curvature must ALSO be real, not one mistyped reference mass:
MIN_POINTS_FOR_QUADRATIC=5   # a single bad point among 5 cannot look like a clean parabola
QUAD_RSS_RATIO=.1            # the quadratic must remove >= 90 % of the line's squared residuals
REF_REL_UNCERTAINTY=1e-4     # reference masses assumed good to 0.01 % (+ scale repeatability)


# ------------------------------------------------------------------ polynomials
def polyval(c,x):
    """c highest power first (numpy / Pioreactor order)."""
    y=0.
    for a in c:y=y*x+a
    return y

def polyder(c):
    n=len(c)-1
    return [a*(n-i) for i,a in enumerate(c[:-1])] or [0.]

def _solve(A,b):
    n=len(b);M=[row[:]+[b[i]] for i,row in enumerate(A)]
    for i in range(n):
        p=max(range(i,n),key=lambda r:abs(M[r][i]))
        if abs(M[p][i])<1e-300:raise ValueError('singular fit')
        M[i],M[p]=M[p],M[i]
        for r in range(n):
            if r!=i:
                f=M[r][i]/M[i][i]
                for k in range(i,n+1):M[r][k]-=f*M[i][k]
    return [M[i][n]/M[i][i] for i in range(n)]

def polyfit(xs,ys,deg):
    """Least squares in centered/scaled x (well conditioned for raw counts ~1e6),
    returned in raw x, highest power first."""
    if len(xs)<deg+1:raise ValueError(f'need >= {deg+1} points for degree {deg}')
    x0=statistics.fmean(xs);s=(max(xs)-min(xs))/2 or 1.
    u=[(x-x0)/s for x in xs]
    A=[[sum(ui**(i+j) for ui in u) for j in range(deg+1)] for i in range(deg+1)]
    b=[sum(yi*ui**i for ui,yi in zip(u,ys)) for i in range(deg+1)]
    a=_solve(A,b)                                   # y = sum a_i u^i, lowest first
    # expand u=(x-x0)/s into raw-x coefficients
    out=[0.]*(deg+1)                                # lowest first
    for i,ai in enumerate(a):
        for k in range(i+1):
            out[k]+=ai*math.comb(i,k)*(1/s)**i*(-x0)**(i-k)
    return list(reversed(out))


# ------------------------------------------------------------------ analysis
def analyze(counts,grams,reading_noise_g=None,dose_g=DOSE_G):
    """Fit and linearity report for (raw counts, reference grams) points."""
    if len(counts)!=len(grams) or len(counts)<2:raise ValueError('need >= 2 (counts, grams) points')
    if len(set(round(g,6) for g in grams))<2:raise ValueError('need >= 2 different reference masses')
    lin=polyfit(counts,grams,1)
    res_lin=[g-polyval(lin,c) for c,g in zip(counts,grams)]
    r={'n_points':len(counts),'range_g':[min(grams),max(grams)],'raw_range':[min(counts),max(counts)],'linear':lin,
       'linear_max_residual_g':max(abs(e) for e in res_lin),
       'counts_per_g':1/lin[0],'zero_counts':-lin[1]/lin[0],
       'quadratic':None,'sensitivity_variation_pct':None,'dose_error_mg_if_linear':None,
       'chosen_degree':1,'reading_noise_g':reading_noise_g,'quadratic_rejected_because':None,
       'r_squared':_r2(grams,res_lin)}
    if len(counts)>=3:
        quad=polyfit(counts,grams,2)
        d=polyder(quad)
        sens=[polyval(d,c) for c in (min(counts),max(counts))]   # g per count at both ends
        mean_sens=abs(lin[0])
        var=abs(sens[1]-sens[0])/mean_sens
        res_q=[g-polyval(quad,c) for c,g in zip(counts,grams)]
        rss_l=sum(e*e for e in res_lin);rss_q=sum(e*e for e in res_q)
        # what a straight line would leave from measurement / reference-mass error alone
        expected=[math.sqrt((reading_noise_g or 0.)**2+(REF_REL_UNCERTAINTY*g)**2+1e-6) for g in grams]
        excess=max(abs(e)/s for e,s in zip(res_lin,expected))
        r.update(quadratic=quad,sensitivity_variation_pct=100*var,
                 quadratic_max_residual_g=max(abs(e) for e in res_q),
                 rss_ratio=(rss_q/rss_l) if rss_l>0 else None,
                 # worst case: the line's slope is the average; at either end of the range a
                 # dose is off by about half the variation
                 dose_error_mg_if_linear=1000*dose_g*var/2)
        why=None
        if var<=SENS_VAR_FOR_QUADRATIC:why='curvature too small to matter'
        elif len(counts)<MIN_POINTS_FOR_QUADRATIC:why=f'only {len(counts)} points (need {MIN_POINTS_FOR_QUADRATIC} to tell curvature from one wrong reference mass)'
        elif rss_l<=0 or rss_q/rss_l>QUAD_RSS_RATIO:why='the residuals are not a smooth curve (one reference mass may be wrong): check the masses and repeat'
        elif excess<3:why='the line already fits within the measurement/reference uncertainty'
        if why is None:r['chosen_degree']=2;r['r_squared']=_r2(grams,res_q)
        else:r['quadratic_rejected_because']=why
    return r


def _r2(ys,res):
    m=statistics.fmean(ys);sst=sum((y-m)**2 for y in ys)
    return 1.-sum(e*e for e in res)/sst if sst>0 else float('nan')


def chosen_coefficients(r):
    return r['quadratic'] if r['chosen_degree']==2 else r['linear']


def describe(r):
    L=[f"points: {r['n_points']}, range {r['range_g'][0]:.1f}-{r['range_g'][1]:.1f} g",
       f"linear fit: {r['counts_per_g']:.2f} counts/g, max residual {1000*r['linear_max_residual_g']:.1f} mg"]
    if r['sensitivity_variation_pct'] is not None:
        L.append(f"sensitivity changes {r['sensitivity_variation_pct']:.3f} % across the range"
                 f" -> up to {r['dose_error_mg_if_linear']:.2f} mg on a {DOSE_G:g} g dose with a straight line")
    else:
        L.append('2 points: linearity NOT checked (use >= 3 masses spanning the reservoir range)')
    L.append(f"using: {'quadratic' if r['chosen_degree']==2 else 'straight line'}")
    if r.get('quadratic_rejected_because') and (r['sensitivity_variation_pct'] or 0)>100*SENS_VAR_FOR_QUADRATIC:
        L.append(f"quadratic NOT used: {r['quadratic_rejected_because']}")
    return '\n'.join(L)


# ------------------------------------------------------------------ conversion used by the job
class Conversion:
    """raw counts -> grams. `source` says where the numbers came from.

    A curve (degree >= 2) is used only inside the calibrated raw
    range; outside it the conversion continues along the tangent at the nearest end
    (a straight-line extrapolation), never along the parabola. out_of_range counts
    the samples converted that way."""
    def __init__(self,coefficients,source,raw_range=None):
        self.c=[float(x) for x in coefficients];self.source=source
        if not all(math.isfinite(x) for x in self.c) or len(self.c)<2:raise ValueError('invalid calibration curve')
        if polyder(self.c)==[0.] or all(x==0 for x in polyder(self.c)):raise ValueError('calibration curve has zero sensitivity')
        self.range=None;self.out_of_range=0
        if len(self.c)>2 and raw_range and len(raw_range)==2 and all(math.isfinite(float(x)) for x in raw_range):
            lo,hi=sorted(float(x) for x in raw_range)
            if hi>lo:
                self.range=(lo,hi);d=polyder(self.c)
                self._ends={lo:(polyval(self.c,lo),polyval(d,lo)),hi:(polyval(self.c,hi),polyval(d,hi))}
    def grams(self,raw):
        if self.range is not None:
            lo,hi=self.range
            if raw<lo or raw>hi:
                self.out_of_range+=1
                e=lo if raw<lo else hi;g0,s=self._ends[e]
                return g0+s*(raw-e)
        return polyval(self.c,raw)


def conversion_from_config(cfg):
    curve=cfg.get('curve')
    if isinstance(curve,dict) and curve.get('type')=='poly' and curve.get('coefficients'):
        return Conversion(curve['coefficients'],'config.json (quadratic)',curve.get('raw_range'))
    cpg=float(cfg.get('counts_per_g') or 0)
    if not math.isfinite(cpg) or abs(cpg)<1:raise ValueError('scale not calibrated: run `pio calibrations run --device media_scale` or calibrate_usb.py')
    return Conversion([1/cpg,-float(cfg['zero_counts'])/cpg],'config.json (linear)')


def choose_conversion(cfg,active):
    """active: Pioreactor's active 'media_scale' calibration or None.
    Returns (Conversion, warning or None). Never converts with another scale's calibration."""
    if active is not None:
        dev=getattr(active,'scale_device_id',None)
        if dev==cfg.get('device_id'):
            c=getattr(getattr(active,'curve_data_',None),'coefficients',None)
            if c is None and isinstance(getattr(active,'curve_data_',None),list):c=active.curve_data_
            if c:
                xs=(getattr(active,'recorded_data',None) or {}).get('x') if isinstance(getattr(active,'recorded_data',None),dict) else None
                rr=[min(xs),max(xs)] if xs else None
                try:return Conversion(c,f"pioreactor:{getattr(active,'calibration_name','?')}",rr),None
                except ValueError as e:
                    return conversion_from_config(cfg),f'active media_scale calibration unusable ({e}); using config.json'
            return conversion_from_config(cfg),'active media_scale calibration has no polynomial curve; using config.json'
        warn=(f"active media_scale calibration '{getattr(active,'calibration_name','?')}' was made on scale "
              f"{dev!r}, the connected scale is {cfg.get('device_id')!r}: NOT used; using config.json")
        return conversion_from_config(cfg),warn
    return conversion_from_config(cfg),None


LOAD_ERROR=None
def load_active(device=DEVICE):
    """Pioreactor's active media_scale calibration, or None. A failure is not fatal
    (config.json is the fallback) but is kept in LOAD_ERROR so the job logs it."""
    global LOAD_ERROR
    LOAD_ERROR=None
    try:
        from pioreactor.calibrations import load_active_calibration
    except Exception as e:
        LOAD_ERROR=f'Pioreactor calibration API not available: {type(e).__name__}: {e}';return None
    try:
        return load_active_calibration(device)
    except Exception as e:
        LOAD_ERROR=f'could not load the active {device} calibration: {type(e).__name__}: {e}';return None


# ------------------------------------------------------------------ measuring points
def capture(serial,seconds=15.,clock=time.monotonic):
    """Median raw counts over `seconds` and their SD (counts)."""
    vals=[];t0=clock()
    while clock()-t0<seconds:vals+=[s.raw for s in serial.read(.2)]
    if len(vals)<max(20,seconds*3):raise ValueError(f'too few samples ({len(vals)}) in {seconds:g} s: is the scale streaming?')
    return statistics.median(vals),statistics.stdev(vals),len(vals)


def interactive_points(serial,ask,say,seconds=15.):
    """Collect (counts, grams) points. ask(prompt)->str, say(text)."""
    counts=[];grams=[];sds=[]
    say('Calibrate in the SAME mechanical setup used for the experiment (pan, guide, bottle holder).\n'
        'Use >= 3 known masses that span the reservoir range (e.g. empty bottle ... full bottle);\n'
        '4-5 points let the plugin check and correct non-linearity. Solid masses, not water (evaporation).\n'
        'Each point: place the mass, take your hands away, wait ~30 s, then type its mass.')
    while True:
        a=ask(f'point {len(counts)+1}: reference mass on the scale in grams (0 = empty), or "done"').strip().lower()
        if a in ('done','d','q',''):
            if len(counts)>=2:break
            say('need at least 2 points');continue
        try:g=float(a)
        except ValueError:say('not a number');continue
        if not math.isfinite(g) or g<0:say('mass must be >= 0');continue
        med,sd,n=capture(serial,seconds)
        counts.append(med);grams.append(g);sds.append(sd)
        say(f'  {g:g} g -> {med:.0f} counts (SD {sd:.0f}, n={n})')
    return counts,grams,sds


def build_report(counts,grams,sds):
    """analyze() plus reading_noise_g: how much the 10 Hz readings scatter while a mass rests on the
    scale (the median SD of the captures). It is not the repeatability of placing the mass again."""
    r=analyze(counts,grams)
    if len(counts)>=2 and r['counts_per_g']:
        r['reading_noise_g']=statistics.median(sds)/abs(r['counts_per_g'])
    return r


def detect_device(serial,seconds=5.,clock=time.monotonic):
    """device_id the Arduino itself reports (the calibration is tied to it)."""
    t0=clock();seen={}
    while clock()-t0<seconds:
        for s in serial.read(.2):seen[s.device]=seen.get(s.device,0)+1
    if not seen:raise ValueError(f'no samples in {seconds:g} s: is the scale connected and streaming?')
    if len(seen)>1:raise ValueError(f'more than one device id on this port: {seen}')
    return next(iter(seen))


def new_config(port,device_id,culture_volume_ml=20.):
    """First-time config.json (not yet calibrated: counts_per_g 0). Everything not
    listed uses the job's defaults; the culture volume is only a fallback until
    Pioreactor's bioreactor/efflux_tube_volume_ml arrives."""
    return {'serial_port':port,'device_id':device_id,'zero_counts':0,'counts_per_g':0,
            'culture_volume_ml':float(culture_volume_ml),'density_g_ml':1.0,'media_channel':'auto',
            'culture_volume_source':'bioreactor'}


def find_scale(list_ports=None,serial=None,other=None,by_path=None):
    """The scale of a Pioreactor that has no config.json yet: (port, device_id). Only when exactly one
    free USB serial port exists - opening a port resets the scale behind it, so nothing is tried out.
    `other` is the port of the other, already configured scale (media or waste); it is left alone. With
    two scales the by-path name is kept: it follows the socket, and two kits can share a by-id name."""
    from .configuration import same_port
    if list_ports is None or serial is None:
        from . import serial_reader as sr
        list_ports=list_ports or sr.list_ports;serial=serial or sr.SerialJSON
    every=list_ports();ports=[p for p in every if not same_port(p,other)]
    if not ports:raise ValueError('No scale found: connect the scale to a USB port of this Pioreactor and start again.')
    if len(ports)>1:raise ValueError(f'{len(ports)} USB serial devices are connected: leave only this scale (and one that is already set up) connected and start again.')
    port=ports[0]
    if len(every)>1:
        import glob
        port=next((q for q in sorted((by_path or (lambda:glob.glob('/dev/serial/by-path/*')))()) if same_port(q,port)),port)
    with serial(port,115200,None) as s:return port,detect_device(s)


def update_config_file(path,r,device_id):
    """Keep config.json consistent: linear fallback always, quadratic when chosen.
    Only the file of the same scale (device_id) is changed; a .bak is kept."""
    from .configuration import save
    p=Path(path).expanduser()
    if not p.exists():return f'{p} does not exist: not updated'
    d=json.loads(p.read_text())
    if d.get('device_id')!=device_id:return f"{p} is for scale {d.get('device_id')!r}: not updated"
    d['zero_counts']=r['zero_counts'];d['counts_per_g']=r['counts_per_g']
    if r['chosen_degree']==2:d['curve']={'type':'poly','coefficients':r['quadratic'],'raw_range':r.get('raw_range')}
    else:d.pop('curve',None)
    d['calibration']={k:r.get(k) for k in ('n_points','range_g','linear_max_residual_g','sensitivity_variation_pct','dose_error_mg_if_linear','chosen_degree','reading_noise_g','quadratic_rejected_because')}
    d['calibration']['utc']=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
    save(d,p)
    return f'{p} updated (backup: {p.name}.bak)'


def migration_record(cfg):
    """The k in config.json becomes the first Pioreactor calibration, so no k is
    hidden in a plugin file. Same numbers, same conversion (Conversion is identical for both
    sources). Returns the calibration fields, or None when config.json has no usable k."""
    try:conv=conversion_from_config(cfg)
    except (ValueError,KeyError,TypeError):return None
    dev=cfg.get('device_id')
    if not dev:return None
    xs=(cfg.get('curve') or {}).get('raw_range') if isinstance(cfg.get('curve'),dict) else None
    return {'calibration_name':f"media-scale-{dev}-from-config",'scale_device_id':dev,'coefficients':conv.c,
            'recorded_data':{'x':[float(v) for v in xs] if xs else [],'y':[]}}


# ------------------------------------------------------------------ Pioreactor registration
try:  # pragma: no cover - only on a Pioreactor
    from pioreactor import structs as _structs
    try:
        from pioreactor.calibrations import CalibrationProtocol as _Protocol
    except ImportError:
        from pioreactor.calibrations.registry import CalibrationProtocol as _Protocol

    class GravimetricScaleCalibration(_structs.CalibrationBase,kw_only=True,tag=TYPE_TAG):
        scale_device_id:str
        x:str='Raw counts'
        y:str='Mass (g)'
        sensitivity_variation_pct:float|None=None
        dose_error_mg_if_linear:float|None=None

    def make_calibration(r,counts,grams,device_id,unit,role='media'):
        from pioreactor.utils.timing import current_utc_datetime
        coeffs=chosen_coefficients(r)
        curve=_structs.PolyFitCoefficients(coefficients=coeffs) if hasattr(_structs,'PolyFitCoefficients') else coeffs
        return GravimetricScaleCalibration(
            calibration_name=f"{role}-scale-{device_id}-{time.strftime('%Y%m%d-%H%M')}",
            calibrated_on_pioreactor_unit=unit,created_at=current_utc_datetime(),
            curve_data_=curve,recorded_data={'x':[float(c) for c in counts],'y':[float(g) for g in grams]},
            scale_device_id=device_id,sensitivity_variation_pct=r['sensitivity_variation_pct'],
            dose_error_mg_if_linear=r['dose_error_mg_if_linear'])

    def migrate_config_k(path=None):
        """Store config.json's k as the active calibration when this device has none yet.
        Never replaces an existing calibration. Returns a one-line message."""
        from pioreactor.calibrations import list_of_calibrations_by_device
        from pioreactor.whoami import get_unit_name
        from pioreactor.utils.timing import current_utc_datetime
        from .configuration import resolve,load
        if list_of_calibrations_by_device(DEVICE):return f'{DEVICE}: a calibration already exists, nothing migrated'
        path=path or resolve(None)[0]
        try:cfg=load(path)
        except Exception as e:return f'{DEVICE}: no config.json to migrate ({e})'
        m=migration_record(cfg)
        if m is None:return f'{DEVICE}: config.json has no calibrated k, nothing migrated'
        curve=_structs.PolyFitCoefficients(coefficients=m['coefficients']) if hasattr(_structs,'PolyFitCoefficients') else m['coefficients']
        cal=GravimetricScaleCalibration(calibration_name=m['calibration_name'],calibrated_on_pioreactor_unit=get_unit_name(),
                                        created_at=current_utc_datetime(),curve_data_=curve,recorded_data=m['recorded_data'],
                                        scale_device_id=m['scale_device_id'])
        cal.save_to_disk_for_device(DEVICE);cal.set_as_active_calibration_for_device(DEVICE)
        return f"{DEVICE}: config.json k migrated as active calibration {m['calibration_name']}"

    class _ScaleMultiPoint:
        protocol_name=PROTOCOL_NAME
        try:  # the UI session (Pioreactor >= 26.x); older versions keep the CLI-only run below
            from . import calibration_session as _S
            step_registry=_S.SCALE_STEPS
            @classmethod
            def start_session(cls,target_device):
                from . import calibration_session as S;return S.start_scale_session(target_device)
            def run(self,target_device):
                from . import calibration_session as S;return S.run_in_cli(target_device)
        except ImportError:
            def run(self,target_device):return self.run_legacy(target_device)
        def run_legacy(self,target_device):
            import click
            from pioreactor.whoami import get_unit_name
            from pioreactor.utils.timing import current_utc_datetime
            from .configuration import resolve,load,save
            from .serial_reader import SerialJSON,list_ports
            from .configuration import role_of
            path,_=resolve(None,role=role_of(target_device))
            if not Path(path).exists():
                # first calibration on this Worker: create config.json for the connected scale
                ports=list_ports()
                port=click.prompt('USB serial port of the scale',default=ports[0] if len(ports)==1 else None)
                with SerialJSON(port,115200,None) as s:dev=detect_device(s)
                click.echo(f'scale reports device id {dev!r}')
                vol=click.prompt('culture working volume in mL (fallback only; normally taken from Pioreactor)',type=float,default=20.0)
                save(new_config(port,dev,vol),path)
            cfg=load(path)
            click.echo(f"scale {cfg['device_id']} on {cfg['serial_port']} (from {path})")
            click.echo('The gravimetric_feed job must NOT be running (it holds the serial port;'
                       ' if it is, opening the port fails with "in use").')
            with SerialJSON(cfg['serial_port'],115200,cfg['device_id']) as ser:
                counts,grams,sds=interactive_points(ser,lambda q:click.prompt(q,default='done',show_default=False),click.echo)
            r=build_report(counts,grams,sds)
            click.echo(describe(r))
            # the measured points are saved FIRST, so nothing is lost if
            # Pioreactor cannot store this calibration type
            click.echo(update_config_file(path,r,cfg['device_id']))
            coeffs=r['quadratic'] if r['chosen_degree']==2 else r['linear']
            curve=_structs.PolyFitCoefficients(coefficients=coeffs) if hasattr(_structs,'PolyFitCoefficients') else coeffs
            unit=get_unit_name()
            try:
                return GravimetricScaleCalibration(
                    calibration_name=f"{role_of(target_device)}-scale-{cfg['device_id']}-{time.strftime('%Y%m%d-%H%M')}",
                    calibrated_on_pioreactor_unit=unit,created_at=current_utc_datetime(),
                    curve_data_=curve,recorded_data={'x':counts,'y':grams},scale_device_id=cfg['device_id'],
                    sensitivity_variation_pct=r['sensitivity_variation_pct'],dose_error_mg_if_linear=r['dose_error_mg_if_linear'])
            except Exception as e:
                click.echo(f'Could not create the Pioreactor calibration record ({type(e).__name__}: {e}).\n'
                           f'The calibration IS saved in {path} and will be used from there.')
                raise
    # Pioreactor lists only the direct subclasses of its protocol class, so each device needs its own
    class MediaScaleMultiPoint(_ScaleMultiPoint,_Protocol):
        target_device=DEVICE
        title='Media reservoir scale (gravimetric)'
        description=('Multi-point calibration of the media reservoir load cell. Reports how much the '
                     'sensitivity changes across the reservoir range and the resulting error per dose.')
        requirements=('Reference masses (solid, at least 2) spanning the reservoir range','gravimetric_feed job off')
    class WasteScaleMultiPoint(_ScaleMultiPoint,_Protocol):
        target_device=WASTE_DEVICE
        title='Waste bottle scale (optional, gravimetric)'
        description='Only for a Pioreactor with a second scale under the waste bottle. Same steps as the media scale.'
        requirements=('Reference masses (solid, at least 2) spanning the range of the waste bottle','gravimetric_waste job off')
    REGISTERED=True
except Exception as _e:  # not on a Pioreactor, or a version without this API
    REGISTERED=False;REGISTRATION_ERROR=repr(_e)
