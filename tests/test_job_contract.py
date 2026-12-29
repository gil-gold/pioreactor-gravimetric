"""Contract tests for job.py with EXPLICIT Pioreactor/click stubs. These exercise the job's own logic: topics, PWM decoding,
dosing_events, UI setters, reservoir reset, and the reader loop end-to-end into the
leader parsers and SQL. They are NOT tests on a real Pioreactor: the stub base class
only mimics the documented API surface."""
from pathlib import Path
import importlib, json, os, sqlite3, sys, tempfile, types
import pytest
for _k in ('O_NOCTTY', 'O_NONBLOCK'):          # Windows has no tty flags; SerialJSON is opened with stubs
    if not hasattr(os, _k): setattr(os, _k, 0)

PLUGIN = Path(os.environ.get('GRAV_PLUGIN_DIR') or Path(__file__).resolve().parents[1])
PKG = PLUGIN / 'pioreactor_gravimetric'

if 'termios' not in sys.modules:  # Windows: serial_reader imports termios
    t = types.ModuleType('termios')
    for k, v in dict(CS8=0, CREAD=0, CLOCAL=0, B115200=0, VMIN=6, VTIME=5, TCSANOW=0, TCIFLUSH=0).items(): setattr(t, k, v)
    t.tcgetattr = lambda fd: [0, 0, 0, 0, 0, 0, [0] * 32]; t.tcsetattr = lambda *a: None; t.tcflush = lambda *a: None
    sys.modules['termios'] = t


class _Logger:
    def __init__(self): self.msgs = []
    def warning(self, m): self.msgs.append(('W', m))
    def error(self, m): self.msgs.append(('E', m))
    def info(self, m): self.msgs.append(('I', m))


class _PostInit(type):
    """Pioreactor's PostInitCaller: __post__init__ (passive listeners, READY) runs
    after the subclass __init__ body has finished."""
    def __call__(cls, *a, **kw):
        obj = super().__call__(*a, **kw); obj.__post__init__(); return obj


class _Base(metaclass=_PostInit):
    """Mimics pioreactor.background_jobs.base:
    - __setattr__ publishes every published setting on EVERY assignment and raises
      AttributeError when pub_client does not exist yet (before super().__init__);
    - start_passive_listeners runs in __post__init__, after the subclass __init__."""
    def __init__(self, unit, experiment, plugin_name):
        self.pub_client = object()
        self.unit = unit; self.experiment = experiment; self.plugin_name = plugin_name
        self.logger = _Logger(); self.sent = []; self.subs = []; self.setting_pubs = []
    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)
        if name in type(self).published_settings:
            if 'pub_client' not in self.__dict__:
                raise AttributeError(f"'{type(self).__name__}' has no attribute 'pub_client' (published setting {name!r} assigned before super().__init__)")
            self.setting_pubs.append((name, value))
    def __post__init__(self):
        missing = [k for k in type(self).published_settings if not hasattr(self, k)]
        assert not missing, missing
        self.start_passive_listeners()
    def subscribe_and_callback(self, callback, subscriptions, allow_retained=True, qos=2):
        for s in (subscriptions if isinstance(subscriptions, list) else [subscriptions]):
            self.subs.append((s, callback, allow_retained))
    def publish(self, topic, payload, qos=0, **kw):
        self.sent.append((topic, payload, qos))
    def block_until_disconnected(self): pass
    def __enter__(self): return self
    def __exit__(self, *a): self.on_disconnected()


class _Click(types.ModuleType):
    def __init__(self):
        super().__init__('click')
    def option(self, *names, **kw):
        def deco(f):
            f.__dict__.setdefault('_options', []).append(names); return f
        return deco


class _Run:
    def __init__(self): self.commands = {}
    def command(self, name=None):
        def deco(f):
            self.commands[name or f.__name__] = f; return f
        return deco


_STUBS = ['click', 'pioreactor', 'pioreactor.background_jobs', 'pioreactor.background_jobs.base', 'pioreactor.whoami',
          'pioreactor.cli', 'pioreactor.cli.run', 'pioreactor.config']


def _load_job():
    saved = {k: sys.modules.get(k) for k in _STUBS}
    for k in _STUBS: sys.modules[k] = types.ModuleType(k)
    sys.modules['click'] = _Click()
    sys.modules['pioreactor.background_jobs.base'].BackgroundJobContrib = _Base
    w = sys.modules['pioreactor.whoami']; w.get_unit_name = lambda: 'w1'; w.get_assigned_experiment_name = lambda u: 'exp1'
    sys.modules['pioreactor.cli.run'].run = _Run()
    class _Cfg:
        def get(self, section, key, fallback=None): return fallback
    sys.modules['pioreactor.config'].config = _Cfg()
    sys.modules.pop('pioreactor_gravimetric.job', None)
    try:
        job = importlib.import_module('pioreactor_gravimetric.job')
    finally:
        for k, v in saved.items():
            if v is None: sys.modules.pop(k, None)
            else: sys.modules[k] = v
    return job


def _cfg(**over):
    d = json.loads((PLUGIN / 'example_config.json').read_text())
    d.update(serial_port='/dev/serial/by-id/test', counts_per_g=1000.0, zero_counts=0, culture_volume_ml=20.0, media_channel='3')
    d.update(over)
    p = Path(tempfile.mkdtemp()) / 'config.json'; p.write_text(json.dumps(d)); return p


def _msg(payload, topic='x'): return types.SimpleNamespace(payload=json.dumps(payload).encode(), topic=topic)


def leader_db():
    """The leader's database: Pioreactor's own two tables that the plugin's trigger uses, then the plugin's SQL (twice: a re-install)."""
    db = sqlite3.connect(':memory:'); sql = (PKG / 'additional_sql.sql').read_text(encoding='utf-8')
    db.executescript("CREATE TABLE experiment_unit_colors(experiment TEXT,pioreactor_unit TEXT,color TEXT NOT NULL,PRIMARY KEY(experiment,pioreactor_unit));"
                     "CREATE TABLE experiment_worker_assignments(pioreactor_unit TEXT UNIQUE,experiment TEXT,assigned_at TEXT);")
    db.executescript(sql); db.executescript(sql); return db


def insert(db, table, **row):
    db.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))


def store(db, sent):
    """What Pioreactor's mqtt_to_db_streaming does with the job's messages."""
    from pioreactor_gravimetric import leader
    sinks = {s: (p, tb) for s, p, tb in leader.SINKS}
    for topic, payload, _ in sent:
        kind = topic.rsplit('/', 1)[1]
        if kind not in sinks: continue
        parser, table = sinks[kind]; row = parser(topic, payload)
        if row is not None: insert(db, table, **row)


def time_series(db, source, column, experiment, target_points=0):
    """The SQL of Pioreactor's generic chart route (core/pioreactor/web/api.py, get_fallback_time_series):
    NULL rows are dropped, one series per pioreactor_unit, values rounded to 7 decimals."""
    q = f"""WITH numbered AS (SELECT unit, timestamp, y, ROW_NUMBER() OVER (PARTITION BY unit ORDER BY timestamp) AS rn
              FROM (SELECT pioreactor_unit AS unit, timestamp, {column} AS y FROM {source}
                    WHERE experiment=? AND timestamp > ? AND {column} IS NOT NULL)),
            steps AS (SELECT unit, CASE WHEN ? > 0 THEN MAX(1, CAST((MAX(rn) + ? - 1) / ? AS INT)) ELSE 1 END AS step
                      FROM numbered GROUP BY unit)
            SELECT numbered.unit, json_group_array(json_object('x', timestamp, 'y', round(y, 7))) AS series_data
            FROM numbered JOIN steps USING (unit) WHERE (rn % step) = 0 GROUP BY numbered.unit"""
    return {u: json.loads(s) for u, s in db.execute(q, (experiment, '', target_points, target_points, target_points))}


def test_command_registered_and_subscriptions_in_own_namespace_only():
    job = _load_job()
    assert 'gravimetric_feed' in sys.modules['pioreactor_gravimetric.job'].run.commands
    assert ('--config-path',) in job.click_gravimetric_feed._options
    j = job.GravimetricFeed('w1', 'exp1', str(_cfg()))
    p = 'pioreactor/w1/exp1/'
    assert {s for s, _, _ in j.subs} == {p + x for x in ('pwms/channel_dc', 'pwms/dc', 'dosing_events', 'bioreactor/efflux_tube_volume_ml', 'bioreactor/current_volume_ml',
                                                        'dosing_automation/exchange_volume_ml', 'dosing_automation/duration', 'dosing_automation/automation_name')}
    assert dict((s, r) for s, _, r in j.subs)['pioreactor/w1/exp1/dosing_events'] is False  # retained dosing events are not replayed
    assert j.sent == []  # nothing published at start


def test_ui_yaml_settings_match_published_settings_and_setters():
    try:
        import yaml
    except ImportError:
        pytest.skip('PyYAML not installed')
    job = _load_job()
    ui = yaml.safe_load((PKG / 'ui' / 'jobs' / 'gravimetric_feed.yaml').read_text())
    assert ui['job_name'] == job.GravimetricFeed.job_name
    keys = {s['key'] for s in ui['published_settings']}
    assert keys == set(job.GravimetricFeed.published_settings)
    for s in ui['published_settings']:
        settable = job.GravimetricFeed.published_settings[s['key']]['settable']
        assert bool(s.get('editable')) == settable, s['key']
        if settable: assert hasattr(job.GravimetricFeed, 'set_' + s['key']), s['key']


def test_pwm_snapshot_drives_pump_events_and_first_message_is_state_only():
    job = _load_job(); clock = [1000.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0], time=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(_cfg()))
    j._on_pwm(_msg({'channels': {'3': 100}}))          # retained/first: state only, NOT a pump start
    assert len(j.engine.doses) == 0
    j._on_pwm(_msg({'channels': {}}))                   # off
    clock[0] = 1010; j._on_pwm(_msg({'channels': {'3': 80}}))
    assert len(j.engine.doses) == 1 and j.engine.active is not None
    clock[0] = 1012; j._on_pwm(_msg({'channels': {'1': 50}}))  # media omitted -> off
    assert j.engine.active is None and j.engine.doses[0].stop == 1012
    j._on_pwm(_msg({'1': 100, '17': 100}))              # legacy topic ignored without legacy_gpio
    j._on_pwm(types.SimpleNamespace(payload=b'not json'))
    assert len(j.engine.doses) == 1


def test_dosing_events_attach_only_add_media():
    job = _load_job(); clock = [1000.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(_cfg()))
    j._on_pwm(_msg({'channels': {}}))
    j._on_pwm(_msg({'channels': {'3': 100}})); clock[0] = 1002; j._on_pwm(_msg({'channels': {}}))
    j._on_dose(_msg({'event': 'remove_waste', 'volume_change': 1.0}))
    j._on_dose(_msg({'event': 'add_media', 'volume_change': 'x'}))
    j._on_dose(_msg({'event': 'add_media', 'volume_change': .3}))
    assert j.engine.doses[0].reported_ml == pytest.approx(.3)


def test_setters_validate_and_persist_to_the_loaded_config_file():
    job = _load_job()
    p = _cfg()
    j = job.GravimetricFeed('w1', 'exp1', str(p))
    for setter, bad in (('set_culture_volume_ml', 'abc'), ('set_culture_volume_ml', float('nan')), ('set_d_window_hours', 0), ('set_d_window_hours', 49)):
        with pytest.raises(ValueError): getattr(j, setter)(bad)
    j.set_culture_volume_ml('17.5'); j.set_d_window_hours(2)
    d = json.loads(p.read_text())
    assert d['window_hours'] == 2.0 and d['culture_volume_ml'] == 20.0           # manual volume: state.json, not config
    assert json.loads((p.parent / 'state.json').read_text())['experiments']['exp1']['culture_volume_ml_manual'] == 17.5
    assert j.engine.cal.culture_volume_ml == 17.5 and j.engine.window_hours == 2.0


def test_reservoir_reset_is_momentary_and_publishes_event_in_own_namespace():
    job = _load_job(); clock = [5000.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(_cfg()))
    j.set_reservoir_reset('false'); assert j.sent == [] and j.reservoir_number == 1
    j.set_reservoir_reset(True)
    assert j.reservoir_reset is False and j.reservoir_number == 2 and j.measurement_status == 'bottle_changed' and j.card_status == 'Bottle changed'
    topic, payload, qos = j.sent[-1]
    assert topic == 'pioreactor/w1/exp1/gravimetric_feed/reservoir_event' and qos == 1
    rec = json.loads(payload)
    assert rec['reservoir_number'] == 2 and rec['reason'] == 'manual_replacement' and rec['new_mass_g'] is None


class _FakeSerial:
    """Generates 10 Hz samples from mass_fn(t) and drives pump/dose callbacks."""
    def __init__(self, job_mod, clock, mass_fn, end_t, schedule):
        self.job_mod, self.clock, self.mass_fn, self.end_t, self.schedule = job_mod, clock, mass_fn, end_t, sorted(schedule)
        self.error_count = 0; self.last_error = None; self.seq_gaps = 0; self.j = None; self.seq = 0
    def __call__(self, port, baud, dev): return self
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def close(self): pass
    def read(self, timeout):
        sr = sys.modules['pioreactor_gravimetric.serial_reader']
        out = []
        for _ in range(2):
            self.clock[0] += .1
            t = self.clock[0]
            while self.schedule and self.schedule[0][0] <= t:
                _, fn = self.schedule.pop(0); fn(self.j)
            self.seq += 1
            # a real load cell is never flat (review 3, B1: a flat signal is a fault); +-3 counts = +-3 mg here
            out.append(sr.Sample(t, int(round(self.mass_fn(t) * 1000)) + (self.seq * 7919) % 7 - 3, self.seq, 'scale-01'))
        if t >= self.end_t: self.j._stop.set()
        return out


def _job(**cfg):
    job = _load_job(); clock = [0.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    p = _cfg(**cfg)
    return job, clock, p, job.GravimetricFeed('w1', 'exp1', str(p))


def _chemostat(starts, dose=.3, m0=500.0):
    return lambda t: m0 - sum(dose * min(1, max(0, (t - s) / 2)) for s in starts)


def _sched(starts, rep=.3):
    s = [(1.0, lambda j: j._on_pwm(_msg({'channels': {}})))]
    for t0 in starts:
        s += [(t0, lambda j: j._on_pwm(_msg({'channels': {'3': 100}}))),
              (t0 + .2, lambda j: j._on_dose(_msg({'event': 'add_media', 'volume_change': rep}))),
              (t0 + 2, lambda j: j._on_pwm(_msg({'channels': {}})))]
    return s


class _StallingSerial(_FakeSerial):
    """Streams normally, then (from stall_t) the port stays open but sends nothing
    (hung HX711/Arduino). Re-opening the port makes it stream again."""
    def __init__(self, *a, stall_t, recover_on_reopen=True, **k):
        super().__init__(*a, **k); self.stall_t = stall_t; self.opens = 0; self.recover = recover_on_reopen
        self.silent = False; self.bad_lines = 0
    def __call__(self, *a):
        self.opens += 1
        if self.opens > 1 and self.recover: self.silent = False; self.stall_t = float('inf')
        return self
    def read(self, timeout):
        if self.clock[0] >= self.stall_t: self.silent = True
        if self.silent:
            self.clock[0] += .2
            if self.clock[0] >= self.end_t: self.j._stop.set()
            return []
        return super().read(timeout)


def _spy(j, clock):
    seen = []; orig = j._set
    def spy(k, v): seen.append((clock[0], k, v)); orig(k, v)
    j._set = spy
    return seen


def _published(j, suffix):
    return [json.loads(p) for t, p, q in j.sent if t.endswith('/' + suffix)]


def test_reader_end_to_end_records_parse_into_sql_with_null_for_invalid():
    job = _load_job(); clock = [0.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(_cfg(publish_interval_s=300, weight_interval_s=300, window_hours=.25, min_events=2)))
    starts = [600, 1200, 1800, 2400]
    def mass(t):
        m = 500.0 - sum(.3 * min(1, max(0, (t - s) / 2)) for s in starts)
        if 1260 <= t < 1270: m += 5.0          # 10 s excursion inside dose 2's M4 post window (1220-1340)
        return m
    sched = [(1.0, lambda j: j._on_pwm(_msg({'channels': {}})))]
    for s in starts:
        sched += [(s, lambda j: j._on_pwm(_msg({'channels': {'3': 100}}))), (s + .2, lambda j: j._on_dose(_msg({'event': 'add_media', 'volume_change': .3}))),
                  (s + 2, lambda j: j._on_pwm(_msg({'channels': {}})))]
    sched.append((3000, lambda j: j._on_pwm(_msg({'channels': {'3': 100}}))))   # closes dose 4
    fake = _FakeSerial(job, clock, mass, 3010, sched); job.SerialJSON = fake
    j._reader_ref = fake; fake.j = j
    j._reader()
    assert j.measurement_status != 'reader_error', j.logger.msgs
    recs = [(t.rsplit('/', 1)[1], json.loads(p)) for t, p, _ in j.sent]
    doses = [r for k, r in recs if k == 'dose']
    assert [d['valid'] for d in doses] == [True, False, True, True], [(d['valid'], d['reason']) for d in doses]
    assert doses[1]['reason'] in ('window_step', 'mechanical_disturbance'), doses[1]['reason']
    assert doses[0]['measured_ml'] == pytest.approx(.3, abs=.005) and doses[0]['reported_ml'] == pytest.approx(.3)
    assert doses[1]['measured_ml'] is None and doses[2]['measured_ml'] == pytest.approx(.3, abs=.005)
    summaries = [r for k, r in recs if k == 'd_summary']
    assert any(s['status'] == 'ok' for s in summaries)
    assert summaries and all(s['effective_d_h'] is None for s in summaries if s['status'] != 'ok')
    assert any(k == 'weight' for k, _ in recs)
    # through the leader parsers into the leader SQL
    from pioreactor_gravimetric import leader
    db = leader_db()
    for topic, payload, _ in j.sent:
        kind = topic.rsplit('/', 1)[1]
        if kind == 'dilution': continue   # live chart points only, no sink (by design)
        parser, table = {s: (p, t) for s, p, t in leader.SINKS}[kind]
        assert set(json.loads(payload)) - {'step_shift_s'} <= {r[1] for r in db.execute(f'PRAGMA table_info({table})')} or kind == 'weight', (kind, payload)
        row = parser(topic, payload)
        db.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' for _ in row)})", list(row.values()))
    assert db.execute('SELECT COUNT(*) FROM gravimetric_doses WHERE valid=0 AND measured_ml IS NOT NULL').fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM gravimetric_d_summary WHERE status!='ok' AND effective_d_h IS NOT NULL").fetchone()[0] == 0
    assert db.execute('SELECT COUNT(*) FROM gravimetric_doses').fetchone()[0] == 4
    assert db.execute('SELECT COUNT(*) FROM gravimetric_d_summary').fetchone()[0] == len(summaries)


def test_reader_counts_sensor_errors_without_stopping():
    job = _load_job(); clock = [0.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(_cfg(publish_interval_s=5)))
    fake = _FakeSerial(job, clock, lambda t: 500.0, 20, []); job.SerialJSON = fake; fake.j = j
    def bump(j): fake.error_count += 1; fake.last_error = 'hx711_not_ready'
    fake.schedule = [(3.0, bump)]
    j._reader()
    assert j.measurement_status != 'reader_error'
    assert any(l == 'W' and 'hx711_not_ready' in m for l, m in j.logger.msgs)
    assert sum('sensor errors' in m for _, m in j.logger.msgs) == 1        # said once, not at every summary



def _t(topic, payload):
    return types.SimpleNamespace(topic='pioreactor/w1/exp1/' + topic,
                                 payload=payload if isinstance(payload, bytes) else json.dumps(payload).encode())


def test_culture_volume_follows_pioreactor_efflux_until_set_manually():
    job = _load_job()
    p = _cfg(culture_volume_ml=10.0)
    j = job.GravimetricFeed('w1', 'exp1', str(p))
    assert j.volume_source == 'config_fallback' and j.engine.cal.culture_volume_ml == 10.0
    j._on_bioreactor(_t('bioreactor/efflux_tube_volume_ml', {'timestamp': 't', 'value': 28.0}))   # 26.11+ payload
    assert j.engine.cal.culture_volume_ml == 28.0 and j.volume_source == 'bioreactor/efflux_tube_volume_ml'
    j._on_bioreactor(_t('bioreactor/efflux_tube_volume_ml', b'15'))                               # older bare number
    assert j.engine.cal.culture_volume_ml == 15.0
    for bad in (b'', b'null', b'"abc"', b'{"value": null}', b'NaN'):
        j._on_bioreactor(_t('bioreactor/efflux_tube_volume_ml', bad))
        assert j.engine.cal.culture_volume_ml == 15.0                 # never replaced by 0/None
    j._on_bioreactor(_t('bioreactor/current_volume_ml', {'value': 31.5}))
    assert j._current_volume_ml == 31.5 and j.engine.cal.culture_volume_ml == 15.0
    before = p.read_text()
    j.set_culture_volume_ml(17.0)
    assert j.volume_source == 'manual' and p.read_text() == before          # 1.0: config.json untouched
    j._on_bioreactor(_t('bioreactor/efflux_tube_volume_ml', {'value': 40.0}))
    assert j.engine.cal.culture_volume_ml == 17.0                                                 # manual wins


def test_set_d_matches_the_pioreactor_ui_formula():
    job = _load_job()
    j = job.GravimetricFeed('w1', 'exp1', str(_cfg(culture_volume_ml=99.0)))
    j._on_bioreactor(_t('bioreactor/efflux_tube_volume_ml', {'value': 20.0}))
    j._on_automation(_t('dosing_automation/exchange_volume_ml', b'0.5'))
    assert j.set_d_h is None                                          # duration still unknown
    j._on_automation(_t('dosing_automation/duration', b'20'))
    assert j.set_d_h == pytest.approx(.5 * (60 / 20) / 20)            # 0.075 h^-1
    j._on_automation(_t('dosing_automation/automation_name', b'turbidostat'))
    assert j.set_d_h is None
    j._on_automation(_t('dosing_automation/automation_name', b'chemostat'))
    j._on_automation(_t('dosing_automation/duration', b''))           # automation stopped: setting cleared
    assert j.set_d_h is None


def test_pump_timing_from_dosing_events_when_no_pwm_is_seen():
    job = _load_job(); clock = [1000.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(_cfg()))
    for k in range(5):                                                # 26.x: delta every ~0.5 s while pumping
        clock[0] = 1000 + .5 * k
        j._on_dose(_msg({'event': 'add_media', 'volume_change': .06, 'source_of_event': 'dosing_automation:chemostat'}))
    assert j.pump_timing == 'dosing_events' and j.engine.active is not None
    assert j.engine.doses[0].start == pytest.approx(1000 - .05)
    clock[0] = 1003.0; j._close_event_run(clock[0]); assert j.engine.active is not None   # 1.0 s quiet: still running
    clock[0] = 1003.6; j._close_event_run(clock[0])
    assert j.engine.active is None and j.engine.doses[0].stop == pytest.approx(1002.0)
    assert j.engine.doses[0].reported_ml == pytest.approx(.3)
    j._on_dose(_msg({'event': 'add_media', 'volume_change': 5.0, 'source_of_event': 'pump_calibration'}))
    assert j.engine.active is None and j.engine.doses[0].reported_ml == pytest.approx(.3)
    # once PWM is seen it takes over and events only report volume
    j._on_pwm(_msg({'channels': {}}))
    assert j.pump_timing == 'pwm'
    clock[0] = 1600; j._on_dose(_msg({'event': 'add_media', 'volume_change': .1}))
    assert j.engine.active is None


def test_pwm_arriving_mid_event_run_closes_it_without_losing_the_dose():
    job = _load_job(); clock = [1000.0]
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0])
    j = job.GravimetricFeed('w1', 'exp1', str(_cfg()))
    j._on_dose(_msg({'event': 'add_media', 'volume_change': .1}))
    clock[0] = 1000.5; j._on_pwm(_msg({'channels': {'3': 100}}))
    assert j.engine.active is None and len(j.engine.doses) == 1 and j.engine.doses[0].stop == pytest.approx(1000.0)


def test_zero_fallback_volume_is_accepted_when_the_source_is_the_bioreactor():
    """example_config.json has culture_volume_ml 0 and the job refused to start
    (volume/density invalid) although the volume comes from the bioreactor. 0 now means 'no
    fallback'; a manual source still needs a volume; without any volume D is None, never 0."""
    from pioreactor_gravimetric import configuration
    assert configuration.load(_cfg(culture_volume_ml=0, culture_volume_source='bioreactor'))['culture_volume_ml'] == 0
    assert configuration.load(_cfg(culture_volume_ml=0))['culture_volume_ml'] == 0      # bioreactor is the default
    for bad in (dict(culture_volume_ml=0, culture_volume_source='manual'), dict(culture_volume_ml=-1)):
        with pytest.raises(ValueError, match='volume/density invalid'):
            configuration.load(_cfg(**bad))
    ex = json.loads((PLUGIN / 'example_config.json').read_text())
    assert ex['culture_volume_ml'] == 0 and ex.get('culture_volume_source', 'bioreactor') == 'bioreactor'


def test_by_path_serial_port_is_info_not_a_warning():
    """Two scales can have the same FTDI serial, so their by-id names are identical and
    by-path (the USB socket) is the right choice; the job says so without a warning."""
    job = _load_job()
    j = job.GravimetricFeed('w1', 'exp1', str(_cfg(serial_port='/dev/serial/by-path/platform-xhci-hcd.0-usb-0:1:1.0-port0')))
    msgs = ' '.join(str(m) for m in j.logger.msgs)
    assert 'by-path name' in msgs and 'is not a /dev/serial/by-id/ path' not in msgs
    j2 = job.GravimetricFeed('w1', 'exp1', str(_cfg(serial_port='/dev/ttyUSB0')))
    assert 'is not a /dev/serial/by-id/ path' in ' '.join(str(m) for m in j2.logger.msgs)
