from __future__ import annotations
import json, threading, time, math
from datetime import datetime, timedelta, timezone
from pathlib import Path
import click
from pioreactor.background_jobs.base import BackgroundJobContrib
from pioreactor.whoami import get_unit_name, get_assigned_experiment_name
from pioreactor.cli.run import run
from pioreactor.config import config
from .configuration import SAVE_LOCK, load, resolve, save, update_keys, other_scale_port, same_port
from .serial_reader import SerialJSON, is_stable_path
from .core import Cal,DoseEngine,NOT_FOR_D
from . import history as _history

PLUGIN='pioreactor_gravimetric'
# Everything on the card that comes from the doses; cleared when it is no longer known.
CI95=1.96                 # x the standard error = 95 % confidence interval (dline.std_error already includes Student t / 1.96)
CARD_D=('effective_d_h','card_d','card_vs_set','card_doubling','card_dose','card_dose_sd','card_basis')


class ScaleStuck(RuntimeError):
    """Samples arrive but the raw value does not move (frozen HX711, broken wire)."""


class ScaleSilent(OSError):
    """The port is open but no sample arrived for no_data_s (hung Arduino/HX711)."""

BOUNDS={'culture_volume_ml':(1.,10000.),'d_window_hours':(.25,48.)}     # values typed in the UI
LABEL={'culture_volume_ml':'Media scale: culture volume for D','d_window_hours':'Media scale: averaging time'}   # as on the card
def _bounded(value,name,lo,hi):
    v=float(value)
    if not math.isfinite(v) or not lo<=v<=hi:
        raise ValueError(f'"{LABEL[name]}" must be a number between {lo:g} and {hi:g}, got {value}. Nothing was changed.')
    return v

# Always with the fraction: Pioreactor's charts cannot read a time without one, and one such point blanks the whole chart.
def utc():return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z')

def utc_of(mono):
    """Wall-clock UTC of a time.monotonic() instant (dose times are kept monotonic)."""
    dt=datetime.now(timezone.utc)-timedelta(seconds=time.monotonic()-mono)
    return dt.isoformat(timespec='microseconds').replace('+00:00','Z')


class GravimetricFeed(BackgroundJobContrib):
    """Threads:
    - paho network thread: _on_pwm, _on_dose, _on_bioreactor, _on_automation and the
      set_* setters (Pioreactor calls set_<name> from the MQTT callback);
    - reader thread: serial samples, finalization, publishing.
    Every DoseEngine access holds self._lock. Event times are read BEFORE taking the
    lock, so waiting for a finalize (tens of ms) does not shift pump timestamps.

    Pioreactor's BackgroundJob publishes a published setting on EVERY assignment
    (retained MQTT + job-manager DB write) and crashes if one is assigned before
    super().__init__(). So: internal state first, super().__init__(), then the
    published settings; frequently changing values are assigned only when they change
    or at most every display_interval_s.
    """
    job_name='gravimetric_feed'
    ROLE='media';EVENT='add_media';SIGN=1.        # GravimetricWaste (waste.py) is the same job on the waste bottle
    # What the UI card shows is ready-made text (card_*): the card has no room for explanations, so the
    # units, the +- and the comparison are part of the name or the value. ui/jobs/gravimetric_feed.yaml
    # lists the same keys; every key that is not settable is also locked there (editable: false).
    published_settings={
      'card_status':{'datatype':'string','settable':False},
      'card_set_d':{'datatype':'string','settable':False},
      'card_d':{'datatype':'string','settable':False},
      'card_vs_set':{'datatype':'string','settable':False},
      'card_doubling':{'datatype':'string','settable':False},
      'card_dose':{'datatype':'string','settable':False},
      'card_dose_sd':{'datatype':'string','settable':False},
      'card_basis':{'datatype':'string','settable':False},
      'card_weight':{'datatype':'string','settable':False},
      'd_window_hours':{'datatype':'float','unit':'h','settable':True},
      'culture_volume_ml':{'datatype':'float','unit':'mL','settable':True},
      'reservoir_reset':{'datatype':'boolean','settable':True},
      # not on the card; numbers for experiment profiles and scripts
      'effective_d_h':{'datatype':'float','unit':'1/h','settable':False},
      'set_d_h':{'datatype':'float','unit':'1/h','settable':False},
      'measurement_status':{'datatype':'string','settable':False},
    }
    def __init__(self,unit,experiment,config_path=None):
        # ---- internal state only (nothing from published_settings before super) ----
        path,note=resolve(config_path or config.get(f'{self.job_name}.config','settings_path',fallback=None),role=self.ROLE)
        self._cfg_path=str(path);self.config_note=note
        d=load(self._cfg_path)
        self.cfg=d
        cal=Cal(float(d['zero_counts']),float(d['counts_per_g']),float(d.get('density_g_ml',1.0)),float(d['culture_volume_ml']))
        num=lambda k,v:float(d.get(k,v))
        self.engine=DoseEngine(cal,settle_s=num('settle_s',15),guard_s=num('guard_s',5),min_plateau_s=num('min_plateau_s',60),
            window_hours=num('window_hours',12),min_events=int(d.get('min_events',5)),max_uncertainty_pct=num('max_uncertainty_pct',10),
            outlier_sigma=num('outlier_sigma',6),outlier_floor_g=num('outlier_floor_g',.03),min_inlier_fraction=num('min_inlier_fraction',.7),
            max_fit_residual_sd_g=num('max_fit_residual_sd_g',.06),disturbance_step_g=num('disturbance_step_g',.15),
            persistent_step_points=int(d.get('persistent_step_points',5)),history_hours=num('history_hours',6),step_qc_g=num('step_qc_g',.1))
        self.engine.pump_merge_s=float(d.get('pump_merge_s',30))
        self.engine.defer_finalize=True     # fits run on the reader thread, not in the MQTT callback
        from .configuration import media_channel_from_pwm
        self.media_channel,self._channel_note,err=media_channel_from_pwm(config,d.get('media_channel'),self.ROLE)
        if err:raise ValueError(err)
        if same_port(d['serial_port'],other_scale_port(self.ROLE)):raise ValueError(f"the media scale and the waste scale are both set to {d['serial_port']}: calibrate the {self.ROLE} scale again with both connected")
        self.no_data_s=float(d.get('no_data_s',30))
        # a live HX711 at 10 Hz moves by tens of counts; a raw value that
        # stays within stuck_counts for stuck_s is a fault, not a reservoir at rest
        self.stuck_s=float(d.get('stuck_s',60));self.stuck_counts=float(d.get('stuck_counts',2))
        self.engine.min_signal_sd_g=float(d.get('min_signal_sd_g',2e-4))
        self.engine.low_delivery_frac=float(d.get('low_delivery_frac',.6))   # 0 = off
        self.engine.line_fill_s=3600*float(d.get('line_fill_h',12))
        self.engine.low_delivery_n=int(d.get('low_delivery_n',5));self.engine.low_delivery_min=int(d.get('low_delivery_min',3))
        self._receiving=True
        self._lock=threading.RLock()
        # raw counts -> grams from Pioreactor's active 'media_scale' calibration
        # when it was made on THIS scale (device_id), else config.json
        from . import calibration as _calm
        active=_calm.load_active(f'{self.ROLE}_scale')
        self._conv,self._conv_warning=_calm.choose_conversion(d,active)
        self._cal_load_error=_calm.LOAD_ERROR
        self._oor_reported=0
        # culture volume: 'bioreactor' (default) follows Pioreactor's retained
        # bioreactor/efflux_tube_volume_ml (the volume the UI divides by for the
        # chemostat D); the config value is a fallback until it arrives.
        # A value typed in the UI is kept for THIS experiment only (state.json),
        # not written into config.json.
        self._volume_mode=str(d.get('culture_volume_source','bioreactor'))
        self._efflux_ml=None;self._current_volume_ml=None
        self._exchange_ml=None;self._duration_min=None;self._automation=None
        # set-point changes (exchange volume / interval / automation)
        self._last_set=None;self._sp_pending=None;self.setpoint_debounce_s=10.
        # pump timing: PWM channel_dc; until a PWM message is seen, add_media dosing_events
        self._pwm_seen=False;self._ev_last=None;self._last_pump=None
        self._stop=threading.Event();self._serial=None;self._thread=None
        self._next_summary=0.;self._next_weight=0.;self._next_display=0.;self._last_summary_t=None;self._next_color=0.
        self._line_shown=False;self._last_point=None;self._delivery=None;self._delivery_shown=False;self._last_delivery=None;self._feed_state=None;self._mass=None
        self._last_weight_recorded=None;self._errors_next=1;self._bad_next=100;self._last_log=None
        # optional raw log (off unless raw_log_path is set): one row per wall-clock
        # second in the passive logger's summary_1s.csv format, so the offline M4 check
        # (gravi_common.load_logger) reads the job's own data. Never stops the job.
        self._raw_path=d.get('raw_log_path') or None;self._raw_f=None;self._raw_sec=None;self._raw_buf=[];self._raw_flush=0.
        # reservoir number and time of the last replacement survive a restart
        self._state_path=Path(self._cfg_path).with_name('state.json')
        self._history_path=Path(self._cfg_path).with_name('dose_history.json');self._restored_without_set=False
        st=self._load_state(experiment)
        try:res_n=max(1,int(st.get('reservoir_number',1)))
        except (TypeError,ValueError):res_n=1           # a damaged state file never stops the job
        manual=st.get('culture_volume_ml_manual')
        try:manual=_bounded(manual,'culture_volume_ml',*BOUNDS['culture_volume_ml']) if manual is not None else None
        except (TypeError,ValueError):manual=None      # damaged/inf value in state.json: ignore, never fatal
        if manual is not None:
            self._volume_mode='manual';cal.culture_volume_ml=manual
        super().__init__(unit=unit,experiment=experiment,plugin_name=PLUGIN)
        # ---- published settings (each assignment publishes) ----
        for k in CARD_D:setattr(self,k,None)
        self.card_weight=None;self.set_d_h=None;self.card_set_d=None
        self.measurement_status='starting';self.card_status='Starting'
        self.reservoir_number=res_n;self.reservoir_reset=False
        self.culture_volume_ml=cal.culture_volume_ml;self.d_window_hours=self.engine.window_hours
        self.volume_source='manual' if self._volume_mode=='manual' else 'config_fallback'
        self._deviation_reported=bool(st.get('deviation_reported'))
        if self._channel_note:self.logger.warning(self._channel_note)
        self.logger.info(f'{self.ROLE} pump: PWM channel {self.media_channel}; scale calibration: {self._conv.source}')
        if self._conv_warning:self.logger.warning(self._conv_warning)
        if self._cal_load_error:self.logger.warning(f'{self._cal_load_error}; using {self._conv.source}')
        sp=str(d.get('serial_port',''))
        if sp.startswith('/dev/serial/by-path/'):
            # two kits can have the same USB serial number (identical by-id names); by-path follows the socket
            self.logger.info(f'serial_port {sp!r} is a by-path name: it follows the USB socket, so keep the scale in the same socket')
        elif not is_stable_path(sp):
            self.logger.warning(f"serial_port {sp!r} is not a /dev/serial/by-id/ path: "
                                'after a USB re-enumeration the job cannot find the scale again (preflight lists the by-id name)')
        last_res=st.get('last_reservoir_utc')
        if last_res:
            try:
                age=(datetime.now(timezone.utc)-datetime.fromisoformat(last_res.replace('Z','+00:00'))).total_seconds()
                with self._lock:
                    if age>=0:self.engine.new_bottle_t=time.monotonic()-age
                    if 0<=age<self.engine.line_fill_s:self.engine._last_reservoir_t=time.monotonic()-age
            except ValueError:pass
        # no summary before the retained dosing settings had time to arrive: it would say 'no set D'
        self._first_summary=time.monotonic()+self.setpoint_debounce_s+5
        self._restore_history()
        # The dosing setting of the last recorded change: a change made while the job was off, or in its
        # last seconds, is then seen and recorded at this start like any other.
        s=self._saved_set(st)
        if s:self._last_set=s;self._restored_without_set=False

    # ------------------------------------------------------------------ dose history
    def _history_key(self):
        return [self.unit,self.experiment,str(self._conv.source),float(self.cfg['counts_per_g']),float(self.engine.cal.density_g_ml)]
    def _restore_history(self):
        """D continues over a restart of the job (never fatal; see history.py)."""
        try:data=json.loads(self._history_path.read_text())
        except FileNotFoundError:return
        except Exception:data=None
        now=time.monotonic()
        doses,last_set,why=_history.restore(data,now,time.time(),self._history_key())
        what='D' if self.ROLE=='media' else 'The waste rate'
        if not doses:self.logger.info(f'{what} starts from new doses: {why}.');return
        with self._lock:
            self.engine.doses.extend(doses)
            # a different set D in the retained dosing settings now restarts D, as in a running job
            self._last_set=last_set;self._restored_without_set=last_set is None
        self._next_summary=now+self.setpoint_debounce_s+5     # after those retained messages
        self.logger.info(f'{what} continues from before the restart: {why}.')
    def _save_history(self):
        try:
            with self._lock:data=_history.snapshot(self.engine,time.monotonic(),time.time(),self._history_key(),self._last_set)
            save(data,self._history_path)
        except Exception as e:self._log_once('warning',f'could not save {self._history_path}: {e}')

    # ------------------------------------------------------------------ state file
    def _load_state(self,experiment):
        """Per-experiment state; never fatal (a damaged file only restarts the count)."""
        try:st=json.loads(self._state_path.read_text())
        except Exception:return {}
        e=st.get('experiments',{}).get(experiment,{}) if isinstance(st,dict) else {}
        return e if isinstance(e,dict) else {}
    @staticmethod
    def _saved_set(st):
        """(automation, exchange mL, interval min) of the last recorded set D, or None."""
        s=st.get('set')
        ok=isinstance(s,list) and len(s)==3 and isinstance(s[0],str) and all(isinstance(v,(int,float)) and not isinstance(v,bool) and 0<v<float('inf') for v in s[1:])
        return (s[0],float(s[1]),float(s[2])) if ok else None
    def _save_state(self,**updates):
        """Merge updates into this experiment's entry of state.json (never fatal)."""
        with SAVE_LOCK:self._merge_state(updates)
    def _merge_state(self,updates):
        st={}
        try:st=json.loads(self._state_path.read_text())
        except Exception:pass
        if not isinstance(st,dict):st={}
        exps=st.setdefault('experiments',{})
        e=exps.get(self.experiment) if isinstance(exps.get(self.experiment),dict) else {}
        e.update(updates);exps[self.experiment]=e
        try:save(st,self._state_path)
        except Exception as ex:self.logger.warning(f'could not save {self._state_path}: {ex}')

    # ------------------------------------------------------------------ MQTT side
    def start_passive_listeners(self):
        p=f'pioreactor/{self.unit}/{self.experiment}'
        self.subscribe_and_callback(self._on_pwm,[f'{p}/pwms/channel_dc',f'{p}/pwms/dc'],allow_retained=True)
        self.subscribe_and_callback(self._on_dose,f'{p}/dosing_events',allow_retained=False)
        # read-only: retained values published by Pioreactor itself
        self.subscribe_and_callback(self._on_bioreactor,[f'{p}/bioreactor/efflux_tube_volume_ml',f'{p}/bioreactor/current_volume_ml'],allow_retained=True)
        self.subscribe_and_callback(self._on_automation,[f'{p}/dosing_automation/exchange_volume_ml',f'{p}/dosing_automation/duration',f'{p}/dosing_automation/automation_name'],allow_retained=True)

    def _set(self,name,value):
        """Assign a published setting only when it changes (each assignment is a
        retained MQTT publish and a job-manager DB write)."""
        if self.__dict__.get(name,object())!=value or name not in self.__dict__:
            setattr(self,name,value)

    @staticmethod
    def _value(payload):
        """26.11+: {"timestamp":..,"value":x}; older: bare number. None if empty/invalid."""
        if payload is None:return None
        if isinstance(payload,(bytes,bytearray)):payload=payload.decode('utf-8','replace')
        s=str(payload).strip()
        if not s:return None
        try:x=json.loads(s)
        except Exception:x=s
        if isinstance(x,dict):x=x.get('value')
        if x is None or isinstance(x,(bool,list,dict)):return None
        if isinstance(x,str):
            try:x=float(x)
            except ValueError:return x
        v=float(x)
        return v if v==v and v not in (float('inf'),float('-inf')) else None

    def _apply_volume(self):
        if self._volume_mode!='manual' and self._efflux_ml is not None and self._efflux_ml>0:
            with self._lock:
                changed=self.engine.cal.culture_volume_ml!=self._efflux_ml;self.engine.cal.culture_volume_ml=self._efflux_ml
            if changed:self._recompute_d()
            self._set('culture_volume_ml',self._efflux_ml);self.volume_source='bioreactor/efflux_tube_volume_ml'
        self._update_set_d()

    def _on_bioreactor(self,msg):
        v=self._value(msg.payload)
        if not isinstance(v,float):v=None
        if str(msg.topic).endswith('/efflux_tube_volume_ml'):self._efflux_ml=v;self._apply_volume()
        else:self._current_volume_ml=v

    def _on_automation(self,msg):
        v=self._value(msg.payload);k=str(msg.topic).rsplit('/',1)[1]
        if k=='automation_name':self._automation=v.strip() if isinstance(v,str) and v.strip() else None   # '' = stopped
        elif k=='exchange_volume_ml':self._exchange_ml=v if isinstance(v,float) else None
        elif k=='duration':self._duration_min=v if isinstance(v,float) else None
        self._update_set_d()

    def _update_set_d(self):
        """The D the Pioreactor UI shows for a chemostat: exchange*(60/duration)/volume."""
        vol=self.engine.cal.culture_volume_ml
        if (self._automation in (None,'chemostat') and self._exchange_ml and self._duration_min and self._duration_min>0 and vol and vol>0):
            sd=self._exchange_ml*(60/self._duration_min)/vol
        else:sd=None
        self._set('set_d_h',sd);self._set('card_set_d',None if sd is None else f'{sd:.4f}')
        self._check_setpoint()

    def _check_setpoint(self):
        """The operator changed the dosing (exchange volume, interval or
        automation) - the pumped rate changes, so the D window starts again and the
        change is recorded with the old and new set D and the last measured D. The
        culture volume is not part of it (it rescales D, not the pumped rate).
        Pioreactor publishes exchange volume and duration separately, so changes
        within setpoint_debounce_s form one event (published by _flush_setpoint)."""
        # Nothing is compared while the automation is unknown or stopped (None), and
        # only a different automation or a different pumped rate (exchange/duration)
        # is a change. A single message that keeps the rate is no change; changing BOTH
        # (e.g. 0.5 mL/20 min -> 1.0 mL/40 min) passes through a different rate between
        # the two messages and restarts D (conservative).
        cur=(self._automation,self._exchange_ml,self._duration_min)
        if None in cur or not cur[2]>0:return           # automation off / not known yet: nothing to compare
        with self._lock:
            prev=self._last_set;self._last_set=cur
            if prev is None and self._restored_without_set:
                self._restored_without_set=False;self.engine.rate_changed(time.monotonic())   # the earlier doses' set D is unknown
            if prev is None:self._save_state(set=list(cur));return
            if prev==cur:return
            rel=lambda a,b:abs(a-b)>1e-6*max(abs(a),abs(b),1e-9)
            if not (prev[0]!=cur[0] or rel(prev[1]/prev[2],cur[1]/cur[2])):return
            now=time.monotonic()
            self.engine.rate_changed(now)
            self._setpoint_pending(prev,now)
        for k in CARD_D:self._set(k,None)
        self._status('setpoint_changed','Set D changed');self._report_deviation(False);self._hide_line(utc());self._hide_delivery(utc())
        self._next_summary=now+self.setpoint_debounce_s+1

    def _setpoint_pending(self,prev,now):
        """Open or extend the pending set-point event (called with self._lock held;
        _flush_setpoint takes the same lock)."""
        if self._sp_pending is None:
            vol=self.engine.cal.culture_volume_ml
            # a set D exists only for a chemostat (as Pioreactor's UI shows it)
            old_d=prev[1]*(60/prev[2])/vol if prev[0]=='chemostat' and prev[2] and vol else None
            self._sp_pending={'t':now,'timestamp':utc(),'previous_set_d_h':old_d,'previous_exchange_volume_ml':prev[1],
                'previous_duration_min':prev[2],'previous_automation':prev[0],
                'last_effective_d_h':self.effective_d_h,'last_d_uncertainty_pct':getattr(self,'_last_uncertainty',None)}
        self._sp_pending['t_last']=now

    def _flush_setpoint(self,now):
        with self._lock:
            p=self._sp_pending
            if p is None or now-p['t_last']<self.setpoint_debounce_s:return None
            self._sp_pending=None
            a,x,dur=self._last_set;self._save_state(set=[a,x,dur])
        rec={k:v for k,v in p.items() if k not in ('t','t_last')}
        rec.update({'new_set_d_h':self.set_d_h,'exchange_volume_ml':x,'duration_min':dur,'automation':a,
                    'culture_volume_ml':self.engine.cal.culture_volume_ml})
        return rec

    def on_ready(self):
        if self._thread is None:
            self._thread=threading.Thread(target=self._reader,daemon=True);self._thread.start()
    def on_ready_to_sleeping(self):
        # Pioreactor gives every job a Pause button; doses go on, so not weighing them would only lose data
        self.logger.info('Pause does not stop the scale: it keeps measuring. Use Stop to end the measurement.')
    def on_disconnected(self):
        # only signal; the reader closes its own port (closing it from this
        # thread raced the reader's os.read). Wait briefly so the reader can publish
        # its last dose before Pioreactor shuts the MQTT clients down.
        self._stop.set()
        t=self._thread
        if t is not None and t is not threading.current_thread():t.join(timeout=5)

    def _on_pwm(self,msg):
        now=time.monotonic()
        try:d=json.loads(msg.payload)
        except Exception:return
        on=None
        try:
            if isinstance(d,dict) and 'channels' in d:
                on=float((d['channels'] or {}).get(self.media_channel,0))>0
            elif isinstance(d,dict):
                key=str(self.cfg.get('legacy_gpio',''))   # legacy topic is keyed by GPIO
                if key:on=float(d.get(key,0))>0
        except (TypeError,ValueError,AttributeError):return
        if on is None:return
        with self._lock:
            if not self._pwm_seen:
                self._pwm_seen=True
                if self.engine.active is not None and self._ev_last is not None:
                    self.engine.pump(self._ev_last,False)   # close an event-opened run
            # The first message is the state the broker kept (a pump already on is no start). In a new
            # experiment nothing was kept: the first message is then live, and 'on' is the first dose.
            if self._last_pump is None:self._last_pump=on and getattr(msg,'retain',True)
            if on!=self._last_pump:
                self.engine.pump(now,on);self._last_pump=on
                if on:self._cycle_ended(now)
        self.pump_timing='pwm'

    def set_reservoir_reset(self,value):
        # momentary action: True triggers, the setting returns to False
        trigger=value.strip().lower() in ('1','true','yes','on') if isinstance(value,str) else bool(value)
        if not trigger:
            self._set('reservoir_reset',False);return
        now=time.monotonic();ts=utc()
        with self._lock:
            before=self._last_weight_recorded
            after=self.engine.recent_mass(now,5.)          # median of the last 5 s, not one raw sample
            abandoned=self.engine.reservoir_replaced(now)
            old=self._collect_doses()               # published with the OLD reservoir number
        self._emit(old)
        self.reservoir_number=self.reservoir_number+1
        self._save_state(reservoir_number=self.reservoir_number,last_reservoir_utc=ts)
        self._status('bottle_changed','Bottle changed')
        self._next_weight=0.
        self._publish_record('reservoir_event',{'timestamp':ts,'reservoir_number':self.reservoir_number,'reason':'manual_replacement','previous_recorded_mass_g':before,'new_mass_g':None if after is None else round(after,5),'abandoned_events':abandoned})
        self._set('reservoir_reset',False)

    def _auto_reservoir_event(self,ev):
        """Bottle refilled/swapped (+>= 20 g against the level before it
        was lifted) or lifted and put back, without the UI button. The engine already
        abandoned pending doses; here the event is recorded and, for a refill, the
        reservoir number advances."""
        refill=ev['kind']=='refill'
        if refill:
            self.reservoir_number=self.reservoir_number+1
            self._save_state(reservoir_number=self.reservoir_number,last_reservoir_utc=utc_of(ev['t']))
        self._status('bottle_changed','Bottle changed')
        self._publish_record('reservoir_event',{'timestamp':utc_of(ev['t']),'reservoir_number':self.reservoir_number,
            'reason':{'refill':'detected_refill','lift':'detected_lift'}.get(ev['kind'],'detected_swap_after_reset'),'previous_recorded_mass_g':round(ev['previous_level_g'],3),
            'new_mass_g':round(ev['new_level_g'],3),'abandoned_events':None})
        self.logger.info({'refill':'Media bottle change detected.','lift':'Media bottle was lifted and put back.'}.get(ev['kind'],'Media bottle put in place.'))

    # Everything D depends on asks for a new D at once; the regular summary is every publish_interval_s.
    RECOMPUTE_S=1.;DOSE_RECOMPUTE_S=30.;DOSE_RECOMPUTE_MIN_S=60.
    def _recompute_d(self,delay=RECOMPUTE_S):
        """The next summary runs `delay` s from now (one for several changes in a row). Before the
        first summary nothing is brought forward: it waits for Pioreactor's retained settings."""
        with self._lock:
            if self._last_summary_t is not None:self._next_summary=min(self._next_summary,time.monotonic()+delay)

    def _cycle_ended(self,now):
        """A pump start ends the dosing cycle before it, so D can move. Not in that same second: only
        Pioreactor's dosing event says whether this run is a dose or a pump calibration (a calibration
        taken for a dose cuts the cycle and gave D 11 % too high). At most once a minute."""
        if self._last_summary_t is not None:
            self._next_summary=min(self._next_summary,max(now+self.DOSE_RECOMPUTE_S,self._last_summary_t+self.DOSE_RECOMPUTE_MIN_S))

    def _persist_cfg(self,**updates):
        """Write ONLY these keys into the loaded file as it is now (a
        whole-file rewrite from the start-up copy undid a calibration made meanwhile)."""
        self.cfg.update(updates)
        try:update_keys(self._cfg_path,updates)
        except Exception as e:self.logger.warning(f'could not save {self._cfg_path}: {e}')
    def set_culture_volume_ml(self,value):
        """A positive value: fixed manual volume for THIS experiment (kept in state.json).
        0, a negative value or 'auto': follow Pioreactor's efflux volume again."""
        if isinstance(value,str) and value.strip().lower() in ('auto','bioreactor',''):v=0.
        else:v=float(value)
        if not math.isfinite(v):raise ValueError(f'"{LABEL["culture_volume_ml"]}" must be a number, or 0 to follow Pioreactor. Nothing was changed.')
        if v<=0:
            self._volume_mode='bioreactor';self._save_state(culture_volume_ml_manual=None)
            self.volume_source='config_fallback'
            if self._efflux_ml is None:
                with self._lock:self.engine.cal.culture_volume_ml=float(self.cfg['culture_volume_ml'])
                self._recompute_d()
                self._set('culture_volume_ml',float(self.cfg['culture_volume_ml']))
            self._apply_volume();return
        v=_bounded(v,'culture_volume_ml',*BOUNDS['culture_volume_ml'])
        self._volume_mode='manual';self._save_state(culture_volume_ml_manual=v)
        with self._lock:self.engine.cal.culture_volume_ml=v
        self._recompute_d()
        self.volume_source='manual';self._set('culture_volume_ml',v)
        self._update_set_d()
    def set_d_window_hours(self,value):
        v=_bounded(value,'d_window_hours',*BOUNDS['d_window_hours'])
        with self._lock:
            self.engine.window_hours=v;self.engine.history_s=max(self.engine.history_s,v*3600+3600)
        self._recompute_d();self._persist_cfg(window_hours=v);self._set('d_window_hours',v)

    def _on_dose(self,msg):
        now=time.monotonic()
        try:d=json.loads(msg.payload)
        except Exception:return
        if not isinstance(d,dict) or d.get('event')!=self.EVENT:return
        # pump calibration runs are not culture doses (Pioreactor's own monitor skips them too).
        # in PWM timing the run was already opened from channel_dc - mark it
        # so it is left out of D (it went into a beaker, not the culture)
        src=str(d.get('source_of_event') or '')
        if src.startswith('pump_calibration'):
            with self._lock:
                if self._pwm_seen and self.engine.exclude_run(now,'pump_calibration'):
                    self._log_once('info','This media pump run was a pump calibration: not counted as a dose.')
            return
        try:ml=float(d.get('volume_change'))
        except Exception:return
        if not math.isfinite(ml) or ml<0:
            self._log_once('warning',f'ignored dosing_events {self.EVENT} with volume_change={d.get("volume_change")!r}');return
        opened=False
        with self._lock:
            if not self._pwm_seen:
                # fallback timing: 26.x publishes add_media deltas ~0.05 s after the
                # pump starts and then every ~0.5 s; _close_event_run ends the run.
                if self.engine.active is None:self.engine.pump(now-.05,True);opened=True;self._cycle_ended(now)
                self._ev_last=now
            self.engine.reported(now,ml)
        if opened:self.pump_timing='dosing_events'

    event_run_gap_s=1.5
    def _close_event_run(self,now):
        with self._lock:
            if not self._pwm_seen and self.engine.active is not None and self._ev_last is not None and now-self._ev_last>self.event_run_gap_s:
                self.engine.pump(self._ev_last,False)

    # ------------------------------------------------------------------ the chart
    # The chart 'Effective dilution rate D'. Pioreactor names and colours a line by the unit, so the effective D is
    # published as the unit itself (the unit's colour) and the set D as '<unit> | Set D' (level 2 of the
    # topic). The history of both comes from the leader's view gravimetric_d_line_v2; these are the live
    # points. Never send null: the page has no null check and the whole chart goes blank until it is
    # reloaded (seen in the real UI). When D stops being shown, one point with the gap mark of
    # gravimetric_d_line_v2 is sent instead: the last D plus 0.0000005 (gravimetric_d.yaml draws no line there).
    @staticmethod
    def _finite(v):
        return v is not None and not isinstance(v,bool) and isinstance(v,(int,float)) and math.isfinite(v)

    def _chart_point(self,name,ts,v):
        self.publish(f'pioreactor/{name}/{self.experiment}/{self.job_name}/dilution',json.dumps({'timestamp':ts,'d_h':round(v,7)}),qos=0)
    def _hide_line(self,ts):
        if self._line_shown:self._chart_point(self.unit,ts,self._last_point[1]+5e-7);self._line_shown=False

    # The second chart, 'Pump delivery, % of set' (history: the view gravimetric_pump_delivery_line). The same two
    # rules: one line per unit, and a mark (the last value + 0.0005) where the line stops. All units share one 100 % line.
    SET_LINE='Set dose (100 %)'
    def _delivery_point(self,name,ts,v):
        self.publish(f'pioreactor/{name}/{self.experiment}/{self.job_name}/delivery',json.dumps({'timestamp':ts,'pct':round(v,4)}),qos=0)
    def _hide_delivery(self,ts):
        if self._delivery_shown:self._delivery_point(self.unit,ts,self._last_delivery[1]+5e-4);self._delivery_shown=False
    def _show_delivery(self,p,ts):
        if p is None:self._hide_delivery(ts);return
        p=(p[0],round(p[1],2))
        if p!=self._last_delivery or not self._delivery_shown:
            self._delivery_point(self.unit,utc_of(3600*p[0]),p[1]);self._delivery_point(self.SET_LINE,utc_of(3600*p[0]),100.)
        self._last_delivery=p;self._delivery_shown=True

    # ------------------------------------------------------------------ the card
    STATUS_TEXT={'ok':'Measuring','irregular':'Irregular doses','no_recent_good_dose':'No good doses','no_culture_volume':'Set the volume',
                 'scale_disconnected':'Scale unplugged','scale_no_data':'No scale data','scale_stuck':'Scale frozen','reader_error':'Scale error','starting':'Starting'}
    LINE_FILL_MAX=6            # more weak doses than this in a row after a bottle change: say it may be a clog

    def _status(self,code,text=None):
        self._set('measurement_status',code);self._set('card_status',text or self.STATUS_TEXT.get(code,code))

    def _status_text(self,r):
        """Card text of a summary: what is missing for a D, in a few words."""
        if r['status']=='collecting':
            need=r['hours_needed']
            if need is None:return 'Wait, first doses'      # no full cycle yet: up to the second dose
            if r['hours']<need-1e-3 and need<1:return f"Wait, {int(60*r['hours'])} of {60*need:.0f} min"
            if r['hours']<need-1e-3:return f"Wait, {r['hours']:.{0 if need>=10 else 1}f} of {round(need,1):g} h"
            return f"Wait, {r['doses']} of {self.engine.min_events} doses"
        if r['status']=='uncertain':
            u=r['uncertainty_pct'];return 'Uncertain' if u is None else f'Uncertain, \u00b1{CI95*u:.0f} %'
        return None

    def _feed_run(self):
        """(kind, number of doses, minutes) of the current run of weak or empty doses, or None."""
        run=[]
        for d in reversed(self.engine.doses):
            if d.excluded or d.reason=='pending':continue
            if d.reason in NOT_FOR_D:run.append(d)
            elif d.valid:break                  # a dose that could not be measured says nothing: the alarm stays
        if not run:return None
        filling=run[0].reason=='line_filling'
        if len(run)==1 and not filling:return None        # one weak dose is left out of D, but is no alarm
        kind='line_filling' if filling and len(run)<=self.LINE_FILL_MAX else 'low_feed'
        return kind,len(run),(time.monotonic()-run[-1].start)/60

    def _feed_status(self):
        """Card and log while the culture gets less than set. Returns True while it lasts."""
        with self._lock:x=self._feed_run()
        old=self._feed_state;self._feed_state=x[0] if x else None
        if x is None:
            if old:self.logger.info('The feed is back to normal.');self._recompute_d()
            return False
        kind,n,mins=x
        if kind!=old:
            if kind=='line_filling':self.logger.info('The line is filling after the bottle change: weak or empty doses are marked line_filling and left out of D.')
            else:self.logger.warning(f'LOW FEED: the culture gets less medium than set ({n} weak or empty doses in {mins:.0f} min). Check the bottle, the tubing and the media pump.')
        self._status(kind,f'Line filling ({n})' if kind=='line_filling' else f'LOW FEED ({n})')
        return True

    # One warning when D stays far from the set D over a whole averaging window. It says so once, and
    # again only after D came back to within half the limit or the set D changed.
    def _report_deviation(self,on):
        if on!=self._deviation_reported:self._deviation_reported=on;self._save_state(deviation_reported=on)
    def _check_deviation(self,r,sd):
        lim=float(self.cfg.get('deviation_warn_pct',10))
        if lim<=0 or r['status']!='ok' or not sd:return
        dev=100*(r['effective_d_h']/sd-1)
        if abs(dev)<lim/2:self._report_deviation(False)
        elif not self._deviation_reported and abs(dev)>=lim and abs(dev)>=3*r['uncertainty_pct'] and r['hours']>=.9*r['window_h']:
            self._report_deviation(True)
            self.logger.warning(f"The culture gets {abs(dev):.0f} % {'less' if dev<0 else 'more'} medium than set, over the last {r['hours']:.0f} h "
                                f"({r['mean_ml']:.3f} mL per dose). Calibrating the media pump again usually fixes it. The dosing itself was not changed.")

    def _show(self,r,sd):
        """Put one summary on the card."""
        ok=r['status']=='ok';d=r['effective_d_h'];u=r['uncertainty_pct'];n=r['doses']
        dec=4 if ok and d<1 else 3
        self._set('effective_d_h',round(d,6) if ok else None)
        # measured and target D in one field (user, 29.12). The +- is the 95 % confidence interval of the mean (user, 30.12); the
        # spread of the single doses is next to their number. No-break spaces: the card breaks the line only before the target.
        target=f'(target\u00a0{sd:.4f})' if sd else ''
        self._set('card_d',(f"{d:.{dec}f}\u00a0\u00b1\u00a0{d*CI95*u/100:.{dec}f} "+target).strip() if ok else f'\u2014 {target}' if target else None)
        self._set('card_vs_set',None if not sd else (f'{sd:.4f}'+(f' ({100*(d/sd-1):+.0f} %)' if ok else '')).replace('-','\u2212'))
        self._set('card_doubling',f'{math.log(2)/d:.1f} \u00b1 {math.log(2)/d*CI95*u/100:.1f}' if ok else None)
        ml=self._exchange_ml;enough=n>=3
        self._set('card_dose',(f"{r['mean_ml']:.3f}"+(f', set {ml:.3f}' if self._finite(ml) and ml>0 else '')) if enough else None)
        self._set('card_dose_sd',f"{r['sd_ml']:.3f}" if enough else None)
        h=r['hours'];part=f'{h:.0f} h' if r['window_h']>=1 else f'{60*h:.0f} min'   # less than the averaging time at first
        self._set('card_basis',(f'{n}' if n==r['doses_total'] else f"{n} of {r['doses_total']}")+f' doses in {part}'+(f" (dose\u00a0SD\u00a0{100*r['sd_ml']/r['mean_ml']:.0f}\u00a0%)" if enough and r['mean_ml']>0 else '') if r['doses_total'] else None)

    def _publish_record(self,suffix,rec):
        self.publish(f'pioreactor/{self.unit}/{self.experiment}/{self.job_name}/{suffix}',json.dumps(rec,separators=(',',':')),qos=1)

    # ------------------------------------------------------------------ reader thread
    def _log_once(self,level,msg):
        """Do not repeat the same log line on every reconnect attempt."""
        if msg!=self._last_log:
            getattr(self.logger,level)(msg);self._last_log=msg

    def _fault(self,status):
        """Scale not delivering data: say so, and clear every value that would otherwise stay on the
        screen as if it were current."""
        self._receiving=False                 # no summary/mass until data flows again
        self._status(status)
        for k in CARD_D+('card_weight',):self._set(k,None)
        self._mass=None;self._hide_line(utc());self._hide_delivery(utc())
        # the next summary after recovery is computed at once
        self._next_summary=0.;self._next_display=0.

    def _reader(self):
        first=float(self.cfg.get('reconnect_initial_s',2));backoff=first
        ceiling=float(self.cfg.get('reconnect_max_s',60))
        while not self._stop.is_set():
            try:
                with SerialJSON(self.cfg['serial_port'],115200,self.cfg['device_id']) as ser:
                    self._serial=ser
                    last_data=time.monotonic()
                    st_lo=st_hi=None;st_since=last_data;varied=False
                    while not self._stop.is_set():
                        samples=ser.read(.2)                      # outside the lock
                        now=time.monotonic()
                        if samples:
                            last_data=now
                            for s in samples:
                                if st_lo is None:st_lo=st_hi=s.raw;st_since=now
                                st_lo=min(st_lo,s.raw);st_hi=max(st_hi,s.raw)
                                if st_hi-st_lo>self.stuck_counts:
                                    st_lo=st_hi=s.raw;st_since=now;varied=True
                            if now-st_since>self.stuck_s:
                                raise ScaleStuck(f'raw value unchanged (+-{self.stuck_counts:g} counts) for {now-st_since:.0f} s: HX711 frozen or a wire is loose')
                            # recovered only when real (moving) data flows again
                            if varied:backoff=first
                            if not self._receiving and varied:
                                self._receiving=True
                                if self.measurement_status in ('scale_disconnected','reader_error','scale_no_data','scale_stuck'):
                                    self._log_once('info','The scale is delivering data again.');self._status('starting')
                        elif now-last_data>self.no_data_s:
                            # an Arduino/HX711 that hangs but stays enumerated
                            # never raises; close and reopen the port (this also resets a Nano)
                            raise ScaleSilent(f'no sample for {now-last_data:.0f} s (last sensor error: {ser.last_error})')
                        if self._raw_path and samples:self._raw_log(samples,ser)
                        self._process(ser,samples)
            except Exception as e:
                if self._stop.is_set():break
                status=('scale_no_data' if isinstance(e,ScaleSilent) else
                        'scale_stuck' if isinstance(e,ScaleStuck) else
                        'scale_disconnected' if isinstance(e,OSError) else 'reader_error')
                self._fault(status)
                what={'scale_disconnected':'The scale is not connected: check its USB cable','scale_no_data':'The scale sends no data: check its USB cable',
                      'scale_stuck':'The scale is frozen: check the wires of the load cell'}.get(status,'Problem reading the scale')
                self._log_once('error',f'{what}. No doses are measured until it is back; trying again every minute. ({type(e).__name__}: {e})')
                self._stop.wait(backoff);backoff=min(backoff*2,ceiling)
        # job stopping: the last completed dose would otherwise never be recorded
        try:
            with self._lock:
                self.engine.finalize_due()
                self.engine.finalize_tail(time.monotonic())
                out=self._collect_doses()
            self._emit(out)
        except Exception as e:
            self.logger.warning(f'could not finalize the last dose at stop: {e}')
        self._raw_close()

    # ------------------------------------------------------------------ raw log
    RAW_HEADER='unix_time,iso_time,n,mean_raw,median_raw,sd_raw,min_raw,max_raw,seq_gaps,bad_lines\n'

    def _raw_row(self,sec,vals,ser):
        n=len(vals);m=sum(vals)/n;s=sorted(vals)
        med=s[n//2] if n%2 else (s[n//2-1]+s[n//2])/2
        sd=(sum((v-m)**2 for v in vals)/(n-1))**.5 if n>1 else 0.
        iso=time.strftime('%Y-%m-%dT%H:%M:%S',time.localtime(sec))
        return f'{sec},{iso},{n},{m:.3f},{med:.1f},{sd:.3f},{s[0]},{s[-1]},{ser.seq_gaps},{getattr(ser,"bad_lines",0)}\n'

    def _raw_log(self,samples,ser):
        """Wall-clock seconds (time.time(), NTP) like the passive logger; samples of one
        read are stamped with the read time. Any error: one warning, raw log off."""
        try:
            if self._raw_f is None:
                p=Path(self._raw_path).expanduser();p.parent.mkdir(parents=True,exist_ok=True)
                new=not p.exists() or p.stat().st_size==0
                self._raw_f=open(p,'a',encoding='utf-8')
                if new:self._raw_f.write(self.RAW_HEADER)
            sec=int(time.time())
            if self._raw_sec is not None and sec!=self._raw_sec and self._raw_buf:
                self._raw_f.write(self._raw_row(self._raw_sec,self._raw_buf,ser));self._raw_buf=[]
            self._raw_sec=sec;self._raw_buf.extend(s.raw for s in samples)
            if time.monotonic()>=self._raw_flush:self._raw_f.flush();self._raw_flush=time.monotonic()+10
        except Exception as e:
            self.logger.warning(f'raw log disabled ({type(e).__name__}: {e}); measurement continues')
            self._raw_path=None;self._raw_close()

    def _raw_close(self):
        try:
            if self._raw_f is not None:self._raw_f.close()
        except Exception:pass
        self._raw_f=None

    # ------------------------------------------------------------------ measuring
    def _collect_doses(self):
        """New dose records (caller holds the lock); published by _emit() after the lock is released.
        timestamp = the pump start (UTC), so the rows join Pioreactor's dosing_events."""
        out=[]
        for d in self.engine.doses:
            if getattr(d,'published',False) or d.reason=='pending':continue
            out.append({'timestamp':utc_of(d.start),'valid':bool(d.valid),'reason':d.reason,'measured_ml':d.measured_ml if d.valid else None,
                'reported_ml':d.reported_ml,'noise_g':d.noise_g,'pump_s':(d.stop-d.start if d.stop else None),
                'pre_duration_s':d.pre_duration_s,'post_duration_s':d.post_duration_s,'rejected_fraction':d.rejected_fraction,
                'pre_n':d.pre_n,'post_n':d.post_n,'reservoir_number':self.reservoir_number,'step_shift_s':d.m4_shift_s})
            d.published=True
        return out

    def _emit(self,doses):
        for rec in doses:self._publish_record('dose',rec)
        if doses:self._feed_status();self._save_history()

    def _process(self,ser,samples):
        conv=self._conv;r=None;records=[];mass=None
        with self._lock:
            for s in samples:self.engine.add_mass(s.t_monotonic,self.SIGN*conv.grams(s.raw))
            now=time.monotonic()
            self._close_event_run(now)
            self.engine.finalize_due()                    # the fits run here, not on the MQTT thread
            if now>=self._next_display and self._receiving:
                mass=self.engine.recent_mass(now,5.);self._next_display=now+float(self.cfg.get('display_interval_s',5))
                if mass is not None:mass*=self.SIGN;self._mass=mass
            if now>=self._next_weight and self._receiving and self._mass is not None:
                stable=self.engine.stable_mass(now,float(self.cfg.get('weight_stability_window_s',60)))
                if stable is not None:
                    stable=round(self.SIGN*stable,5);self._last_weight_recorded=stable
                    records.append(('weight',{'timestamp':utc(),'mass_g':stable,'reservoir_number':self.reservoir_number}))
                self._next_weight=now+float(self.cfg.get('weight_interval_s',300))
            auto=self.engine.auto_reservoir;self.engine.auto_reservoir=[]
            doses=self._collect_doses()
            if now>=max(self._next_summary,self._first_summary) and self._receiving:
                self.engine.flush();r=self.engine.summary(now);sd=self.set_d_h;end=self.engine.last_cycle_end()
                self._delivery=self.engine.delivery(now,self._exchange_ml)
                self._next_summary=now+float(self.cfg.get('publish_interval_s',900));self._last_summary_t=now
        for ev in auto:self._auto_reservoir_event(ev)
        sp=self._flush_setpoint(now)
        if sp is not None:
            records.append(('setpoint_event',sp));f=lambda v:'none' if v is None else f'{v:.4f} 1/h'
            self.logger.info(f"Set D changed from {f(sp['previous_set_d_h'])} to {f(sp['new_set_d_h'])}: effective D starts again from here.")
        # ---- everything below publishes, outside the lock ----
        if mass is not None:self._set('card_weight',f'{mass:.1f}')
        for suffix,rec in records:self._publish_record(suffix,rec)
        self._emit(doses)
        if sp is not None:self._save_history()
        oor=getattr(conv,'out_of_range',0)
        if oor>self._oor_reported:
            if self._oor_reported==0:
                self.logger.warning(f'The bottle is outside the calibrated range of {conv.source}: converting with a straight line beyond it; recalibrate over the full bottle range.')
            self._oor_reported=oor
        if r is not None:self._summary(r,sd,end,ser)
        if now>=self._next_color and self.ROLE=='media':
            self._publish_record('chart_color',{'timestamp':utc()});self._next_color=now+3600

    def _summary(self,r,sd,end,ser):
        ts=utc();ok=r['status']=='ok'
        self._last_uncertainty=r['uncertainty_pct'] if ok else None
        self._show(r,sd)
        if not self._feed_status():self._status(r['status'],self._status_text(r))
        self._check_deviation(r,sd)
        if self._finite(sd) and sd>0:self._chart_point(f'{self.unit} | Set D',ts,round(sd,5))
        if ok and end is not None:
            p=(end,round(r['effective_d_h'],5))
            if p!=self._last_point or not self._line_shown:self._chart_point(self.unit,utc_of(end),p[1])
            self._last_point=p;self._line_shown=True
        elif not ok:self._hide_line(ts)
        self._show_delivery(self._delivery,ts)
        e=self.engine
        self._publish_record('d_summary',{'timestamp':ts,'status':r['status'],'effective_d_h':r['effective_d_h'],'d_uncertainty_pct':r['uncertainty_pct'],
            'set_d_h':sd,'mean_dose_ml':r['mean_ml'],'dose_sd_ml':r['sd_ml'],'set_dose_ml':self._exchange_ml,'doses_used':r['doses'],'doses_total':r['doses_total'],
            'hours_used':r['hours'],'window_hours':e.window_hours,'min_doses':e.min_events,'max_uncertainty_pct':e.max_uncertainty_pct,
            'culture_volume_ml':e.cal.culture_volume_ml,'volume_source':self.volume_source,'density_g_ml':e.cal.density_g_ml})
        bad=getattr(ser,'bad_lines',0)
        # a corrupted line now and then costs nothing (~10 readings a second): say so at 1, 10, 100... only
        if ser.error_count>=self._errors_next:
            self.logger.warning(f'The scale reported {ser.error_count} sensor errors since the start (last: {ser.last_error}).')
            self._errors_next=10*ser.error_count
        if bad>=self._bad_next:
            self.logger.info(f'{bad} corrupted readings from the scale since the start; they are skipped.');self._bad_next=10*bad


@run.command(name='gravimetric_feed')
@click.option('--config-path',default=None)
def click_gravimetric_feed(config_path=None):
    unit=get_unit_name();exp=get_assigned_experiment_name(unit)
    with GravimetricFeed(unit,exp,config_path) as job:job.block_until_disconnected()
