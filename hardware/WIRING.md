# Wiring

The same for v0.6H and v0.5.1.

![Wiring diagram](images/wiring.png)

## Load cell to HX711

| Load cell | HX711 | Typical wire colour |
|---|---|---|
| Excitation + | E+ | red |
| Excitation - | E- | black |
| Signal - | A- | white |
| Signal + | A+ | green |

**The colours are typical, not verified for our cells.** Makers use different colours, so follow the datasheet of your cell. If the reading goes down when you add weight, first check that the cell is not mounted upside down, then swap A+ and A-.

## HX711 to Nano

| HX711 | Nano |
|---|---|
| VCC | 5V |
| GND | GND |
| DT (DOUT) | **D2** |
| SCK (CLK) | **D3** |

DT and SCK are easy to swap by mistake. If they are swapped, the reading is constant or meaningless. Check both wires with a multimeter in continuity mode before you upload the firmware.

## Firmware settings

- Firmware: `firmware/gravimetric_scale/gravimetric_scale.ino` in this repository. Set `DEVICE_ID` at the top of the file for each scale.
- Library: HX711 by Bogdan Necula (bogde), from the Arduino Library Manager.
- HX711 channel A, gain 128.
- HX711 set to 10 samples per second. On most modules this is the RATE pin tied to GND. Our two modules measured about 12 samples per second.
- USB serial at 115200 baud.

## USB identity

If you connect more than one scale to the same computer, do not rely on the USB serial number. Some low-cost boards carry the same number, and ours did. Identify each scale by its device ID in the firmware or by the USB port it is plugged into.
