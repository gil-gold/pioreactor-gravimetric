# Hardware: gravimetric scale for a media bottle

A small load cell platform that sits under a media bottle and weighs it continuously, so you can see how much medium the pump really delivered.

![v0.5.1 assembled](images/v0.5.1_assembled.png)

## Status

One unit of v0.5 was built and has weighed a real media bottle in a running experiment. The files here are **v0.5.1**: the same design with one change, the four stop-access holes in the pan are 5 mm instead of 4 mm. The changed pan itself has not been tested.

The electronics sit on the bench beside the base. A base with a place for the electronics is in development.

The printed parts are not sterile and must not be autoclaved. Nothing here is rated for overload.

## What is in this folder

| Path | Contents |
|---|---|
| [BOM.md](BOM.md) | Parts to print and to buy |
| [PRINTING.md](PRINTING.md) | Material, infill, supports, orientation, control dimensions |
| [WIRING.md](WIRING.md) | Wiring diagram and pin table |
| [ASSEMBLY.md](ASSEMBLY.md) | Assembly steps |
| `v0.5.1/stl/` | Print-ready STL files, already in print orientation |
| `reference/` | Simplified STEP model of the load cell (outer shape and holes only), for checking fit |
| `images/` | Renders and the wiring diagram |
| `SHA256SUMS.txt` | Checksums of every file |

The printed parts exist only as STL, because no editable CAD was kept for this version.

## Main dimensions

| | |
|---|---|
| Base footprint | 88 x 84 mm, plus space on the bench for the electronics |
| Height of the surface the bottle stands on (without feet) | 36.7 mm |
| Weigh pan | 86 x 84 mm |
| Bottles | 100 ml or 250 ml lab bottle (nominal diameter 56 or 70 mm) |

**Load limit:** keep the total on the 1 kg cell at or below about 500 g, including the pan, ring, bottle, medium and cap. Taring the reading does not reduce the load on the cell.

## Credit and license

Mechanical design: Milo Lab / G.I. Goldberg.

Licensed under the [MIT license](../LICENSE) of this repository (applies to all files, including hardware).
