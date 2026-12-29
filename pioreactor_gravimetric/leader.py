"""Leader side: which MQTT record goes to which table (additional_sql.sql)."""
import json
try:
    from pioreactor.background_jobs.leader.mqtt_to_db_streaming import register_source_to_sink,TopicToParserToTable
except Exception:
    register_source_to_sink=None

def _row(topic,payload):
    p=topic.split('/');d=json.loads(payload)
    return {'pioreactor_unit':p[1],'experiment':p[2],'timestamp':d['timestamp']},d

def _num(x):
    """Finite float or None. Never turns missing/invalid into 0."""
    if x is None or isinstance(x,bool):return None
    try:v=float(x)
    except (TypeError,ValueError):return None
    return v if v==v and v not in (float('inf'),float('-inf')) else None
def _int(x):return None if _num(x) is None else int(_num(x))
def _str(x):return None if x is None else str(x)

def dose_parser(topic,payload):
    row,d=_row(topic,payload);valid=d.get('valid') is True
    row.update(valid=int(valid),reason=_str(d.get('reason')),measured_ml=_num(d.get('measured_ml')) if valid else None)   # an invalid dose has no volume
    row.update({k:_num(d.get(k)) for k in ('reported_ml','noise_g','pump_s','pre_duration_s','post_duration_s','rejected_fraction')})
    row.update({k:_int(d.get(k)) for k in ('pre_n','post_n','reservoir_number')})
    return row
def d_summary_parser(topic,payload):
    row,d=_row(topic,payload);row['status']=_str(d.get('status')) or 'unknown'
    row.update({k:_num(d.get(k)) for k in ('effective_d_h','d_uncertainty_pct','set_d_h','mean_dose_ml','dose_sd_ml','set_dose_ml','hours_used',
                                           'window_hours','max_uncertainty_pct','culture_volume_ml','density_g_ml')})
    if row['status']!='ok':row['effective_d_h']=None                       # D exists only with status ok
    row.update({k:_int(d.get(k)) for k in ('doses_used','doses_total','min_doses')},volume_source=_str(d.get('volume_source')))
    return row
def weight_parser(topic,payload):
    row,d=_row(topic,payload);m=_num(d.get('mass_g'))
    return None if m is None else {**row,'mass_g':m}
def reservoir_event_parser(topic,payload):
    row,d=_row(topic,payload)
    row.update({k:_num(d.get(k)) for k in ('previous_recorded_mass_g','new_mass_g')},reason=_str(d.get('reason')),
               reservoir_number=_int(d.get('reservoir_number')),abandoned_events=_int(d.get('abandoned_events')))
    return row
def setpoint_event_parser(topic,payload):
    row,d=_row(topic,payload)
    row.update({k:_num(d.get(k)) for k in ('previous_set_d_h','new_set_d_h','previous_exchange_volume_ml','exchange_volume_ml','previous_duration_min',
                                           'duration_min','culture_volume_ml','last_effective_d_h','last_d_uncertainty_pct')})
    row.update({k:_str(d.get(k)) for k in ('previous_automation','automation')})
    return row
def chart_color_parser(topic,payload):
    return _row(topic,payload)[0]

SINKS=[('dose',dose_parser,'gravimetric_doses'),('d_summary',d_summary_parser,'gravimetric_d_summary'),
       ('weight',weight_parser,'gravimetric_reservoir_mass'),('reservoir_event',reservoir_event_parser,'gravimetric_reservoir_events'),
       ('setpoint_event',setpoint_event_parser,'gravimetric_setpoint_events'),('chart_color',chart_color_parser,'gravimetric_chart_colors')]
WASTE_SINKS=[('dose',dose_parser,'gravimetric_waste_doses'),('weight',weight_parser,'gravimetric_waste_mass')]

def register():
    if register_source_to_sink is None:return False
    for job,sinks in (('gravimetric_feed',SINKS),('gravimetric_waste',WASTE_SINKS)):
        for suffix,parser,table in sinks:register_source_to_sink(TopicToParserToTable([f'pioreactor/+/+/{job}/{suffix}'],parser,table))
    return True
