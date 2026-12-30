# Changelog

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
