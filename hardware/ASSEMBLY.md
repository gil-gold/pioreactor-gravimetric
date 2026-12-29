# Assembly

Part numbers are the ones in [BOM.md](BOM.md). Wire the electronics first, as in [WIRING.md](WIRING.md).

**Tools:** drivers for your screws, a 3 mm hex key or PH1 screwdriver that fits through a 5 mm hole, and a reference mass.

## v0.6H

> **Untested.** These steps come from the CAD model. No v0.6H unit had been assembled when they were written.

![Exploded view](images/v0.6H_exploded.png)

1. **Feet (optional).** Stick four rubber feet into the recesses in the underside. The base is also flat without them. Feet may help where the work surface vibrates.
2. **Stops.** Put a nyloc nut into the pocket at the top of each of the four posts. Screw in the four M4 x 16 screws from above until each head is 1–2 mm above its post.
3. **Load cell.** Rest the end with the **M5** holes on the step of the base. This is the fixed end. The load arrow on the cell must point **down**. Fasten it from below with two M5 x 12 screws and washers.
4. **Load cell cable.** The wires leave at the fixed end. Looking at that end from outside, they should come out on the **left**, on the side of the HX711 post. If they come out on the right with the arrow pointing down, do not turn the cell over: lead the cable around the fixed end instead. Tie the cable through the floor tunnel and pass it into the strip through the notch beside the post. **It must never run under the moving end of the cell.**

   ![Orientation](images/v0.6H_orientation.png)

5. **Spacer and pan.** Put the spacer (03) on the moving end, then the pan (02). Fasten both with two M4 x 12 screws and washers.
6. **Nano.** Plug in the USB cable first. Put a piece of foam tape on the central pedestal and press the Nano onto it, with the USB socket facing the tab. The pins and wires hang free and touch nothing.
7. **USB cable.** Tie the plug through the tunnel in the tab. Tighten by hand until snug, without pulling the plug down.
8. **Cable and HX711.** Wind the spare HX711–Nano cable around the post from the bottom up, then give the load cell cable one turn above it. Fix the HX711 to the top of the post with foam tape. Nothing goes above the boards.

   ![Sections through the strip](images/v0.6H_sections.png)

9. **Set the stops.** Raise each stop screw through its hole in the pan until the reading changes, then turn it back ¾ of a turn (about 0.5 mm).
10. **Ring and anchor.** Push the ring pins into the two holes in the pan. Fix the table anchor (06) to the bench, **not to the pan**. Tie the tubing to it loosely and leave a slack loop up to the bottle cap.

## v0.5.1

Steps 2, 3, 5, 9 and 10 are the same. The differences:

- **Feet:** four equal feet, at least 3 mm high, one near each corner of the underside. They are needed here because the cable ties pass under the base.
- **Load cell cable:** tie it to the base through the two slots in the floor.
- **Electronics:** fix the Nano and the HX711 to the bench, or to a small tray beside the base, with foam tape or Dual Lock. Do not let a board or cable hang or pull on the base.
- **Ring:** `05_guide_100ml` or `04_guide_250ml`. If the bottle rattles, use a ring from v0.6H. The pins are the same.

## Final check

- Press lightly on each corner of the pan. The reading rises, the pan meets a stop, and the reading returns when you let go.
- No cable or tube touches the pan, and nothing passes under the moving end of the cell.
- The bottle goes in and out of the ring freely.
- There is a visible gap between the pan and any wall or clip around it.
- The base does not rock.
- Calibrate with a reference mass before use.

**Cleaning:** wipe with 70% ethanol. Do not spray the electronics.
