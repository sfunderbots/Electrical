# Base board v1.3, JLCPCB order

Upload these three files:

1. `BasePlateV1.3-gerbers.zip`
2. `BasePlateV1.3-bom.csv`
3. `BasePlateV1.3-positions.csv`

## Do this before ordering

- [ ] Measure the plunger on the real robot. Pull it fully back and measure from the center of the rear pair of solenoid screws to the back end of the plunger. The CAD says about 50 mm. 47 to 53 mm is fine; outside that, move sensor U3 first.
- [ ] Have someone who knows power electronics review the schematic and board, including the surge clamp D9 and the battery monitor U4 added on 2026-12-29.
- [ ] Check that JLCPCB has C151256 (D9) and C181255 (U4) in stock. LCSC had about 3,000 and 2,400 on 2026-12-26. If D9 is out, C49301917 is the same type from another maker.

## Board options to change from the defaults

| Option | Pick |
|---|---|
| Layers | 4 |
| Thickness | 1.6 mm |
| Outer copper | 2 oz |
| Inner copper | 1 oz (the default is 0.5 oz) |
| Surface finish | ENIG (flatter pads for the motion sensor) |

## Assembly options

| Option | Pick |
|---|---|
| Type | Standard (the motion sensor is not offered on Economic) |
| Sides | Both |
| Edge rails | Added by JLCPCB, on the two long sides |

Remark to paste in:

> The switch SW1 lever overhangs the rear board edge. Please keep edge rails on the long sides only.
> For J9 and J15, please follow the housing outline printed on the board, not the pin 1 mark.

## Check in the parts preview before paying

- XT30 plugs J10 to J14 and J16: the chamfered end is at the "-" mark.
- J9 and J15: the housing fills the white outline.
- SW1: the lever points off the rear edge.
- H1, H2, H5 to H8, U1, C2, C3, C4 and R22 are on the bottom.
- D9 (surge clamp, left of the power switch): the stripe is at the end nearest Q2, toward the middle of the board.
- U4 (battery monitor): the pin 1 dot is at the upper left, by the small triangle printed on the board.
- J17 and J18 (A-, A+, B+, B-) stay empty. The battery wires are soldered there by hand.

If you regenerate the files with the KiCad JLC plugin, its rotations will differ from the ones here.
