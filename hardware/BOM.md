# Bill of materials (one unit)

## Printed parts

| No. | Part | v0.6H | v0.5.1 | Qty |
|---|---|---|---|---|
| 01 | Fixed base | `01_fixed_base_v06H.stl` | `01_fixed_base.stl` | 1 |
| 02 | Weigh pan | `02_weigh_pan_v051.stl` | same file | 1 |
| 03 | Spacer | `03_live_spacer.stl` | same file | 1 (print a spare, it is small) |
| 04 / 05 | Bottle ring | set of 4 inner diameters, use one | `05_guide_100ml.stl` or `04_guide_250ml.stl` | 1 in use |
| 06 | Table anchor for the tubing | `06_fixed_table_anchor.stl` | same file | 1 |
| 01T | Test coupon | `01T_strip_test_coupon_v06H.stl` | not needed | 1, printed first |

About 200 g of PETG for a v0.6H set with the coupon and four 100 ml rings. This is estimated from part volume, not from a slicer.

## Electronics

We used a pre-wired generic kit: load cell, HX711 module and a Nano-compatible board, soldered together by the seller. Its parts are unbranded. You can buy the parts separately and wire them as shown in [WIRING.md](WIRING.md).

| Part | Specification | Qty |
|---|---|---|
| Load cell | Bar type, **1 kg**, **80 x 12.7 x 12.7 mm**, full bridge, 4 wires. Two **M5** threaded holes at one end and two **M4** at the other, **15 mm** apart in each pair. | 1 |
| HX711 module | Generic board, channel A, 5 V supply, set to 10 samples per second. v0.6H is drawn for a board of about 34 x 20 mm. | 1 |
| Microcontroller | Arduino Nano or compatible: **ATmega328P**, 5 V, **Mini-USB** socket. Our boards have an FT232R USB chip. | 1 |
| USB cable | USB-A to Mini-USB. We used 0.5 m. | 1 |
| Cable between HX711 and Nano | 4 wires. Ours is about 40 cm long; v0.6H stores up to about 41 cm of 4 mm cable around the post. Shorter is fine. | 1 |

**The load cell dimensions matter.** The base, spacer and pan are made for this exact size and hole pattern. A simplified model is in `reference/load_cell_1kg_envelope.step`.

A Nano-compatible board with USB-C has not been checked against the v0.6H strip.

### Branded equivalents

These are close equivalents with public product pages. **We have not built a unit with them.**

| Part | Example | Check before you buy |
|---|---|---|
| Load cell | [Adafruit 4540, 1 kg, 4 wires](https://www.adafruit.com/product/4540) | The page gives 80 x 12.7 x 12.7 mm but not the thread sizes or hole spacing. Compare those with the table above. |
| HX711 module | [SparkFun SEN-13879](https://www.sparkfun.com/products/13879) | The rate can be set to 10 or 80 samples per second; use 10. Compare the board size with the 34 x 20 mm that v0.6H is drawn for. |
| Microcontroller | [Arduino Nano, A000005](https://store.arduino.cc/products/arduino-nano) | ATmega328, Mini-USB. Other boards of the Nano family use different chips or USB sockets. |

## Screws and nuts

| Part | Where | Qty |
|---|---|---|
| M5 x 12 screw | Load cell to base, from below | 2 |
| M5 washer, 1.0 mm thick | Under the M5 heads | 2 |
| M4 x 12 screw | Pan and spacer to the load cell | 2 |
| M4 washer, 0.8 mm thick | Under those M4 heads | 2 |
| M4 x 16 screw, head **larger than 5 mm** | Overload stops | 4 |
| M4 nyloc nut (DIN 985), 7 mm across flats, up to 5 mm high | In the posts, for the stops | 4 |

**Do not use longer screws.** With the washers listed, the M5 and M4 x 12 screws go about 5 mm into the load cell. A longer screw can bottom out in the cell and damage it.

Any head type works if the tool fits: the stop screws are turned through a 5 mm hole in the pan (3 mm hex key or a PH1 screwdriver).

## Other

| Part | v0.6H | v0.5.1 |
|---|---|---|
| Double-sided foam tape, about 1 mm thick (or Dual Lock) | 2 pieces, about 10 x 20 and 16 x 28 mm | enough to fix both boards to the bench or to a tray |
| Cable ties, up to 3.6 mm wide and 2.2 mm thick | 3, plus 1–2 for the tubing | 2, plus 1–2 for the tubing |
| Rubber feet | optional: 4, 12–15 mm diameter, 2–4 mm high | 4 equal feet, at least 3 mm high |
| Reference mass | for calibration | for calibration |
