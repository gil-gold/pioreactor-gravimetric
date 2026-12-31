# pioreactor-gravimetric

A scale under the media bottle of a [Pioreactor](https://pioreactor.com). The plugin weighs every dose and shows the
**effective dilution rate D** next to the D you set in the dosing automation.

A peristaltic pump does not always deliver the volume it is asked for, and the Pioreactor has no way to know. This plugin
measures it. It only reads: it never runs a pump and never changes the experiment.

![Fields of the plugin on the Pioreactor card](https://raw.githubusercontent.com/gil-gold/pioreactor-gravimetric/main/docs/images/card.png)
![Chart: effective D and set D](https://raw.githubusercontent.com/gil-gold/pioreactor-gravimetric/main/docs/images/chart.png)

*Version 1.2.4 in a real run (the unit is renamed). In the gaps of the effective D the measurement was interrupted by our own tests.*

## What you need
- Pioreactor software **26.13**. Other versions were not tested.
- For every Pioreactor that is measured: a load cell, an HX711 board and an Arduino Nano on USB. See [Hardware](#hardware).
- Solid reference masses for the calibration: at least 2, better 3 or more, that cover the range from an empty to a full bottle.

## Install
Install the **same version on the leader and on every Pioreactor with a scale**, the leader first. Install on a Pioreactor
only when no experiment runs on it: step 2 stops every running activity.

1. Connect to the machine with SSH and install. Use `pio`, not `pios`, which installs on the whole cluster:
   ```bash
   pio plugins install pioreactor-gravimetric
   ```
   To install from a wheel file instead, add `--source <path to the .whl file>`.
   **Upgrading?** Run `pio plugins uninstall pioreactor-gravimetric` first. Without it the new version runs, but
   Pioreactor 26.13 keeps the old version number in its plugin list. Measurements, settings and calibrations stay.
2. On a Pioreactor with a scale, restart the web services, so that the calibration appears in the UI:
   ```bash
   sudo systemctl restart huey.service lighttpd.service
   ```
3. Check it with `tools/verify_install.py` from this repository. `errors` must be empty (use `--role leader` on the leader):
   ```bash
   /opt/pioreactor/venv/bin/python3 verify_install.py --role worker --expect 1.3.0
   ```
On the leader, the installation adds its own tables to the Pioreactor database. Uninstalling
(`pio plugins uninstall pioreactor-gravimetric`) does not delete measurements, settings or calibrations.

## Hardware
| HX711 | Arduino Nano |
|---|---|
| DT (DOUT) | D2 |
| SCK | D3 |
| VCC | 5 V |
| GND | GND |

1. Install the library **HX711 by Bogdan Necula (bogde)** in the Arduino IDE.
2. Open `firmware/gravimetric_scale/gravimetric_scale.ino`. Give each scale its own `DEVICE_ID` (`scale-01`, `scale-02`, ...).
3. Upload it and connect the Nano to a USB port of the Pioreactor.

Printed parts, bill of materials and assembly: [hardware/README.md](https://github.com/gil-gold/pioreactor-gravimetric/blob/main/hardware/README.md).

## Calibrate the scale
1. Stop **Gravimetric feed** if it is running. For a first calibration, connect only this scale.
2. In the UI: **Calibrations**, choose the Pioreactor, device `media_scale`, and start a new calibration.
3. Empty the scale and record zero.
4. For every mass: type its weight, place it alone, wait about 30 seconds, and measure.
5. Check the table and save. The new calibration becomes active. Older calibrations are kept.

![A calibration with zero and two masses](https://raw.githubusercontent.com/gil-gold/pioreactor-gravimetric/main/docs/images/calibration.png)

Calibrate in the same mechanical setup that you use in the experiment. Do not use water as a reference, because it
evaporates. The same steps run in the terminal with `pio calibrations run --device media_scale`.

A calibration belongs to one scale, by its `DEVICE_ID`. It is never used for another scale.

## Use
1. Put the bottle on the scale.
2. **Control > Activities > Gravimetric feed > Start**, at least 3 minutes before the dosing starts, so that the first dose is measured too.
3. Start the dosing automation as usual.

D appears after half of the averaging time and at least 5 good doses: after 6 hours with the default of 12 hours.

**Replacing the bottle:** replace it and take your hands away. It is detected, and no tare or calibration is needed. Keep the
line full: when it had to fill again, we saw weak or empty doses that began 2 to 3 hours after the change and lasted up to 8 hours.

### The card
| Field | Example | Meaning |
|---|---|---|
| Media scale: status | `Measuring` | What is happening now, see below |
| Media scale: D (1/h), mean ± 95% CI | `0.0222 ± 0.0006 (target 0.0273)` | The measured mean D, its 95% confidence interval (how well the mean is known), and the D that is set in the dosing automation. Without a measured D it shows `— (target 0.0273)` |
| Media scale: D is based on | `17 doses in 9 h (dose SD 6 %)` | How many doses are in the mean, the hours they cover, and how much single doses differ from each other (standard deviation). `16 of 17 doses` means that one was left out |
| Media scale: averaging time | `12 h` | The only setting. Longer is smoother, but slower to follow a real change |

The first three fields cannot be edited (Pioreactor draws every value on a grey background). The mean dose, the standard error of
the mean D, the doubling time (ln 2 / D, valid only at steady state) and the bottle weight are in the export.

### The status
| Status | What to do |
|---|---|
| `Measuring` | Compare the measured D with the target. If they differ for long, calibrate the media pump |
| `Wait, ...`, `Starting`, `Set D changed`, `Bottle changed` | Wait. The text says how much is missing |
| `Line filling (n)` | Weak doses after a bottle change. Keep an eye on it |
| `LOW FEED (n)` | The culture gets too little. Check the bottle, the line and the pump, in this order |
| `Uncertain, ±x %` | The 95% confidence interval is too wide, so D is hidden. Look for touching, wind, or a pulled tube |
| `Irregular doses`, `No good doses` | See the column `reason` in the export |
| `Set the volume` | Set the culture volume in Pioreactor |
| `Scale unplugged`, `No scale data`, `Scale frozen`, `Scale error` | Check the cable and the wiring, then the experiment log |

### Chart and export
- **Effective dilution rate D (1/h)** on the Overview page shows the effective D in the colour of the unit, and the set D in a
  lighter shade. A gap means that there was no D to trust.
- **Pump delivery, % of set** shows the mean measured dose as a percentage of the set dose, over the same averaging time. One line per
  unit, and a grey line at 100 %. It starts again after a bottle change or line filling, once there are 5 good doses. Weak and
  unmeasured doses are left out, as in D, so an interrupted feed is a gap here and `LOW FEED` on the card.
- The **Export data** page has six datasets that start with *Gravimetric*: doses, effective D, D as shown, events, bottle
  weight, and media in vs waste out.
- A dose that could not be measured is an **empty value with a reason, never 0**.

## How D is computed
1. The raw counts become grams with the active calibration, one median value per second.
2. **One dose:** a straight line is fitted to the 120 s before the pump and another to the 120 s after it, with 15 s left out on
   each side. The dose is the gap between the lines, divided by the density of the medium.
3. **Refused doses:** missing data, a knock, or a baseline that is not straight. **Weak doses** (below 60 % of the recent ones)
   are stored, but left out of D.
4. **D** is the slope of the cumulative dose volume against the feeding time over the averaging time, divided by the culture volume.
5. The uncertainty of D is the standard error of that slope, wider for few doses and for correlated errors. The card shows the 95%
   confidence interval, 1.96 times the standard error. D is hidden when the standard error is above 10 % (an interval of about ±20 %).
   The interval covers only the scatter between doses, not the calibration of the scale or the culture volume.
6. When the set D changes, the calculation starts again.

## Limits
- **Tested on one unit.** In one run of 130 doses of 0.3 mL with a real culture, the sum of the doses agreed within 1 % with
  weighing the bottle on a lab balance. Two weights of the bottle were compared, and evaporation was estimated.
- The random error of a single 0.3 mL dose is about 6 %. The standard error of D over 12 hours was 1 to 3.5 %.
- Neither of them includes errors that shift all values: the calibration of the scale (up to about 1 %) and the density of the medium
  (1.0 g/mL unless you change `density_g_ml`).
- D uses the culture volume that is set in Pioreactor, like any chemostat.
- Tested with a chemostat automation. With a turbidostat that slows down a lot, D can be a few percent high or disappear for a while.
- **Not tested:** several units with scales at the same time, and a second scale under the waste bottle
  (`pio run gravimetric_waste`), which was only simulated.
- The page of a single Pioreactor shows the charts without the set D and without the 100 % line. Pointing at a line shows only its
  value (the mean dose in mL, the number of doses and the uncertainty are in the *effective D* export), and pointing at a gap shows
  `NaN`. All of this comes from the Pioreactor UI.
- A bottle that is changed while `gravimetric_feed` is not running is not noticed. Start the job and switch on *Media scale: mark bottle
  replaced* once.
- **Before you update the Pioreactor software**, remove the two triggers that colour the set lines, and install the plugin again
  after the update. This does not delete data:
  ```bash
  sqlite3 ~/.pioreactor/storage/pioreactor.sqlite "DROP TRIGGER IF EXISTS gravimetric_set_d_color; DROP TRIGGER IF EXISTS gravimetric_set_dose_color;"
  ```

## Settings file
`~/.pioreactor/storage/gravimetric_feed/config.json` is written with the first calibration. `example_config.json` lists the keys.
Stop and start Gravimetric feed after editing it. The useful ones:

| Key | Meaning |
|---|---|
| `density_g_ml` | Density of the medium |
| `max_uncertainty_pct` | D is hidden above this standard error, in % (10) |
| `deviation_warn_pct` | Warn in the log about a lasting difference from the set D (10; 0 = off) |
| `line_fill_h` | Hours after a bottle change in which weak doses count as line filling (12) |
| `raw_log_path` | Write the raw readings to this file, one row per second (off) |

## Development
```bash
pip install pytest pyyaml
pytest
```
The tests run without a Pioreactor: its classes are replaced by small stand-ins. They do not replace a test on a real unit.
The rule for D exists twice, in `dline.py` (the card) and in `additional_sql.sql` (the chart and the export). `tests/test_dline.py`
checks that both give the same numbers, so change them together. The same holds for the pump delivery (`tests/test_delivery.py`).

## License
MIT, see [LICENSE](https://github.com/gil-gold/pioreactor-gravimetric/blob/main/LICENSE).

Milo Lab (G.I. Goldberg). This is a community plugin, not a product of Pioreactor Inc.
