# Printing

All STL files are in millimetres, at 100% scale and **already in print orientation**. Do not rotate or auto-scale them.

## Settings (both versions)

| Setting | Value |
|---|---|
| Material | PETG, dry |
| Nozzle | 0.4 mm |
| Layer height | 0.20 mm |
| Walls | 4 |
| Top and bottom layers | 6 and 6 |
| Infill | 35%. Spacer and bottle rings: 100% |
| Supports | None |
| Brim | None on the v0.6H base, because the underside must stay flat |

These settings are a starting point. The v0.6H files have not been run through a slicer by us.

## Orientation

| Part | On the print bed |
|---|---|
| 01 base, 01T coupon | Flat underside down |
| 02 weigh pan | Smooth bottle face down, ribs up |
| 03 spacer | Flat |
| 04 / 05 rings | Top rim down, pins up |
| 06 table anchor | Flat base down |

## Print the v0.6H coupon first

`01T_strip_test_coupon_v06H.stl` is the Nano end of the base on its own, about 19 g. Use it to check your own board before you spend time on the full base:

- The Nano rests on the central pedestal and **no pin or solder joint touches the floor**. There is room for 15 mm below the board.
- The USB plug goes in through the notch without lifting the board.
- A cable tie passes through the tunnel in the USB tab.

## v0.6H rings

The four 100 ml rings differ only in inner diameter (56.6, 57.2, 57.8 and 58.4 mm), because glass bottles vary. Print all four, try them on your bottle, and keep the **smallest one the bottle still drops into freely**. The 250 ml set (70.6 to 72.4 mm) works the same way and is only needed for that bottle.

These rings are 18 mm high. They use the same pins as the 6 mm rings of v0.5.1, so they also fit the v0.5.1 pan.

## Check in the slicer preview

- v0.6H base: the cable tie tunnels (4.0 x 2.4 mm) are open from side to side: one in the USB tab, two on the floor beside the load cell step.
- v0.6H base: the four 1 mm recesses in the underside stay open.
- Both bases: the short bridges over the screw head recesses in the underside.

## Control dimensions

| Part | Size (mm) |
|---|---|
| 01 base v0.6H | 120 x 115 x 23 |
| 01T coupon v0.6H | 34.5 x 74.7 x 19 |
| 01 base v0.5.1 | 88 x 84 x 22 |
| 02 weigh pan | 86 x 84 x 8, stop-access holes 5.0, ring pin holes 3.8 |
| 03 spacer | 24 x 14 x 4 |
| Ring 100 ml v0.6H | 20.4 high including the pins |
| Rings v0.5.1 | inner diameter 58.6 (100 ml) and 72.6 (250 ml) |
| 06 table anchor | 28 x 18 x 10 |

Remove elephant foot and strings. Do not sand the faces that touch the load cell or the spacer.
