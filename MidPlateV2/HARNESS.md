# Wiring between base board v1.3 and midplate v2

These two boards are a pair. Base board v1.3 does not fit the older `MidPlate/`, because CAN, 5 V, I2C and the ball sensor now share one 10-pin plug. Pin numbers below are read from both schematics (2026-12-30).

## 10-pin cable: base J20 to midplate J2

JST GH, 1.25 mm, 10 pins, 150 mm. The midplate assumes a cable that joins pin 1 to pin 10.

| Base J20 | Signal | Midplate J2 |
|---|---|---|
| 1 | GND | 10 |
| 2 | 5 V | 9 |
| 3 | I2C SDA | 8 |
| 4 | Plunger (HIGH = back) | 7 |
| 5 | CAN high | 6 |
| 6 | CAN low | 5 |
| 7 | Ball beam (LOW = blocked) | 4 |
| 8 | I2C SCL | 3 |
| 9 | 5 V | 2 |
| 10 | GND | 1 |

**Check the real cable with a multimeter before ordering the midplate.** If it joins pin 1 to pin 1, swap midplate J2 pins 3 to 8. Power and ground are the same either way round.

## Battery power: base J16 to midplate J1

XT30, plugs together directly. Pin 1 is minus, pin 2 is plus, on both.

## Other plugs

| Plug | Goes to | Pins |
|---|---|---|
| Base J4 to J8 | Four wheels and the roller, CAN | 1 GND, 2 CAN high, 3 CAN low, 4 GND |
| Base J10 to J14 | Four wheels and the roller, power (XT30) | marked + and - |
| Base J15 | Ball sensor, receiver | 1 GND, 2 signal, 3 5 V |
| Base J9 | Ball sensor, emitter | 1 GND, 2 5 V |
| Midplate J3 | Faceplate | 1 5 V, 2 GND, 3 CAN low, 4 CAN high |
| Midplate J4 | Kicker coil (high voltage) | 1 switch side, 2 plus side |
| Midplate J5 | STEMMA QT | 1 GND, 2 not connected, 3 SDA, 4 SCL |
| Midplate J6 | Plunger signal to a power board input | 1 GND, 2 signal |
