# Changelog

## 1.3.0
- New chart on the Overview page, **Pump delivery, % of set**: the mean measured dose as a percentage of the set dose, over the same
  averaging time as D. One line per unit and one line at 100 %. It starts again after a bottle change and after line filling, so a slow
  change of the pump or the tubing can be seen. The measurement and D did not change.
- Every stored time now has a fraction of a second. Pioreactor's charts cannot read a time without one (about one in a million).

## 1.2.4
- The ± next to D on the card is now the 95% confidence interval of the mean D. It was the standard deviation between doses, which now
  stands next to the number of doses. The calculation of D and the exported data did not change.
- The set D line in the chart no longer breaks when this job restarts or the dosing stops for a short time. It breaks only when there
  is no set D for an hour or more (dosing off, or not a chemostat).

## 1.2.3
- The D chart starts at 0, so a change of a few percent no longer looks like a large drop. No change in the measurement.

## 1.2.2
First public release.

- Weighs the media bottle and measures every dose of the media pump.
- Effective dilution rate D with its uncertainty, next to the set D: on the card, in a chart and in the export.
- D is a regression over the last hours (12 by default). It continues after a restart and starts again when the set D changes.
- Multi-point calibration of the scale from the Pioreactor UI or the terminal.
- Detects bottle changes, line filling after a change, low feed, and scale faults.
- Six export datasets. A dose that could not be measured is empty, never 0.
- Optional second scale for the waste bottle, tested in simulation only.
- Firmware for an Arduino Nano with an HX711.

Earlier versions were development builds and were not published.
