CREATE TABLE IF NOT EXISTS gravimetric_doses (
 experiment TEXT NOT NULL, pioreactor_unit TEXT NOT NULL, timestamp TEXT NOT NULL,
 valid INTEGER NOT NULL, reason TEXT, measured_ml REAL, reported_ml REAL, noise_g REAL, pump_s REAL,
 pre_duration_s REAL, post_duration_s REAL, pre_slope_g_s REAL, post_slope_g_s REAL,
 rejected_fraction REAL, pre_n INTEGER, post_n INTEGER, reservoir_number INTEGER
);
CREATE INDEX IF NOT EXISTS gravimetric_doses_ix ON gravimetric_doses(experiment,pioreactor_unit,timestamp);
CREATE TABLE IF NOT EXISTS gravimetric_feed_rates (
 experiment TEXT NOT NULL, pioreactor_unit TEXT NOT NULL, timestamp TEXT NOT NULL,
 status TEXT NOT NULL, effective_d_h REAL, reported_d_h REAL, bias_pct REAL, valid_events INTEGER, total_events INTEGER
);
CREATE INDEX IF NOT EXISTS gravimetric_feed_rates_ix ON gravimetric_feed_rates(experiment,pioreactor_unit,timestamp);
CREATE TABLE IF NOT EXISTS gravimetric_reservoir_mass (
 experiment TEXT NOT NULL, pioreactor_unit TEXT NOT NULL, timestamp TEXT NOT NULL, mass_g REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS gravimetric_reservoir_mass_ix ON gravimetric_reservoir_mass(experiment,pioreactor_unit,timestamp);
CREATE TABLE IF NOT EXISTS gravimetric_reservoir_events (
 experiment TEXT NOT NULL, pioreactor_unit TEXT NOT NULL, timestamp TEXT NOT NULL,
 reservoir_number INTEGER, reason TEXT, previous_recorded_mass_g REAL, new_mass_g REAL, abandoned_events INTEGER
);
CREATE INDEX IF NOT EXISTS gravimetric_reservoir_events_ix ON gravimetric_reservoir_events(experiment,pioreactor_unit,timestamp);
-- Written by development builds only (a second dose estimator); kept so that their data stays readable.
CREATE TABLE IF NOT EXISTS gravimetric_doses_pw (
 experiment TEXT NOT NULL, pioreactor_unit TEXT NOT NULL, timestamp TEXT NOT NULL,
 valid INTEGER NOT NULL, reason TEXT, measured_ml REAL, reported_ml REAL, noise_g REAL,
 window_s REAL, pre_n INTEGER, post_n INTEGER, p2p_valid INTEGER, p2p_measured_ml REAL, reservoir_number INTEGER
);
CREATE INDEX IF NOT EXISTS gravimetric_doses_pw_ix ON gravimetric_doses_pw(experiment,pioreactor_unit,timestamp);
CREATE TABLE IF NOT EXISTS gravimetric_feed_rates_pw (
 experiment TEXT NOT NULL, pioreactor_unit TEXT NOT NULL, timestamp TEXT NOT NULL,
 status TEXT NOT NULL, effective_d_h REAL, reported_d_h REAL, bias_pct REAL, valid_events INTEGER, total_events INTEGER,
 culture_volume_ml REAL, volume_source TEXT, current_volume_ml REAL, set_d_h REAL, pump_timing TEXT
);
CREATE INDEX IF NOT EXISTS gravimetric_feed_rates_pw_ix ON gravimetric_feed_rates_pw(experiment,pioreactor_unit,timestamp);
-- Written by development builds only: how good each D was.
CREATE TABLE IF NOT EXISTS gravimetric_d_quality (
 experiment TEXT NOT NULL, pioreactor_unit TEXT NOT NULL, timestamp TEXT NOT NULL,
 method TEXT NOT NULL, status TEXT NOT NULL, window_h REAL, coverage REAL, valid_events INTEGER, total_events INTEGER,
 d_uncertainty_pct REAL, effective_d_se_h REAL, max_d_uncertainty_pct REAL, cycle_cv REAL, unreported_events INTEGER
);
CREATE INDEX IF NOT EXISTS gravimetric_d_quality_ix ON gravimetric_d_quality(experiment,pioreactor_unit,timestamp);
-- Dosing set-point changes (exchange volume / interval / automation). The D window restarts at each one;
-- the row keeps the set D before and after and the last measured D at the old set point.
CREATE TABLE IF NOT EXISTS gravimetric_setpoint_events (
 experiment TEXT NOT NULL, pioreactor_unit TEXT NOT NULL, timestamp TEXT NOT NULL,
 previous_set_d_h REAL, new_set_d_h REAL, previous_exchange_volume_ml REAL, exchange_volume_ml REAL,
 previous_duration_min REAL, duration_min REAL, previous_automation TEXT, automation TEXT, culture_volume_ml REAL,
 last_effective_d_h REAL, last_effective_d_pw_h REAL, last_d_uncertainty_pct REAL
);
CREATE INDEX IF NOT EXISTS gravimetric_setpoint_events_ix ON gravimetric_setpoint_events(experiment,pioreactor_unit,timestamp);
-- Written by development builds only: a reliability flag per dose.
CREATE TABLE IF NOT EXISTS gravimetric_dose_flags (
 experiment TEXT NOT NULL, pioreactor_unit TEXT NOT NULL, timestamp TEXT NOT NULL,
 method TEXT NOT NULL, valid INTEGER NOT NULL, unreliable INTEGER, rule TEXT, cause TEXT
);
CREATE INDEX IF NOT EXISTS gravimetric_dose_flags_ix ON gravimetric_dose_flags(experiment,pioreactor_unit,timestamp);
-- Chart view of development builds; not used by the current chart.
CREATE VIEW IF NOT EXISTS gravimetric_d_layers AS
 SELECT experiment, pioreactor_unit || ' | measured p2p' AS pioreactor_unit, timestamp, effective_d_h AS d_h FROM gravimetric_feed_rates
 UNION ALL SELECT experiment, pioreactor_unit || ' | measured pw', timestamp, effective_d_h FROM gravimetric_feed_rates_pw
 UNION ALL SELECT experiment, pioreactor_unit || ' | Set D', timestamp, set_d_h FROM gravimetric_feed_rates_pw;
-- Views of development builds; not used by the current chart. Views hold no data.
CREATE VIEW IF NOT EXISTS gravimetric_pct_nominal AS
 SELECT experiment, pioreactor_unit || ' | Nominal' AS pioreactor_unit, timestamp, 100.0 AS pct
  FROM gravimetric_feed_rates_pw WHERE set_d_h > 0
 UNION ALL SELECT experiment, pioreactor_unit || ' | dose', timestamp, 100.0 * measured_ml / reported_ml
  FROM gravimetric_doses WHERE valid = 1 AND measured_ml IS NOT NULL AND reported_ml > 0
 UNION ALL SELECT f.experiment, f.pioreactor_unit || ' | measured D', f.timestamp, 100.0 * f.effective_d_h / p.set_d_h
  FROM gravimetric_feed_rates f JOIN gravimetric_feed_rates_pw p
   ON p.experiment = f.experiment AND p.pioreactor_unit = f.pioreactor_unit AND p.timestamp = f.timestamp
  WHERE f.effective_d_h IS NOT NULL AND p.set_d_h > 0;
-- One row per D summary of the development builds, with the set D and the culture volume.
CREATE VIEW IF NOT EXISTS gravimetric_feed_summary AS
 SELECT f.experiment, f.pioreactor_unit, f.timestamp, f.status, f.effective_d_h, p.set_d_h,
  CASE WHEN f.effective_d_h IS NOT NULL AND p.set_d_h > 0 THEN 100.0 * f.effective_d_h / p.set_d_h END AS d_pct_of_set,
  f.reported_d_h, f.bias_pct, f.valid_events, f.total_events, q.window_h, q.d_uncertainty_pct,
  p.culture_volume_ml, p.volume_source, p.pump_timing
 FROM gravimetric_feed_rates f
 LEFT JOIN gravimetric_feed_rates_pw p ON p.experiment = f.experiment AND p.pioreactor_unit = f.pioreactor_unit AND p.timestamp = f.timestamp
 LEFT JOIN gravimetric_d_quality q ON q.experiment = f.experiment AND q.pioreactor_unit = f.pioreactor_unit AND q.timestamp = f.timestamp AND q.method = 'p2p';
-- Export 'Gravimetric: events': bottle changes and set-point changes in one list. Every column of both
-- tables is kept; NULL where it does not apply to the event.
CREATE VIEW IF NOT EXISTS gravimetric_events AS
 SELECT experiment, pioreactor_unit, timestamp, 'reservoir_replaced' AS event, reservoir_number, reason,
  previous_recorded_mass_g, new_mass_g, abandoned_events,
  NULL AS previous_set_d_h, NULL AS new_set_d_h, NULL AS previous_exchange_volume_ml, NULL AS exchange_volume_ml,
  NULL AS previous_duration_min, NULL AS duration_min, NULL AS previous_automation, NULL AS automation,
  NULL AS culture_volume_ml, NULL AS last_effective_d_h, NULL AS last_d_uncertainty_pct
 FROM gravimetric_reservoir_events
 UNION ALL SELECT experiment, pioreactor_unit, timestamp, 'setpoint_changed', NULL, NULL, NULL, NULL, NULL,
  previous_set_d_h, new_set_d_h, previous_exchange_volume_ml, exchange_volume_ml, previous_duration_min, duration_min,
  previous_automation, automation, culture_volume_ml, last_effective_d_h, last_d_uncertainty_pct
 FROM gravimetric_setpoint_events;
-- Chart view of development builds; not used by the current chart.
CREATE VIEW IF NOT EXISTS gravimetric_d_chart AS
 SELECT experiment, pioreactor_unit || ' | Set D' AS pioreactor_unit, timestamp, set_d_h AS d_h
  FROM gravimetric_feed_rates_pw WHERE set_d_h > 0
 UNION ALL SELECT experiment, pioreactor_unit || ' | Measured D', timestamp, effective_d_h
  FROM gravimetric_feed_rates WHERE effective_d_h IS NOT NULL
 UNION ALL SELECT experiment, pioreactor_unit || ' | D per dose', timestamp, d_h FROM (
  SELECT d.experiment, d.pioreactor_unit, d.timestamp, d.measured_ml / d.reported_ml * (
    SELECT p.set_d_h FROM gravimetric_feed_rates_pw p
     WHERE p.experiment = d.experiment AND p.pioreactor_unit = d.pioreactor_unit
      AND p.timestamp <= d.timestamp AND p.set_d_h > 0
     ORDER BY p.timestamp DESC LIMIT 1) AS d_h
  FROM gravimetric_doses d WHERE d.valid = 1 AND d.measured_ml IS NOT NULL AND d.reported_ml > 0)
 WHERE d_h IS NOT NULL;
-- Pioreactor colours a chart series only when its name IS a unit name, so the measured D is the series
-- '<unit>' and the set D is '<unit> | Set D'. View of development builds; not used by the current chart.
CREATE VIEW IF NOT EXISTS gravimetric_dilution AS
 SELECT experiment, pioreactor_unit, timestamp, effective_d_h AS d_h
  FROM gravimetric_feed_rates WHERE effective_d_h IS NOT NULL
 UNION ALL SELECT experiment, pioreactor_unit || ' | Set D', timestamp, set_d_h
  FROM gravimetric_feed_rates_pw WHERE set_d_h > 0;
-- One row per D summary of the job, with the settings and the numbers behind it.
CREATE TABLE IF NOT EXISTS gravimetric_d_summary (
 experiment TEXT NOT NULL, pioreactor_unit TEXT NOT NULL, timestamp TEXT NOT NULL,
 status TEXT NOT NULL, effective_d_h REAL, d_uncertainty_pct REAL, set_d_h REAL,
 mean_dose_ml REAL, dose_sd_ml REAL, set_dose_ml REAL, doses_used INTEGER, doses_total INTEGER, hours_used REAL,
 window_hours REAL, min_doses INTEGER, max_uncertainty_pct REAL, culture_volume_ml REAL, volume_source TEXT, density_g_ml REAL
);
CREATE INDEX IF NOT EXISTS gravimetric_d_summary_ix ON gravimetric_d_summary(experiment,pioreactor_unit,timestamp);
-- THE D line, recomputed from the stored doses every time it is read: a changed averaging window
-- redraws the past too. One row per dosing cycle, at its end. Same rule as dline.py (its docstring
-- explains it; tests/test_dline.py compares the two). effective_d_h is NULL when D may not be shown.
CREATE VIEW IF NOT EXISTS gravimetric_d_points AS
WITH
 cfg AS (SELECT experiment,pioreactor_unit,window_hours AS w,min_doses AS mn,max_uncertainty_pct AS mx FROM (
   SELECT *,ROW_NUMBER() OVER (PARTITION BY experiment,pioreactor_unit ORDER BY timestamp DESC) AS k FROM gravimetric_d_summary) WHERE k=1),
 dose AS (SELECT experiment,pioreactor_unit,timestamp,(julianday(timestamp)-2461000.5)*24 AS s,
   CASE WHEN valid=1 AND COALESCE(reason,'') NOT IN ('low_delivery','dose_not_delivered','line_filling') THEN measured_ml END AS ml,
   (SELECT COUNT(*) FROM gravimetric_setpoint_events p WHERE p.experiment=d.experiment AND p.pioreactor_unit=d.pioreactor_unit AND p.timestamp<=d.timestamp) AS seg
   FROM gravimetric_doses d WHERE COALESCE(reason,'')<>'pump_calibration'
    -- MQTT may deliver a dose record twice: it counts once
    AND NOT EXISTS (SELECT 1 FROM gravimetric_doses x WHERE x.experiment=d.experiment AND x.pioreactor_unit=d.pioreactor_unit AND x.timestamp=d.timestamp AND x.rowid<d.rowid)),
 cyc AS (SELECT *,LEAD(s) OVER u AS e,LEAD(timestamp) OVER u AS end_ts,LEAD(seg) OVER u AS seg2 FROM dose WINDOW u AS (PARTITION BY experiment,pioreactor_unit ORDER BY timestamp)),
 c1 AS (SELECT experiment,pioreactor_unit,end_ts,seg,s,e,e-s AS t,ml,ROW_NUMBER() OVER (PARTITION BY experiment,pioreactor_unit,seg ORDER BY e-s) AS r,
   COUNT(*) OVER (PARTITION BY experiment,pioreactor_unit,seg) AS cn FROM cyc WHERE e IS NOT NULL AND seg=seg2),
 med0 AS (SELECT experiment,pioreactor_unit,seg,AVG(t) AS m FROM c1 WHERE r IN ((cn+1)/2,(cn+2)/2) GROUP BY 1,2,3),
 med AS (SELECT experiment,pioreactor_unit,seg,m,CASE WHEN AVG(abs(t-m)<.1*m)>=.8 THEN 1.5 ELSE 2.5 END*m AS lim FROM c1 JOIN med0 USING (experiment,pioreactor_unit,seg) GROUP BY 1,2,3),
 c2 AS (SELECT c1.*,med.m,COALESCE(cfg.mn,5) AS mn,COALESCE(cfg.mx,10) AS mx,MAX(COALESCE(cfg.w,12),(COALESCE(cfg.mn,5)+1)*med.m) AS w,
   t<=med.lim AS fed,CASE WHEN t<=med.lim THEN ml END AS y,CASE WHEN t<=med.lim AND ml IS NOT NULL THEN t END AS x
   FROM c1 JOIN med USING (experiment,pioreactor_unit,seg) LEFT JOIN cfg USING (experiment,pioreactor_unit)),
 c3 AS (SELECT *,SUM(x) OVER g AS cx,SUM(y) OVER g AS cy,COUNT(x) OVER g AS i,e/(w+1/3600.0) AS q FROM c2
   WINDOW g AS (PARTITION BY experiment,pioreactor_unit,seg ORDER BY e ROWS UNBOUNDED PRECEDING)),
 -- the previous valid dose, for the lag-1 products
 v AS (SELECT *,LAG(x) OVER h AS x1,LAG(y) OVER h AS y1 FROM c3 WHERE x IS NOT NULL WINDOW h AS (PARTITION BY experiment,pioreactor_unit,seg ORDER BY e)),
 c4 AS (SELECT c3.*,v.x1,v.y1 FROM c3 LEFT JOIN v USING (experiment,pioreactor_unit,seg,e)),
 a AS (SELECT experiment,pioreactor_unit,seg,end_ts,e,m,mn,mx,w,x,
   COUNT(x) OVER f AS n,SUM(fed) OVER f AS nall,SUM(x) OVER f AS tx,SUM(y) OVER f AS ty,
   SUM(y*y) OVER f AS yy,SUM(x*y) OVER f AS xy,SUM(x*x) OVER f AS xx,
   SUM(CASE WHEN x IS NOT NULL THEN cx END) OVER f AS sx,SUM(CASE WHEN x IS NOT NULL THEN cy END) OVER f AS sy,
   SUM(CASE WHEN x IS NOT NULL THEN cx*cx END) OVER f AS sxx,SUM(CASE WHEN x IS NOT NULL THEN cx*cy END) OVER f AS sxy,
   COALESCE(cx,0) AS cx9,COALESCE(cy,0) AS cy9,MAX(CASE WHEN x IS NOT NULL THEN e END) OVER f AS last_e,
   SUM(CASE WHEN fed THEN t END) OVER f AS ta,SUM(CASE WHEN fed THEN t*t END) OVER f AS taa,
   SUM(y*y1) OVER f AS lyy,SUM(y*x1+x*y1) OVER f AS lxy,SUM(x*x1) OVER f AS lxx,
   MIN(CASE WHEN x IS NOT NULL THEN i END) OVER f AS i0
   FROM c4 WINDOW f AS (PARTITION BY experiment,pioreactor_unit,seg ORDER BY q RANGE BETWEEN 1 PRECEDING AND CURRENT ROW)),
 b AS (SELECT a.*,v.y AS fy,v.x AS fx,v.y1 AS fy1,v.x1 AS fx1,cx9-tx AS ox,cy9-ty AS oy FROM a
   LEFT JOIN (SELECT experiment,pioreactor_unit,seg,i,x,y,x1,y1 FROM v) v ON v.experiment=a.experiment AND v.pioreactor_unit=a.pioreactor_unit AND v.seg=a.seg AND v.i=a.i0),
 r AS (SELECT *,((n+1)*(sxy+ox*oy)-(sx+ox)*(sy+oy))/((n+1)*(sxx+ox*ox)-(sx+ox)*(sx+ox)) AS rate,ty/tx AS k,
   -- sum of squared residuals and of lag-1 products around the mean rate; the first dose's pair reaches outside the window
   yy-2*ty/tx*xy+ty/tx*ty/tx*xx AS ss,
   COALESCE(lyy,0)-COALESCE(fy*fy1,0)-ty/tx*(COALESCE(lxy,0)-COALESCE(fy*fx1+fx*fy1,0))+ty/tx*ty/tx*(COALESCE(lxx,0)-COALESCE(fx*fx1,0)) AS sl FROM b),
 r1 AS (SELECT *,CASE WHEN ss>1e-15 THEN sl/ss ELSE 0 END AS rho FROM r),
 r2 AS (SELECT *,MIN(.9,MAX(0.0,rho+(1.0+4*MAX(rho,0.0))/n)) AS ac FROM r1),
 z AS (SELECT *,CASE WHEN n>=3 AND rate>0 THEN 100/rate*sqrt(MAX(ss,0)/(n-1)*6.0*(n*n+2*n+2)/(5.0*n*(n+1)*(n+2))*n/tx*n/tx*(1+ac)/(1-ac))
   *(1.96+2.3724/(n-1)+2.8226/((n-1)*(n-1))+2.556/((n-1)*(n-1)*(n-1)))/1.96 END AS unc FROM r2),
 o AS (SELECT z.*,CASE WHEN last_e IS NULL AND COALESCE(nall,0)<3 THEN 'collecting' WHEN last_e IS NULL OR e-last_e>3*m+1/3600.0 THEN 'no_recent_good_dose'
   WHEN n<nall AND nall>1 AND sqrt(MAX(taa/nall-ta/nall*ta/nall,0))>.25*ta/nall THEN 'irregular'
   WHEN n<mn OR tx<.5*w-1/3600.0 THEN 'collecting' WHEN unc IS NULL OR unc>mx THEN 'uncertain' ELSE 'ok' END AS status,
   -- volume and set D at that time; rows of development builds are in the older table
   COALESCE((SELECT culture_volume_ml FROM gravimetric_d_summary c WHERE c.experiment=z.experiment AND c.pioreactor_unit=z.pioreactor_unit AND c.timestamp<=z.end_ts AND c.culture_volume_ml>0 ORDER BY c.timestamp DESC LIMIT 1),
     (SELECT culture_volume_ml FROM gravimetric_feed_rates_pw c WHERE c.experiment=z.experiment AND c.pioreactor_unit=z.pioreactor_unit AND c.timestamp<=z.end_ts AND c.culture_volume_ml>0 ORDER BY c.timestamp DESC LIMIT 1)) AS vol,
   COALESCE((SELECT set_d_h FROM gravimetric_d_summary c WHERE c.experiment=z.experiment AND c.pioreactor_unit=z.pioreactor_unit AND c.timestamp<=z.end_ts ORDER BY c.timestamp DESC LIMIT 1),
     (SELECT set_d_h FROM gravimetric_feed_rates_pw c WHERE c.experiment=z.experiment AND c.pioreactor_unit=z.pioreactor_unit AND c.timestamp<=z.end_ts ORDER BY c.timestamp DESC LIMIT 1)) AS set_d_h FROM z)
SELECT experiment,pioreactor_unit,end_ts AS timestamp,CASE WHEN status='ok' AND vol IS NULL THEN 'no_culture_volume' ELSE status END AS status,
 CASE WHEN status='ok' THEN rate/vol END AS effective_d_h,unc AS d_uncertainty_pct,set_d_h,
 CASE WHEN status='ok' THEN ln(2)*vol/rate END AS doubling_time_h,ty/n AS mean_dose_ml,n AS doses_used,nall AS doses_total,tx AS hours_used,w AS window_hours FROM o;
-- The chart 'Effective dilution rate D': '<unit>' = the effective D, '<unit> | Set D' = the set D.
-- Where D may not be shown the line must break, but Pioreactor's time_series route drops NULL and
-- joins the points on both sides. So values are given with 5 decimals, and the first hidden point
-- repeats the last D with a mark in the 7th decimal; the chart's y_transformation turns a marked
-- point into a gap. The mark exists in this drawing view only: no table and no export has it.
-- 1.2.4: the set D line does not depend on the scale or on restarts of this job. It breaks only where a summary
-- says that there is no set D (dosing off, or not a chemostat) and none comes back within an hour. The rows of
-- 1.0-1.1 are not used for a break: they could be written before the job had read the dosing settings.
-- A new name (it was gravimetric_d_line in 1.2.0-1.2.3), because a view that exists is not replaced.
CREATE VIEW IF NOT EXISTS gravimetric_d_line_v2 AS
 SELECT experiment,pioreactor_unit,timestamp,COALESCE(round(effective_d_h,5),round(before,5)+0.0000005) AS d_h FROM (
  SELECT *,LAG(effective_d_h) OVER (PARTITION BY experiment,pioreactor_unit ORDER BY timestamp) AS before FROM gravimetric_d_points)
  WHERE effective_d_h IS NOT NULL OR before IS NOT NULL
 UNION ALL SELECT experiment,pioreactor_unit||' | Set D',timestamp,COALESCE(round(set_d_h,5),round(before,5)+0.0000005) FROM (
  SELECT experiment,pioreactor_unit,timestamp,set_d_h,LAG(set_d_h) OVER (PARTITION BY experiment,pioreactor_unit ORDER BY timestamp) AS before FROM (
   SELECT experiment,pioreactor_unit,timestamp,set_d_h FROM gravimetric_d_summary s WHERE set_d_h>0 OR NOT EXISTS (
     SELECT 1 FROM gravimetric_d_summary n WHERE n.experiment=s.experiment AND n.pioreactor_unit=s.pioreactor_unit AND n.set_d_h>0
      AND n.timestamp>s.timestamp AND n.timestamp<strftime('%Y-%m-%dT%H:%M:%S',s.timestamp,'+1 hour'))
   UNION ALL SELECT experiment,pioreactor_unit,timestamp,set_d_h FROM gravimetric_feed_rates_pw WHERE set_d_h>0
   -- a change of the set D is a vertical step: the old value up to the moment of the change
   UNION ALL SELECT experiment,pioreactor_unit,timestamp,previous_set_d_h FROM gravimetric_setpoint_events WHERE previous_set_d_h>0))
  WHERE set_d_h>0 OR before>0;
-- Export 'D as shown': what the card said at the time, with the settings and the numbers behind it.
-- Rows of development builds are included (they had fewer columns).
CREATE VIEW IF NOT EXISTS gravimetric_d_log AS
 SELECT * FROM gravimetric_d_summary
 UNION ALL SELECT f.experiment,f.pioreactor_unit,f.timestamp,f.status,f.effective_d_h,f.d_uncertainty_pct,f.set_d_h,NULL,NULL,NULL,f.valid_events,f.total_events,NULL,
  f.window_h,NULL,NULL,f.culture_volume_ml,f.volume_source,NULL FROM gravimetric_feed_summary f;
-- The set D line gets a faded shade of the unit's own colour by itself, in every
-- experiment. The job asks for it (topic chart_color); the trigger writes one row into Pioreactor's
-- chart colours. It never touches a colour somebody chose: it only adds a missing row, or changes a row
-- that still has the colour written here before. A colour nobody chose is Pioreactor's default: the
-- unit's place in its palette. A failure here cannot stop any measurement row (own topic, own table).
CREATE TABLE IF NOT EXISTS gravimetric_chart_colors (experiment TEXT NOT NULL,pioreactor_unit TEXT NOT NULL,timestamp TEXT NOT NULL,color TEXT);
CREATE TRIGGER IF NOT EXISTS gravimetric_set_d_color AFTER INSERT ON gravimetric_chart_colors BEGIN
 UPDATE gravimetric_chart_colors SET color=(
  WITH base AS (SELECT COALESCE((SELECT upper(color) FROM experiment_unit_colors WHERE experiment=NEW.experiment AND pioreactor_unit=NEW.pioreactor_unit),
   '#'||substr('0077BB009988CC3311D17703904867254ACE268036EE3377A670F37C92BE6A3D9A58502F950681C184738298212B5957A67EBB1197CA739925BE5F292CA31944521033A02C1A9E91311535',
    1+6*((SELECT count(*) FROM experiment_worker_assignments WHERE experiment=NEW.experiment AND pioreactor_unit<NEW.pioreactor_unit)%25),6)) AS c),
  hex AS (SELECT c,'0123456789ABCDEF' AS h FROM base WHERE length(c)=7)
  SELECT printf('#%02X%02X%02X',(255+16*(instr(h,substr(c,2,1))-1)+instr(h,substr(c,3,1)))/2,(255+16*(instr(h,substr(c,4,1))-1)+instr(h,substr(c,5,1)))/2,
   (255+16*(instr(h,substr(c,6,1))-1)+instr(h,substr(c,7,1)))/2) FROM hex) WHERE rowid=NEW.rowid;
 UPDATE experiment_unit_colors SET color=(SELECT color FROM gravimetric_chart_colors WHERE rowid=NEW.rowid)
  WHERE experiment=NEW.experiment AND pioreactor_unit=NEW.pioreactor_unit||' | Set D'
   AND color=(SELECT color FROM gravimetric_chart_colors WHERE experiment=NEW.experiment AND pioreactor_unit=NEW.pioreactor_unit AND rowid<NEW.rowid AND color IS NOT NULL ORDER BY rowid DESC LIMIT 1)
   AND (SELECT color FROM gravimetric_chart_colors WHERE rowid=NEW.rowid) IS NOT NULL;
 INSERT OR IGNORE INTO experiment_unit_colors(experiment,pioreactor_unit,color)
  SELECT NEW.experiment,NEW.pioreactor_unit||' | Set D',color FROM gravimetric_chart_colors WHERE rowid=NEW.rowid AND color IS NOT NULL;
END;
-- Optional waste scale (job gravimetric_waste). Never part of the effective D.
CREATE TABLE IF NOT EXISTS gravimetric_waste_doses (experiment TEXT NOT NULL,pioreactor_unit TEXT NOT NULL,timestamp TEXT NOT NULL,valid INTEGER NOT NULL,reason TEXT,
 measured_ml REAL,reported_ml REAL,noise_g REAL,pump_s REAL,pre_duration_s REAL,post_duration_s REAL,rejected_fraction REAL,pre_n INTEGER,post_n INTEGER,reservoir_number INTEGER);
CREATE INDEX IF NOT EXISTS gravimetric_waste_doses_ix ON gravimetric_waste_doses(experiment,pioreactor_unit,timestamp);
CREATE TABLE IF NOT EXISTS gravimetric_waste_mass (experiment TEXT NOT NULL,pioreactor_unit TEXT NOT NULL,timestamp TEXT NOT NULL,mass_g REAL NOT NULL);
CREATE INDEX IF NOT EXISTS gravimetric_waste_mass_ix ON gravimetric_waste_mass(experiment,pioreactor_unit,timestamp);
-- In and out side by side: each waste run with the media dose of the same exchange (up to 10 min before it).
CREATE VIEW IF NOT EXISTS gravimetric_in_out AS
 SELECT w.experiment,w.pioreactor_unit,w.timestamp,m.measured_ml AS media_in_ml,w.measured_ml AS waste_out_ml,m.measured_ml-w.measured_ml AS in_minus_out_ml,m.reason AS media_reason,w.reason AS waste_reason
 FROM gravimetric_waste_doses w LEFT JOIN gravimetric_doses m ON m.experiment=w.experiment AND m.pioreactor_unit=w.pioreactor_unit AND m.timestamp=(
  SELECT max(x.timestamp) FROM gravimetric_doses x WHERE x.experiment=w.experiment AND x.pioreactor_unit=w.pioreactor_unit
   AND x.timestamp BETWEEN strftime('%Y-%m-%dT%H:%M:%S',w.timestamp,'-10 minutes') AND strftime('%Y-%m-%dT%H:%M:%S',w.timestamp,'+30 seconds'));
-- 1.3: the chart 'Pump delivery, % of set': 100 x the mean measured dose / the mean set dose of the doses in the
-- averaging window, one row per dosing cycle at its end, as in gravimetric_d_points (same doses, same window). One difference:
-- it starts again after a bottle change (not after a bottle that was only lifted) and after line filling. delivery_pct is NULL with
-- fewer than 5 good doses since then, or when the newest good dose is more than 3 cycles old. Same rule as dline.delivery().
CREATE VIEW IF NOT EXISTS gravimetric_pump_delivery AS
WITH
 cfg AS (SELECT experiment,pioreactor_unit,window_hours AS w,min_doses AS mn FROM (
   SELECT *,ROW_NUMBER() OVER (PARTITION BY experiment,pioreactor_unit ORDER BY timestamp DESC) AS k FROM gravimetric_d_summary) WHERE k=1),
 dose AS (SELECT experiment,pioreactor_unit,timestamp,(julianday(timestamp)-2461000.5)*24 AS s,
   CASE WHEN valid=1 AND COALESCE(reason,'') NOT IN ('low_delivery','dose_not_delivered','line_filling') THEN measured_ml END AS ml,
   CASE WHEN reported_ml>0 THEN reported_ml ELSE (SELECT set_dose_ml FROM gravimetric_d_summary c WHERE c.experiment=d.experiment AND c.pioreactor_unit=d.pioreactor_unit
     AND c.timestamp<=d.timestamp AND c.set_dose_ml>0 ORDER BY c.timestamp DESC LIMIT 1) END AS set_ml,
   (SELECT COUNT(*) FROM gravimetric_setpoint_events p WHERE p.experiment=d.experiment AND p.pioreactor_unit=d.pioreactor_unit AND p.timestamp<=d.timestamp) AS seg,
   (SELECT COUNT(*) FROM gravimetric_reservoir_events p WHERE p.experiment=d.experiment AND p.pioreactor_unit=d.pioreactor_unit AND p.timestamp<=d.timestamp AND COALESCE(p.reason,'')<>'detected_lift')
    +SUM(COALESCE(reason,'')='line_filling') OVER (PARTITION BY experiment,pioreactor_unit ORDER BY timestamp) AS fill
   FROM gravimetric_doses d WHERE COALESCE(reason,'')<>'pump_calibration'
    AND NOT EXISTS (SELECT 1 FROM gravimetric_doses x WHERE x.experiment=d.experiment AND x.pioreactor_unit=d.pioreactor_unit AND x.timestamp=d.timestamp AND x.rowid<d.rowid)),
 cyc AS (SELECT *,LEAD(s) OVER u AS e,LEAD(timestamp) OVER u AS end_ts,LEAD(seg) OVER u AS seg2 FROM dose WINDOW u AS (PARTITION BY experiment,pioreactor_unit ORDER BY timestamp)),
 c1 AS (SELECT *,e-s AS t,ROW_NUMBER() OVER (PARTITION BY experiment,pioreactor_unit,seg ORDER BY e-s) AS r,
   COUNT(*) OVER (PARTITION BY experiment,pioreactor_unit,seg) AS cn FROM cyc WHERE e IS NOT NULL AND seg=seg2),
 med0 AS (SELECT experiment,pioreactor_unit,seg,AVG(t) AS m FROM c1 WHERE r IN ((cn+1)/2,(cn+2)/2) GROUP BY 1,2,3),
 med AS (SELECT experiment,pioreactor_unit,seg,m,CASE WHEN AVG(abs(t-m)<.1*m)>=.8 THEN 1.5 ELSE 2.5 END*m AS lim FROM c1 JOIN med0 USING (experiment,pioreactor_unit,seg) GROUP BY 1,2,3),
 c2 AS (SELECT c1.*,med.m,MAX(COALESCE(cfg.w,12),(COALESCE(cfg.mn,5)+1)*med.m) AS w,t<=med.lim AND ml IS NOT NULL AND set_ml>0 AS good
   FROM c1 JOIN med USING (experiment,pioreactor_unit,seg) LEFT JOIN cfg USING (experiment,pioreactor_unit)),
 c3 AS (SELECT *,e/(w+1/3600.0) AS q FROM c2),
 a AS (SELECT experiment,pioreactor_unit,end_ts,e,m,w,SUM(CASE WHEN good THEN ml END) OVER f AS ty,SUM(CASE WHEN good THEN set_ml END) OVER f AS ts,
   SUM(good) OVER f AS n,MAX(CASE WHEN good THEN e END) OVER f AS last_e
   FROM c3 WINDOW f AS (PARTITION BY experiment,pioreactor_unit,seg,fill ORDER BY q RANGE BETWEEN 1 PRECEDING AND CURRENT ROW))
SELECT experiment,pioreactor_unit,end_ts AS timestamp,CASE WHEN n>=5 AND e-last_e<=3*m+1/3600.0 THEN 100*ty/ts END AS delivery_pct,
 ty/n AS mean_dose_ml,ts/n AS set_dose_ml,COALESCE(n,0) AS doses_used,w AS window_hours FROM a;
-- What the chart draws: '<unit>' and one 100 % line for all units. A gap works as in gravimetric_d_line_v2: values have 2 decimals,
-- and the first hidden point repeats the last value with a mark in the 4th decimal.
CREATE VIEW IF NOT EXISTS gravimetric_pump_delivery_line AS
WITH p AS (SELECT experiment,pioreactor_unit,timestamp,delivery_pct,LAG(delivery_pct) OVER (PARTITION BY experiment,pioreactor_unit ORDER BY timestamp) AS before
 FROM gravimetric_pump_delivery)
 SELECT experiment,pioreactor_unit,timestamp,COALESCE(round(delivery_pct,2),round(before,2)+0.0005) AS pct FROM p WHERE delivery_pct IS NOT NULL OR before IS NOT NULL
 UNION ALL SELECT experiment,'Set dose (100 %)',MIN(timestamp),100.0 FROM p WHERE delivery_pct IS NOT NULL GROUP BY experiment
 UNION ALL SELECT experiment,'Set dose (100 %)',MAX(timestamp),100.0 FROM p WHERE delivery_pct IS NOT NULL GROUP BY experiment HAVING MAX(timestamp)>MIN(timestamp);
-- The 100 % line is grey. Without a row Pioreactor gives it the next colour of its palette, as if it were a unit. It only adds a
-- missing row: a colour somebody chose stays.
CREATE TRIGGER IF NOT EXISTS gravimetric_set_dose_color AFTER INSERT ON gravimetric_chart_colors BEGIN
 INSERT OR IGNORE INTO experiment_unit_colors(experiment,pioreactor_unit,color) VALUES(NEW.experiment,'Set dose (100 %)','#8A8A8A');
END;
