from pathlib import Path
import json, math, os, shutil, threading
# Pioreactor's web server runs as www-data (home /var/www) and gets the real folder in
# DOT_PIOREACTOR; without it a scale calibration could not be started from the UI.
STORAGE=Path(os.environ.get('DOT_PIOREACTOR') or Path.home()/'.pioreactor')/'storage'
DEFAULT=STORAGE/'gravimetric_feed/config.json'
# Early development builds kept the per-unit calibration here. It is read and copied, never moved or deleted.
LEGACY=[STORAGE/'gravimetric_feed_handoff/config.json']
WASTE=STORAGE/'gravimetric_waste/config.json'     # the optional second scale, under the waste bottle
REQUIRED=['serial_port','device_id','zero_counts','counts_per_g','culture_volume_ml','density_g_ml']


def role_of(device):
    """'waste' for the waste scale's calibration device, else 'media'."""
    return 'waste' if str(device).startswith('waste') else 'media'


def resolve(configured=None,default=None,legacy=None,role='media'):
    """Which calibration file to use: (path, note).

    1. an explicit path that exists (CLI --config-path or config.ini) wins;
    2. otherwise the default;
    3. otherwise the first legacy file that exists is COPIED to the default
       (original kept, copy is byte-identical, existing default never
       overwritten) and the copy is used.
    """
    if role=='waste':default,legacy=WASTE if default is None else default,[]
    legacy=LEGACY if legacy is None else legacy
    default=DEFAULT if default is None else default   # read at call time
    # configured == the default path is not an explicit choice: allow migration
    if configured and Path(configured).expanduser()!=Path(default).expanduser():
        p=Path(configured).expanduser()
        is_legacy=p in [Path(x).expanduser() for x in legacy]
        # a stale config.ini entry from the old plugin points at the
        # legacy file; the calibration protocol writes the default file, so the job must
        # read that one too (else job 1256.5 counts/g, calibration 1300).
        if is_legacy and Path(default).expanduser().exists():return Path(default).expanduser(),'default (stale legacy settings_path ignored)'
        if p.exists():return p,'configured'
        if not is_legacy:return p,'configured_missing'
    d=Path(default).expanduser()
    if d.exists():return d,'default'
    for old in legacy:
        o=Path(old).expanduser()
        if o.exists():
            d.parent.mkdir(parents=True,exist_ok=True)
            tmp=d.with_suffix('.json.migrating')
            shutil.copy2(o,tmp)
            if tmp.read_bytes()!=o.read_bytes():tmp.unlink();raise OSError(f'copy of {o} is not identical')
            if d.exists():tmp.unlink();return d,'default'
            os.replace(tmp,d)
            return d,f'migrated_from:{o}'
    return d,'missing'


def media_channel_from_pwm(pio_config,configured=None,name='media'):
    """The media pump channel comes from Pioreactor's
    own [PWM] section (unit_config.ini over config.ini - pioreactor.config.config
    merges them on a worker), not from a hard-coded '2'.
    Returns (channel, note, error). error is set only when no channel can be chosen.
      - exactly one channel named 'media' -> that one; a different explicit
        media_channel in config.json is reported (note) and ignored;
      - several 'media' channels -> config.json's value if it is one of them;
      - none / [PWM] unreadable -> config.json's explicit value, with a note;
      - nothing at all -> error (the job does not guess)."""
    conf=None if configured in (None,'','auto') else str(configured).strip()
    media=[];bad=None
    try:
        if pio_config is not None and pio_config.has_section('PWM'):
            media=sorted(str(k).strip() for k,v in pio_config.items('PWM') if str(v).strip().lower()==name)
    except Exception as e:
        media=[];bad=f'[PWM] unreadable ({e})'
    if len(media)==1:
        note=None if conf in (None,media[0]) else f'media_channel {conf!r} in the plugin config differs from [PWM] ({media[0]}={name}): using {media[0]}'
        return media[0],note,None
    if len(media)>1:
        if conf in media:return conf,f'[PWM] maps several channels to {name} {media}: using media_channel {conf} from the plugin config',None
        return None,None,f'[PWM] maps several channels to {name} {media}: set media_channel in the plugin config to one of them'
    if conf is not None:
        return conf,(bad or f'no PWM channel is named {name} in the Pioreactor config')+f': using media_channel {conf} from the plugin config',None
    return None,None,(bad or f'no PWM channel is named {name} in the Pioreactor config ([PWM] in config.ini / unit_config.ini)')+' and no media_channel is set'


def load(path=None):
    p=Path(DEFAULT if path is None else path).expanduser(); d=json.loads(p.read_text())
    miss=[x for x in REQUIRED if x not in d]
    if miss:raise ValueError(f'Missing config keys: {miss}')
    for k in ['zero_counts','counts_per_g','culture_volume_ml','density_g_ml']:
        if not math.isfinite(float(d[k])):raise ValueError(f'Invalid {k}')
    # counts_per_g 0 = "not calibrated in this file" (a Pioreactor media_scale
    # calibration may be used instead; the job refuses to start if neither exists)
    if float(d['counts_per_g'])!=0 and abs(float(d['counts_per_g']))<1:raise ValueError('counts_per_g invalid')
    # culture_volume_ml 0 = "no fallback volume" when the source is the bioreactor;
    # without a bioreactor volume the summary is then no_culture_volume (D None, never 0)
    # the untouched template must never load
    if 'REPLACE_ME' in str(d['serial_port']):raise ValueError('serial_port is still the template placeholder (REPLACE_ME)')
    vol=float(d['culture_volume_ml'])
    if vol<0 or (vol==0 and str(d.get('culture_volume_source','bioreactor'))!='bioreactor'):raise ValueError('volume/density invalid')
    if float(d['density_g_ml'])<=0:raise ValueError('volume/density invalid')
    return d


SAVE_LOCK=threading.RLock()     # the MQTT thread and the reader thread both save


def save(d,path=None):
    """Atomic, durable write (fsync before rename); the previous file is kept as .bak."""
    with SAVE_LOCK:_save(d,path)


def _save(d,path):
    p=Path(DEFAULT if path is None else path).expanduser();p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+'.tmp')
    with open(tmp,'w',encoding='utf-8') as f:
        f.write(json.dumps(d,indent=2)+'\n');f.flush();os.fsync(f.fileno())
    if p.exists():shutil.copy2(p,p.with_suffix(p.suffix+'.bak'))
    os.replace(tmp,p)


def update_keys(path,updates):
    """Change ONLY the given keys, on the file as it is NOW.
    Rewriting it from the job's start-up copy would undo a calibration made meanwhile."""
    p=Path(path).expanduser()
    d=json.loads(p.read_text()) if p.exists() else {}
    if all(d.get(k,object())==v for k,v in updates.items()):return d
    d.update(updates);save(d,p)
    return d


def other_scale_port(role):
    """serial_port of the other scale on this Pioreactor (media <-> waste), or None."""
    p,_=resolve(None,role='media' if role=='waste' else 'waste') if role=='waste' else (WASTE,None)
    try:return os.path.expanduser(json.loads(Path(p).expanduser().read_text())['serial_port'])
    except (OSError,ValueError,KeyError,TypeError):return None
def same_port(a,b):
    return bool(a and b) and os.path.realpath(os.path.expanduser(a))==os.path.realpath(os.path.expanduser(b))
