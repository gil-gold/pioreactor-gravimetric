# Bill of materials (one unit)

## Printed parts

| No. | Part | File | Qty |
|---|---|---|---|
| 01 | Fixed base | `01_fixed_base.stl` | 1 |
| 02 | Weigh pan | `02_weigh_pan_v051.stl` | 1 |
| 03 | Spacer | `03_live_spacer.stl` | 1 (print a spare, it is small) |
| 04 | Ring for a 250 ml bottle | `04_guide_250ml.stl` | 1, if you use that bottle |
| 05 | Ring for a 100 ml bottle | `05_guide_100ml.stl` | 1, if you use that bottle |
| 06 | Table anchor for the tubing | `06_fixed_table_anchor.stl` | 1 |

## Electronics

We used a pre-wired generic kit: load cell, HX711 module and a Nano-compatible board, soldered together by the seller. Its parts are unbranded. You can buy the parts separately and wire them as shown in [WIRING.md](WIRING.md).

| Part | Specification | Qty |
|---|---|---|
| Load cell | Bar type, **1 kg**, **80 x 12.7 x 12.7 mm**, full bridge, 4 wires. Two **M5** threaded holes at one end and two **M4** at the other, **15 mm** apart in each pair. | 1 |
| HX711 module | Generic board, channel A, 5 V supply, set to 10 samples per second. Ours is about 34 x 20 mm. | 1 |
| Microcontroller | Arduino Nano or compatible: **ATmega328P**, 5 V, **Mini-USB** socket. Our boards have an FT232R USB chip. | 1 |
| USB cable | USB-A to Mini-USB. We used 0.5 m. | 1 |
| Cable between HX711 and Nano | 4 wires. Ours look about 10–15 cm long in photos; we have not measured them. | 1 |

**The load cell dimensions matter.** The base, spacer and pan are made for this exact size and hole pattern. A simplified model is in `reference/load_cell_1kg_envelope.step`.

### Branded equivalents

These are close equivalents with public product pages. **We have not built a unit with them.**

| Part | Example | Check before you buy |
|---|---|---|
| Load cell | [Adafruit 4540, 1 kg, 4 wires](https://www.adafruit.com/product/4540) | The page gives 80 x 12.7 x 12.7 mm but not the thread sizes or hole spacing. Compare those with the table above. |
| HX711 module | [SparkFun SEN-13879](https://www.sparkfun.com/products/13879) | The rate can be set to 10 or 80 samples per second; use 10. |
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

| Part | Quantity |
|---|---|
| Double-sided foam tape, about 1 mm thick (or Dual Lock) | enough to fix both boards to the bench or to a tray |
| Cable ties, up to 3.6 mm wide and 2.2 mm thick | 2, plus 1–2 for the tubing |
| Rubber feet | 4 equal feet, at least 3 mm high |
| Reference mass | 1, for calibration |
