# Base board v1.3, JLCPCB order

Upload these three files:

1. `BasePlateV1.3-gerbers.zip`
2. `BasePlateV1.3-bom.csv`
3. `BasePlateV1.3-positions.csv`

## Do this before ordering

- [ ] Measure the plunger on the real robot. Pull it fully back and measure from the center of the rear pair of solenoid screws to the back end of the plunger. The CAD says about 50 mm. 47 to 53 mm is fine; outside that, move sensor U3 first.
- [ ] Have someone who knows power electronics review the schematic and board, including the surge clamp D9 and battery monitor U4 added on 2026-12-29, and the current shunt R24, sense fuses F2 to F4 and pull-up R23 added on 2026-12-30.
- [ ] Check that JLCPCB has C151256 (D9), C181255 (U4), C151137 (F2, F3, F4) and C500734 (R24, the 1 milliohm shunt) in stock. LCSC had about 3,000 of D9 and 2,400 of U4 on 2026-12-26; the other two were not confirmed. A different shunt must be 1 milliohm, 2512 size, and its data sheet must accept pads of 4.0 x 2.35 mm with a 2.55 mm gap. If D9 is out, C49301917 is the same type from another maker.

## Board options to change from the defaults

| Option | Pick |
|---|---|
| Layers | 4 |
| Thickness | 1.6 mm |
| Outer copper | 2 oz (JLCPCB asks for at least 0.2 mm gaps and tracks; the board meets that since 2026-12-30) |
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
- H1, H2, H5 to H8, U1, C2, C3, C4, F3, R22 and R23 are on the bottom.
- D9 (surge clamp, left of the power switch): the stripe is at the end nearest Q2, toward the middle of the board.
- U4 (battery monitor, below the rear cable plug J20): the pin 1 dot is at the upper right, by the small triangle printed on the board.
- R24 (current shunt, the large resistor below fuse F1): fits either way round.
- Nothing sits on the top side between the four solenoid screws or anywhere else under the solenoid.
- J17 and J18 (A-, A+, B+, B-) stay empty. The battery wires are soldered there by hand.

If you regenerate the files with the KiCad JLC plugin, its rotations will differ from the ones here.

## Test the first board before using it on a robot

- [ ] **Ball sensor unplugged.** Kicker discharged. Unplug the receiver (J15) and measure J20 pin 7 to GND: about 2.9 V, never near 0 V. The BEAM light stays on. LOW means "ball", so a loose plug is meant to read as "no ball".
- [ ] **Ball sensor plugged in.** Pin 7 goes near 0 V when the beam is blocked and about 3 V when it is clear.
- [ ] **Ball emitter unplugged (J9).** This still reads as "ball". Firmware has to catch it.
- [ ] **Battery current.** Compare U4 with a clamp meter or a bench supply at 0, 2 and 10 A. Expect 1 mV per amp across R24. Zero it at no load.
- [ ] **Surge check.** Oscilloscope on VCC (J16), single-shot trigger at 19 V. Start with a pack that is not full and wheels off the ground, then on the ground: fastest speed to hard stop, all four wheels and the roller together. Then plug in and switch on 10 times. Pass is a peak under 20 V. Repeat with a full pack. If it goes over 20 V, lower the braking current in the motor controllers.

What the surge check protects:

| Part on VCC | Limit |
|---|---|
| Kicker charger LT3750 (power board) | 24 V |
| 25 V capacitors on the midplate and power board | 25 V |
| Battery monitor U4 | 26 V |
| Power transistors Q1, Q2 and the motor transistors | 30 V |

D9 starts to conduct at about 20 V and can reach 29 V in a very large surge. So it is meant to catch short spikes, but it cannot promise to hold VCC under the first three limits, and it cannot absorb a full robot stop. With the switch on, that energy goes into the battery.
