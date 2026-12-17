# Power stage: Safety driver for CHARGE, ~DISCHARGE, KICK, and CHIP pins (chip is unused but included for future-proofing)

Built 2026-12-16 from `flowcharts/power-stage.png`, in the Python (`power_stage.py`) and the C port
(`power_stage.{h,c}`). **The chart is the source.** This plan only holds what is not built yet.

## Vulnerabilities

Checked against `flowcharts/power-stage.png` (18:32, 2026-12-16): the chart has everything below.

**V1. The driver marked its own pin checks, through a hard interrupt.** Fixed with the RP2040's edge latches and
no interrupt: the GPIO block sets a rise and a fall bit for each pin on every edge (IO_BANK0 `INTR`), whether or
not the interrupt is on, and they stay set until reset. The power stage reads them each pass and resets them
itself: before the driver on fire / start PWM, after the abort on the first stop. **All on the PNG.**

Code, after the PNG:

* `power_stage.py`: reads the two `INTR` bits per pin (`machine.mem32`) and resets them (write 1); its own
  `Pin(KICK_OUTPUT_PIN)` / `Pin(CHIP_PIN)`, no mode, for `pin_high`.
* `kicker.py`: loses the latches, `_setup_edge_interrupt`, `_edge_handler`, `arm_edge_check`, `pin_high`, the
  enable registers and the edge-mask clear in `shutdown()`. `fire()` / `start_pwm()` no longer clear anything.
* C: `hal_driver_pin_high`, `hal_pulse_rise_seen`, `hal_pulse_fall_seen`, `hal_driver_arm_edge_check` move from
  the driver group in `hal.h` to a KICK / CHIP pins group (`hal_pin_high`, `hal_pin_rise_seen`,
  `hal_pin_fall_seen`, `hal_pin_edges_clear`); the test fakes follow.
* Board: one dry fire with the `INTR` bits read before and after proves the latches.

**Accepted, no change:**

* The self-test is the driver's own report, but it reads the PIO's registers and the pin, once at boot.
* `loop.py` calls `service()` straight on the driver: it only tops up a hold the power stage already let start, and
  does nothing after `shutdown()`.
* No stuck-high check during a hold: a pin breaking mid-PWM has never been seen, and it is still caught when the
  hold ends (≤ 5 s), by the stop check or the at-rest check, before Pins can turn CHARGE on.
* The "Not Proven" inputs (the driver's word). What each can cause if the driver gets it wrong:

  | Input | Wrongly 1 | Wrongly 0 |
  |---|---|---|
  | `kicker_idle` / `chipper_idle` | CHARGE may go high while the driver is busy (below) | CHARGE waits, the charge machine faults `F_CHG_NOT_GRANTED` after 1 s: safe |
  | `kicker_selftest_ok` / `chipper_selftest_ok` | a broken PIO is trusted: the first fire faults `F_NO_PULSE_AFTER_FIRE`, a pin stuck high at rest faults `F_STUCK_HIGH_AT_REST` (both measured): safe | crash at boot: safe |

  The one gap: during a single kick (≤ 5 ms) only the driver's `idle()` says busy. A bug there, plus the charge
  machine asking for CHARGE in those 5 ms despite the Kick Charge Hold, lets CHARGE go high during the kick. Two
  failures at once, never seen: no `!pulse_pending` guard in `chg_allowed`.
