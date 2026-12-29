# Hardware: gravimetric scale for a media bottle

A small load cell platform that sits under a media bottle and weighs it continuously, so you can see how much medium the pump really delivered.

![v0.6H assembled](images/v0.6H_assembled.png)

## Status: read this first

| Version | What it is | Status |
|---|---|---|
| **v0.6H** | Current design. The electronics sit on the base, in a low strip beside the pan. | **Untested.** Checked in CAD only. It has not been assembled, loaded or measured yet. |
| **v0.5.1** | Fallback. The electronics sit on the bench beside the base. | One unit of v0.5 was built and used under a real media bottle. v0.5.1 is the same design with one change: the four stop-access holes in the pan are 5 mm instead of 4 mm. The changed pan has not been tested. This version has no place for the electronics. |

If you want the design that is closest to what has been used, build v0.5.1. If you build v0.6H, print the test coupon first (see [PRINTING.md](PRINTING.md)) and expect to adjust something.

The printed parts are not sterile and must not be autoclaved. Nothing here is rated for overload.

## What is in this folder

| Path | Contents |
|---|---|
| [BOM.md](BOM.md) | Parts to print and to buy |
| [PRINTING.md](PRINTING.md) | Material, infill, supports, orientation, control dimensions |
| [WIRING.md](WIRING.md) | Wiring diagram and pin table |
| [ASSEMBLY.md](ASSEMBLY.md) | Assembly steps for both versions |
| `v0.6H/stl/` | Print-ready STL files, already in print orientation |
| `v0.6H/step/` | STEP files for the base, the test coupon and the bottle rings |
| `v0.5.1/stl/` | Print-ready STL files |
| `reference/` | Simplified STEP model of the load cell (outer shape and holes only), for checking fit |
| `images/` | Renders and the wiring diagram |
| `SHA256SUMS.txt` | Checksums of every file |

**Which parts have a STEP file.** The base, coupon and rings of v0.6H do. The weigh pan (02), spacer (03) and table anchor (06) are shared with v0.5.1 and exist only as STL, because no editable CAD was kept for that version.

## Main dimensions

| | v0.6H | v0.5.1 |
|---|---|---|
| Base footprint | 120 x 115 mm | 88 x 84 mm, plus space on the bench for the electronics |
| Height of the surface the bottle stands on (without feet) | 36.7 mm | 36.7 mm |
| Weigh pan | 86 x 84 mm | 86 x 84 mm |
| Bottles | 100 ml or 250 ml lab bottle (nominal diameter 56 or 70 mm) | same |

**Load limit:** keep the total on the 1 kg cell at or below about 500 g, including the pan, ring, bottle, medium and cap. Taring the reading does not reduce the load on the cell.

## Credit and license

Mechanical design: Milo Lab / G.I. Goldberg.

Licensed under the [MIT license](../LICENSE) of this repository (applies to all files, including hardware).
