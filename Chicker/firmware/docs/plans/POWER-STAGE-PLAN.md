# Power stage: Safety driver for CHARGE, ~DISCHARGE, KICK, and CHIP pins (chip is unused but included for future-proofing)

The pins are `CHARGE_PIN` (5), `NOT_DISCHARGE_PIN` (8), `KICK_PIN` (3) and `CHIP_PIN` (2). KICK carries both the
kicks and the damp PWM. CHIP is built the same way as KICK, though nothing asks for a chip yet: the power stage
holds its own `chipper_action = none` (hardcoded inside it for now, as no machine chips), runs it through the same
checks as `kicker_action`, and a `{chipper-driver}` (a second copy of the kicker driver, on CHIP) fires it through
the PIO. A chip action added later only has to feed `chipper_action` in from a machine in place of the hardcoded
none; the safety is already there. In this plan, CHARGE, ~DISCHARGE, KICK and CHIP always mean the pins.

Status 2026-12-16: **drawn (`flowcharts/power-stage.png`) and built**, in the Python (`power_stage.py`,
`kicker.py`, `board.py`, `loop.py`, `main.py`) and the C port (`power_stage.{h,c}`, `hal.h`,
`tests/test_power_stage.c`). Not yet imported on the board: the kicker's hard edge interrupt and the chipper's PIO
(state machine 1) are only proven there. Henry draws the chart; the code follows the chart. **Once drawn, the chart is the source; where this plan and the chart differ, the
chart is right.**

## Why

Charging and kicking both drive the same capacitor bank: KICK just discharges it through the coil instead of the
discharge resistors. Today `power_stage.py` guards CHARGE / ~DISCHARGE and `kicker.py` fires with no idea whether CHARGE is
high, so "never charge while kicking" rests on the mode machine's Charge Hold states alone. CHIP discharges the same
bank, so the same rule covers it. One driver that owns all
four pins checks it in one place.

## What goes where

| Part | Owns |
|---|---|
| `{power-stage}` (`power_stage.py`) | every safety rule for CHARGE, ~DISCHARGE, KICK and CHIP; the only code that writes CHARGE / ~DISCHARGE or asks `{kicker-driver}` / `{chipper-driver}` for a pulse. Flowchart 0 is `crash_check()`, Flowchart 1 is `run_action()` (run once for each driver), Flowchart 2 is `apply()`. A fault forces all four outputs safe at once, and the power stage crashes the firmware itself one pass later, after step 7 has sent the event |
| `{kicker-driver}` (`kicker.py`, `board.kicker`) | the PIO on KICK only: pulses, PWM segments, the boot self-test, last pulse time, the `pulse_rise_seen` / `pulse_fall_seen` latches, and the lockout after `shutdown()` |
| `{chipper-driver}` (`kicker.py`, `board.chipper`) | the same `Kicker` class on CHIP, PIO0 state machine 1 (`CHIP_PIO_SM = 1`): same program, its own self-test. Nothing asks it for a pulse yet |
| `loop.py` | only the order things run in: step 5 runs the power stage's crash check, then hands `kicker_action` to the power stage (which then runs its own hardcoded `chipper_action`), step 6 hands the charge requests to `power.apply()`, step 7 sends the power stage's event with the machines' events. Reads stay direct to `{kicker-driver}`: `time_since_last_pulse` (for the mode machine) and `pwm_running` (for the garbage-collection check), and so does `service()` |
| `main.py` | the safety net for every crash: pins safe, then one best-effort `EV_FAULT (F_CRASH)` for any exception that is not already reported, then it stays crashed until a power cycle: feeds the watchdog so the RP2040 never restarts, and blinks the fault code on `CAN_LED_PIN` (both skipped on Ctrl-C) |
| the Pi (not this firmware) | flags "chicker offline" after 250 ms with no STATUS (5 missed frames): the one sign that works even when CAN Send can't |

On the Mode sheet, "OUTPUTS to kicker-driver: kicker_action" becomes "OUTPUTS to {power-stage}: kicker_action".
No machine gets a `chipper_action`: it is hardcoded inside the power stage until a machine has a chip to ask for.

## Faults and waits

The power stage says "no" in two different ways, drawn differently on the chart:

| Kind | Meaning | On the chart |
|---|---|---|
| **Fault** | something that should never happen: a machine asked for something unsafe (a firmware bug), or the hardware did not do what it was told | `event = EV_FAULT (code)`, `(crash_pending = 1)` → force safe → End; the firmware crashes next pass |
| **Wait** | the request is fine, just not yet; it goes through on a later pass with nobody doing anything | diamond False → straight to the next check, the pin stays as it is this pass |

| Request or check | Stopped when | Kind |
|---|---|---|
| fire / start PWM, on either action | CHARGE is high | fault, `F_FIRE_WHILE_CHARGING` (the kick or chip does not happen) |
| CHARGE and discharge in the same pass | always | fault, `F_CHARGE_AND_DISCHARGE` |
| fire / start PWM | no pulse on the pin within 10 ms | fault, `F_NO_PULSE_AFTER_FIRE` |
| stop PWM | a pulse on the pin within 10 ms | fault, `F_PULSE_AFTER_STOP` |
| fire PW / start PWM | 10 ms later: the pin rose but never fell | fault, `F_STUCK_HIGH_AFTER_FIRE` |
| stop PWM | 10 ms later: the pin reads high | fault, `F_STUCK_HIGH_AFTER_STOP` |
| CHARGE / ~DISCHARGE written | read back wrong | fault, `F_CHG_PIN_READBACK` |
| either driver, every pass | its boot self-test failed | fault, `F_DRIVER_SELFTEST` (on the first pass, before CHARGE can go high) |
| either driver, every pass | idle, but its pin reads high | fault, `F_STUCK_HIGH_AT_REST` |
| CHARGE high | 50 ms dead time after the discharge turns off | wait |
| CHARGE high | the kicker or chipper is busy (a pulse still in the PIO, e.g. the ≤5 ms pulse after De-arm Kick releases the charger, or a hold) | wait |
| discharge (~DISCHARGE low) | 50 ms dead time after CHARGE goes low | wait |

Every fault crashes. A bug fault means the machine that runs the kicks or the charger is broken, and carrying on
would trust it for the next request; a pin fault means the hardware is broken or damaged.

No wait lasts forever: a pulse is ≤5 ms, a hold stops by itself after its timeout + 50 ms, and the dead time is
fixed. So no wait needs a timeout or a fault.

## The chart

```
{power-stage}
the only code that writes CHARGE and ~DISCHARGE, and asks {kicker-driver} / {chipper-driver} for pulses

INPUTS
  kicker_action              none / fire PW / start PWM / renew PWM / set duty / stop PWM (from [Mode])
  chipper_action             none (hardcoded for now, input for future-proofing)
  charge_req, discharge_req  (from [Charge])
  kicker_idle                !pwm_running (the driver's hold flag) && PIO idle, nothing queued (from {kicker-driver})
  chipper_idle               the same, for CHIP (from {chipper-driver})
  pulse_rise_seen            1 = pin went high since the driver's last fire / stop (from {driver})
  pulse_fall_seen            1 = pin went low since the driver's last fire / stop (from {driver})
  pin_high                   1 = pin reads high now (from {driver})
  kicker_selftest_ok         1 = the driver's boot self-test passed; set once at boot (from {kicker-driver})
  chipper_selftest_ok        the same, for CHIP (from {chipper-driver})

OUTPUTS
  CHARGE, ~DISCHARGE pins    (to {hardware})
  pulse / PWM requests       kicker_action's to {kicker-driver}, chipper_action's to {chipper-driver}
  shutdown                   force safe only: PIO stopped, KICK / CHIP = 0 as plain GPIO, driver locked out
                             (to {kicker-driver}, {chipper-driver})
  time_since_last_chg        ms since CHARGE last went high (to [Charge])
  charge_on                  STATUS flags (to [Supervisor]), and the DONE latch reset (to {sensors})
  dischg_on                  STATUS flags (to [Supervisor])
  event                      none / EV_FAULT, for CAN Send (to [Supervisor]); at most one a pass, because the
                             first fault stops the pass

VARIABLES
  (chg_last_off), (dischg_last_off), (chg_last_on), (crash_pending)
  per driver: (pulse_pending), (fire_time), (stop_pending), (stop_time)

CONDITIONS (the long safety checks, named so their diamonds stay short; each is an AND of its terms.
            The request itself is never in here: the diamond checks it next to the name)
    dischg_allowed   = !dischg_on AND !charge_on
                       AND time since chg_last_off > 50 ms
    chg_allowed      = !charge_on AND !dischg_on
                       AND time since dischg_last_off > 50 ms
                       AND kicker_idle AND chipper_idle

FORCE SAFE (one box per chart; every crash_pending path runs through it, then End. The same four outputs on both
            charts, the chart's own cause first: Action shuts the drivers down first, Pins drops CHARGE first)
    Action:  {kicker-driver} = shutdown, {chipper-driver} = shutdown   (PIO stopped, KICK / CHIP = 0 as plain
                                                                       GPIO, driver locked out)
             CHARGE = 0, ~DISCHARGE = 0                                (discharge on)
    Pins:    CHARGE = 0, ~DISCHARGE = 0                                (discharge on)
             {kicker-driver} = shutdown, {chipper-driver} = shutdown

KEY:  <...?> diamond    (x) variable    {x} driver    [x] machine    --+ / |<--+  a branch rejoining the main line
      force safe = the FORCE SAFE box above


FLOWCHART 0: CRASH CHECK
every pass, before Kick/Chip Action (Flowchart 1)

  Start
    |
    v
  <crash_pending?>
    |  True  --> Crash: raise PowerStageError
    |            (last pass sent the event; main.py: all pins safe again, blinks the code until a power cycle)
    |  False
    v
  End


FLOWCHART 1: ACTION
every pass, after [Mode] and the Crash Check (Flowchart 0)
runs twice: kicker_action with {kicker-driver}, then chipper_action with {chipper-driver}

  Start
    |
    v
  <crash_pending?>
    |  True  --> force safe --> End          (a fault already happened this pass: touch nothing else)
    |  False
    v
  <driver_selftest_ok?>                    (kicker_selftest_ok or chipper_selftest_ok, for this run's driver)
    |  False --> event = EV_FAULT (F_DRIVER_SELFTEST)
    |            (crash_pending = 1) --> force safe --> End
    |  True
    v
  <pulse_pending && time since fire_time > 10 ms?>
    |  True  --> (pulse_pending = 0)
    |            <pulse_rise_seen?>
    |              False --> event = EV_FAULT (F_NO_PULSE_AFTER_FIRE)
    |                        (crash_pending = 1) --> force safe --> End
    |              True  --> <pulse_fall_seen?>
    |                          False --> event = EV_FAULT (F_STUCK_HIGH_AFTER_FIRE)
    |                                    (crash_pending = 1) --> force safe --> End
    |                          True  ----------------------------------+
    |  False                                                           |
    |<-----------------------------------------------------------------+
    v
  <stop_pending && time since stop_time > 10 ms?>
    |  True  --> (stop_pending = 0)
    |            <pulse_rise_seen?>
    |              True  --> event = EV_FAULT (F_PULSE_AFTER_STOP)
    |                        (crash_pending = 1) --> force safe --> End
    |              False --> <pin_high?>
    |                          True  --> event = EV_FAULT (F_STUCK_HIGH_AFTER_STOP)
    |                                    (crash_pending = 1) --> force safe --> End
    |                          False ----------------------------------+
    |  False                                                           |
    |<-----------------------------------------------------------------+
    v
  <driver_idle && pin_high?>               (kicker_idle or chipper_idle, for this run's driver)
    |  True  --> event = EV_FAULT (F_STUCK_HIGH_AT_REST)
    |            (crash_pending = 1) --> force safe --> End
    |  False
    v
  <action?>
    |
    +-- fire PW / start PWM --> <charge_on?>
    |                             True  --> event = EV_FAULT (F_FIRE_WHILE_CHARGING)
    |                                       (crash_pending = 1) --> force safe --> End
    |                             False --> {driver} = action
    |                                       (fire_time = now)
    |                                       (pulse_pending = 1)
    |                                       (stop_pending = 0)      a new fire ends the stop check
    |                                       --> End
    |
    +-- stop PWM -------------> {driver} = action
    |                           (stop_time = now)
    |                           (stop_pending = 1)
    |                           (pulse_pending = 0)                 a stop ends the fire check
    |                           --> End
    |
    +-- else -----------------> {driver} = action --> End
                                (none, renew PWM, set duty: no rule, passed straight on)


FLOWCHART 2: PINS
every pass, after [Charge]

  Start
    |
    v
  <crash_pending?>
    |  True  --> force safe --> End          (a fault already happened this pass: touch nothing else)
    |  False
    v
  <charge_req && discharge_req?>
    |  True  --> event = EV_FAULT (F_CHARGE_AND_DISCHARGE)
    |            (crash_pending = 1) --> force safe --> End
    |  False
    v
  ---- CHARGE
  <charge_req?>
    |  True  --> <chg_allowed?>
    |              True  --> CHARGE = 1
    |                        (chg_last_on = now)
    |                        charge_on = 1 ------------------------+
    |              False (wait) -----------------------------------+
    |  False --> <charge_on?>                                      |
    |              True  --> CHARGE = 0                            |
    |                        (chg_last_off = now)                  |
    |                        charge_on = 0 ------------------------+
    |              False ------------------------------------------+
    |                                                              |
    |<-------------------------------------------------------------+
    v
  ---- DISCHARGE
  <discharge_req?>
    |  True  --> <dischg_allowed?>
    |              True  --> ~DISCHARGE = 0 (discharge on)
    |                        dischg_on = 1 ------------------------+
    |              False (wait) -----------------------------------+
    |  False --> <dischg_on?>                                      |
    |              True  --> ~DISCHARGE = 1 (discharge off)        |
    |                        (dischg_last_off = now)               |
    |                        dischg_on = 0 ------------------------+
    |              False ------------------------------------------+
    |                                                              |
    |<-------------------------------------------------------------+
    v
  <CHARGE, ~DISCHARGE read back as written?>
    |  No  --> event = EV_FAULT (F_CHG_PIN_READBACK)
    |            (crash_pending = 1) --> force safe --> End
    |  True
    v
  End
```

Notes for drawing it:

* **`kicker_idle` on the CHARGE-high diamond is new.** It is the "never charge while kicking" rule, and a wait.
* **`charge_on?` in Flowchart 1 is the other half.** It never triggers as built: Kick / Damp Charge Hold drop CHARGE
  first. If it does, the mode machine has a bug, and the power stage crashes rather than trust it again.
* **`F_CHARGE_AND_DISCHARGE` goes straight to force safe.** Carrying on would let the CHARGE section put CHARGE high
  while the discharge is asked for. So `charge_req` is used as it comes in; no copy is needed. Today `apply()` drops
  `charge_req` without a word.
* **One section per pin, in any order.** The 50 ms dead times keep the pins apart: the discharge can't come on in
  the pass CHARGE went off, nor CHARGE in the pass the discharge went off. So the CHARGE and DISCHARGE sections don't
  need interleaving.
* **50 ms is `CHG_DISCHARGE_DEADTIME_MS`.** The code uses a strict `>` (ms tick resolution), and reads the clock at
  the moment each pin is written.
* **CHIP is checked before it fires, never read back after.** `chipper_action` goes through the same Flowchart 1 as
  `kicker_action`, so a chip meets `charge_on?` before {chipper-driver} is asked. CHARGE waits for it through
  `chipper_idle`. The event's c says which driver: 0 = KICK, 1 = CHIP.
* **The pin checks are the most the firmware can see.** After a fire it checks the pin really went high and came back low
  (`pulse_rise_seen`, `pulse_fall_seen`, checked 10 ms later); after a stop PWM it checks no pulse came in the next 10 ms. A pin read right
  after the stop would prove little: at a 12 % duty the pin is low most of the time even while the PWM runs. That
  catches an MCU pin burnt out by too much current (it has happened on KICK / CHIP before), a stuck or wrong PIO, or
  the wrong pin. It can't see a dead gate driver, IGBT or coil: only the HV drop in `EV_KICK_FIRED` (b = before,
  c = after) shows those, for the Pi to judge.
* **The driver clears both latches, never the power stage,** because only the driver knows the exact moment of
  the fire or stop. At a fire it clears first, then starts the PIO: the pulse starts microseconds later, and
  clearing after would wipe it (a false `F_NO_PULSE_AFTER_FIRE`). At a stop it clears after the abort: the hold's
  last pulses before the stop must not count (a false `F_PULSE_AFTER_STOP`). The power stage only reads it.
* **A stuck-high pin is the worst case:** the IGBT held on, the bank dumping through the coil, and `kicker_idle`
  (from the driver's flags) could let CHARGE come on. After a fire PW or a start PWM, a pin that rose but never
  fell is stuck (`pulse_fall_seen` = 0): the longest kick is 5 ms, and `DAMP_DUTY_MAX` is 95 %, so a hold always
  has falling edges. That catches it during a hold too. After a stop, a stuck-high pin makes no edges at all
  (both latches were cleared after the abort), the same as a healthy stop, so only the level read `pin_high` can
  tell them apart (`abort()` pulls the pin low within one PIO cycle). If the pin is burnt and won't go low, force
  safe draining the bank is the only fix.
* **The at-rest check runs every pass.** Whenever the driver says nothing is running (`driver_idle`), its pin must
  read low. That catches a pin that breaks later (burnt by a kick), and a hold that ends on its own timeout with no
  stop PWM, which no stop check covers. It doesn't replace the fire and stop checks: those catch the PIO itself
  misbehaving while it runs, which an idle check can't see.
* **The self-test is the driver's report, the power stage's decision.** At boot each driver reads back its PIO
  setup (side-set mandatory, one pin, that pin is KICK / CHIP), checks its FIFO is empty and its pin reads low, and
  sets `selftest_ok`. Nothing fires. A failed driver refuses pulses but still counts as idle, so without this
  check `chg_allowed` would let CHARGE go high with KICK possibly stuck high. `<driver_selftest_ok?>` runs every
  pass but can only fail on the first: event and force safe on pass 1, the crash on pass 2, CHARGE never high.
* **`pin_high` comes through the driver,** not a `Pin` of the power stage's own: the PIO owns KICK / CHIP, and a
  second `Pin(KICK_PIN, ...)` with a mode would switch the pin back to plain GPIO and silently stop the kick (the
  way `shutdown()` takes it back on purpose). The read itself is the same few microseconds.
* **Each new action ends the other check.** A fire within 10 ms of a stop would leave `stop_pending` on while the
  new pulses set `pulse_rise_seen`: a false `F_PULSE_AFTER_STOP` (a kick soon after a damp stop). A stop within 10 ms of
  a start PWM clears both latches while `pulse_pending` waits: a false `F_NO_PULSE_AFTER_FIRE` (a damp cut short).
  Both would crash. So the latest action is the one checked. A start PWM stopped before its first pulse (under 1 ms
  at the slowest PWM) goes unchecked; the stop check still runs.
* **The edge interrupt is needed** because a 0.8–5 ms PIO pulse falls between loop passes; reading the pin once a
  pass would miss it. The RP2040 reads a pin's input while the PIO drives it.
* **The interrupt is hard and one-shot.** The damp PWM runs at 30 kHz by default, up to 40 kHz
  (`DAMP_FREQ_MAX`): an interrupt on every edge would be 60,000–80,000 a second, more than MicroPython can take.
  At 30 kHz and 12 % the pin is high for about 4 µs, so with a normal (soft) interrupt the fall could overwrite
  the rise before the handler runs (a false `F_NO_PULSE_AFTER_FIRE`). So one hard interrupt (`hard=True`) on both
  edges sets the latch for the edge it saw and switches itself off once both are set; the driver re-arms it at
  each fire or stop, where it clears the latches. At most two interrupts per fire or stop, however fast the PWM.
* **Every fault crashes.** No pulse after a fire means the pin or the PIO is broken: the kick and the damp can't
  work, and the board may be damaged. Pulses after a stop mean `abort()` didn't stop the PIO, the coil keeps
  draining the bank, and `kicker_idle` (from the driver's own flags) could let CHARGE come on while KICK fires.
  `F_FIRE_WHILE_CHARGING` and `F_CHARGE_AND_DISCHARGE` mean a machine is broken.
* **The first fault stops the pass.** End only ends one run, and Flowchart 1 runs twice before Flowchart 2, so each
  starts with `<crash_pending?>` → force safe → End. Without it, Flowchart 2 could put CHARGE back high after the
  force safe (`charge_req` is still 1). It also means one pass makes at most one event, so one `event` slot is
  enough.
* **Force safe is one box per chart,** fed by every `crash_pending` path, the `<crash_pending?>` True branch
  included: "crash pending" always means all four outputs are off. Running it again is harmless (the pins are
  already low, the drivers already shut down). KICK and CHIP go through the driver's `shutdown()`, not `abort()` and
  not a bare pin write: the PIO drives them, and after `F_PULSE_AFTER_STOP` it has already ignored an abort once.
  `shutdown()` stops the PIO, then takes the pin back as plain GPIO held low (KICK = 0, CHIP = 0 on the chart).
  Each chart turns off its own cause first (the drivers on Action, CHARGE on Pins); CHARGE always drops before
  the discharge comes on, as force safe skips the dead time.
* **The drivers lock out after `shutdown()`.** `loop.py` calls `service()` straight on the driver every pass, not
  through the power stage, and `fire()` / `start_pwm()` only check `self.ok`; today `shutdown()` leaves `ok` and
  `pwm_running` set, and only the pin being plain GPIO stops a pulse, by accident. So `shutdown()` sets
  `locked_out`, and every driver call does nothing after it, whoever calls (the power stage, `loop.py`, the bench
  console). Only a reboot clears it.
* **The event goes out before the crash.** A raise inside the power stage would skip step 7, and the Pi would only
  see the chicker go quiet ("it's just not kicking"). So: pass N, the fault box sets the event and `crash_pending`
  and forces all four outputs safe; the rest of the pass touches nothing; step 7 sends the EV_FAULT frame (and
  `latest_fault` in STATUS byte 3). Pass N+1, Flowchart 0 raises. The outputs are safe from the fault box on, so
  the pass between does no harm. The Supervisor and `loop.py` need nothing new.
* **The readback needs no wait.** CHARGE and ~DISCHARGE are levels written straight to the pin, settled in tens of
  ns; one MicroPython call between the write and the read is microseconds. `value()` reads the pin's real voltage,
  so it catches a pin shorted on the board or taken by another peripheral, and a flag that disagrees with the write.
* **Crash** draws as a red end box (the Terminator shape, like Start / End): the flow never comes back. It lands in
  `main.py`'s `except`, which makes every pin safe again (a backup: force safe already did it).
* **Three ways to know it crashed:** the EV_FAULT says why (if CAN still works), the Pi's STATUS timeout says that
  it did (always), the crash blink shows it at the robot (with the shell off).
* **A crash stays crashed until a power cycle.** Left alone, the watchdog (1 s) would restart the RP2040 and the
  firmware would boot, take the next CHARGE and charge the bank again on hardware that just faulted (a burnt pin,
  CHARGE and ~DISCHARGE both on), crashing again at the next kick. So `main.py` feeds the watchdog itself and never
  returns; the board stays safe and silent until someone has looked at it. STATUS stops for good, so the Pi's
  timeout fires and stays.
* **The blink counts out the fault code:** 1 s dark, then tens as long blinks (1.5 s), units as short ones (0.2 s);
  0.4 s between blinks, 1.5 s between the tens and the units, 4 s dark before it repeats. Every power-stage fault
  (11-19) starts with one long blink; one digit means it isn't the power stage. 6 = 6 short (`F_CRASH`, any other
  exception), 11 = 1 long + 1 short, 16 = 1 long + 6 short. Filming it with a phone makes it easy to count.
* **No EV_KICK_FIRED for a kick that faulted.** The Kick sheet sends `EV_KICK_FIRED` PW/1000 + 25 ms after the fire;
  a fault in the fire pass, or the 10 ms fire check, crashes the firmware before then, so the Pi gets the EV_FAULT
  and never a kick record.

## Fault codes

Every power-stage fault forces all four outputs safe and crashes the firmware one pass later.

Every EV_FAULT, from any source, carries the same fields: **a = fault code, b = HV in dV at the time, c = which
driver or pin** (0 KICK / 1 CHIP; for code 19, 0 CHARGE / 1 ~DISCHARGE / 2 both; 0 when it doesn't apply). The
code alone says what happened, so STATUS byte 3 (or a blink count) needs nothing else; KICK / CHIP stays in c
rather than doubling every pulse code for a chipper that doesn't exist yet.

Renumbered 2026-12-16 so the blink tells the source: one digit is not the power stage (1-4 the charge machine,
5-6 the board), 11-19 are the power stage in its chart's order (Kick/Chip Action top to bottom, then Pins). 7-10
are unused.

| Code | Name | Meaning |
|---|---|---|
| 1 | `F_CHG_UVLO_THERMAL` | Charge Toggle Wait: CHARGE high 50 ms, DONE never latched (LT3750 UVLO / thermal shutdown, or a broken CHARGE / DONE line). Disabled, not a crash (blinks with a lit pause) |
| 2 | `F_CHG_TOO_SLOW` | Charge Started: DONE still high 4500 ms after CHARGE went high. Disabled |
| 3 | `F_CHG_OVERVOLT` (was `F_OVERVOLT`) | HV >= 225 V for 3 readings in a row, any state. Disabled |
| 4 | `F_CHG_NOT_GRANTED` (new) | Charge Toggle Wait: the power stage never let CHARGE go high (`charge_on == 0`) within 1 s; a stuck driver flag. Disabled |
| 5 | `F_CAN_INIT` (was 4, before that 8) | CAN start failed at power-up (Supervisor) |
| 6 | `F_CRASH` (was 5, before that 13) | any other exception reached `main.py` (a bug, a failed import, ...); sent best effort after the pins are safe |
| 11 | `F_DRIVER_SELFTEST` (was `F_KICKER_SELFTEST` = 5, now covers the chipper) | a driver's boot self-test failed. c: driver |
| 12 | `F_NO_PULSE_AFTER_FIRE` | no pulse on KICK / CHIP in the 10 ms after a fire or start PWM: the pin never went high. c: driver |
| 13 | `F_STUCK_HIGH_AFTER_FIRE` | KICK / CHIP rose but never fell in the 10 ms after a fire or start PWM: a burnt pin, or the PIO stuck high. c: driver |
| 14 | `F_PULSE_AFTER_STOP` | a pulse on KICK / CHIP in the 10 ms after a stop PWM: the PWM didn't stop. c: driver |
| 15 | `F_STUCK_HIGH_AFTER_STOP` (was `F_KICKER_READBACK` = 6) | KICK / CHIP reads high 10 ms after a stop PWM. c: driver |
| 16 | `F_STUCK_HIGH_AT_REST` | KICK / CHIP reads high while its driver is idle: a pin that broke later, or a hold that ended on its timeout and left it high. c: driver |
| 17 | `F_FIRE_WHILE_CHARGING` | fire or PWM start asked for while CHARGE was high; not fired. c: driver |
| 18 | `F_CHARGE_AND_DISCHARGE` | the charge machine asked for CHARGE and the discharge in the same pass |
| 19 | `F_CHG_PIN_READBACK` | CHARGE or ~DISCHARGE read back wrong. c: pin |

`F_KICKER_REFUSED` (was 7) is gone: the driver refuses only after a failed boot self-test, which is 11. Until the
power stage is built, today's `loop.py` sends 11 for a refused fire and 15 for a stop that leaves the pin high.

## Code changes, after the chart

Built 2026-12-16 as listed below, with these differences, the chart winning:

* The Crash Check runs first in the pass (the chart: "first check in loop"), before the sensors, not at step 5.
  It also clears the last pass's `event` and takes the HV for b.
* `run_actions(kicker_action)` and `apply(charge_req, discharge_req)` take no `now_ms`: the clock is read where each
  pin is written or each check is timed.
* A bench dry fire hands the power stage `none` in place of the mode machine's action, so its checks still run.
* The bench's slow motion sets `PULSE_CHECK_MS = 600`: its 60 ms kick and 2 Hz PWM would read as stuck high at 10 ms.
* The edge interrupt switches itself off by clearing its enable bits in IO_BANK0 (`machine.mem32`), as a hard
  interrupt may not allocate; the driver sets them again at each fire or stop, after clearing old edges.
* `loop.py`'s watchdog no longer checks `readback_ok`: a readback fault now crashes one pass later instead.

* `power_stage.py`: `crash_check()` (Flowchart 0); `run_action(action, driver)` (Flowchart 1, moved from
  `loop._run_kicker_action`, with the fault codes); `apply()` (Flowchart 2) with the `F_CHARGE_AND_DISCHARGE` check
  and `kicker_idle` on CHARGE high; `_force_safe_all()` (CHARGE low, discharge on, both drivers `shutdown()`); the
  `crash_pending` variable; an `event` output, cleared at the start of each pass; header rule 5 (CHARGE never high
  while the kicker or chipper is busy, no pulse while CHARGE is high, any fault forces all four outputs safe).
  `_verify()` no longer raises: it sets the event (`F_CHG_PIN_READBACK`) and `crash_pending`, then force safe.
* `kicker.py`: `run(action)` picks fire / start / renew / set duty / stop itself (the power stage only hands the
  action on). `ACT_ABORT` is removed: no machine sends it. `abort()` stays: `stop_pwm()` uses it, and so does the
  console's bench "dry abort". One hard interrupt on both edges of its pin sets `pulse_rise_seen` / `pulse_fall_seen` and
  switches itself off once both are set; `fire()` and `start_pwm()` clear both and re-arm it before the PIO starts,
  `stop_pwm()` after `abort()`. `pin_high()` returns
  `self._pin.value()`. `shutdown()` sets
  `locked_out` and clears `pwm_running`; `fire()`, `start_pwm()`, `renew_pwm()`, `set_duty()` and `service()` do
  nothing while `locked_out`. The `Kicker` class already takes the pin and PIO state machine, so the chipper gets it
  too.
* `constants.py`: `PULSE_CHECK_MS = 10` (longer than the longest kick, 5 ms, and one PWM period).
* `board.py`: `self.chipper = Kicker(constants, constants.CHIP_PIN, constants.CHIP_PIO_SM)` in place of the plain
  CHIP GPIO (the `Kicker` holds the pin low until its PIO takes it). `safe_shutdown()` aborts it too, as it does the
  kicker.
* `constants.py`: `CHIP_PIO_SM = 1`.
* `power_stage.py`: `chipper_action` hardcoded to `(ACT_NONE,)` inside it. `loop.py` and the machines are unchanged
  for it.
* `loop.py` boot: the `F_KICKER_SELFTEST` report is removed; the power stage reads `board.kicker.ok` /
  `board.chipper.ok` as `kicker_selftest_ok` / `chipper_selftest_ok`. `F_CAN_INIT` stays with the Supervisor.
* `loop.py`: `_run_kicker_action` removed; step 5 calls `self.power.crash_check()`, then
  `self.power.run_actions(self.mode.kicker_action)`, which runs Flowchart 1 for `kicker_action` with
  `board.kicker`, then for its own `chipper_action` with `board.chipper`; step 7 forwards the power stage's event.
* `main.py` `except`, after the pins are safe: one `EV_FAULT (F_CRASH)` in its own `try` (a dead CAN bus can't stop
  the shutdown), skipped for `PowerStageError` (already sent) and Ctrl-C; then a loop that never returns: it feeds the watchdog
  (`main_loop.wdt`, if it has started) and blinks the fault code on `CAN_LED_PIN` (`PowerStageError`'s code, else 6),
  until a power cycle (Ctrl-C ends it, so Thonny still gets the REPL). The `finally`
  also holds `CHIP_PIN` low, like `KICK_PIN`: once the chipper is on a PIO, only that stops a runaway chip pin.
* `protocol.py`, `protocol.h`: the codes 11 to 19 and `FAULT_NAMES` are in (renumbered 2026-12-16);
  `describe_event()` prints c's driver / pin in words; `loop.py` follows.
* The Pi's chicker driver (not in this repo): "chicker offline" after 250 ms with no STATUS.
* The C port gets the power stage too, written with the Python one from the same chart:
  * `src/hardware/power_stage.{h,c}`: all three flowcharts as plain logic, the same names as the Python.
  * Pins and the kicker / chipper go through a small `src/hardware/hal.h` (write / read a pin, ms clock, the
    driver calls). The PC tests fill it with fakes, the Pico SDK fills it on the board later. So every rule (dead
    times, every fault code, force safe, the crash one pass later, each new action ending the other check, the
    `kicker_idle` / `chipper_idle` waits) is tested on the PC now.
  * `tests/test_power_stage.c`, added to `run_tests.sh`.
  * `protocol.h` gets the new codes (9 to 16) and the 6 rename.
* `CHANGES-v2.md`: the Kicker and Power stage sections.

## Open

* **C20 (replaces C16):** the charge machine takes `time_since_last_chg` from the power stage instead of the pin;
  its own `last_chg_time` and `prev_charge_on` go. Waits for the power stage to be built.
* **Charge Toggle Wait waits for the grant (2026-12-16, drawn and built):** the charge machine takes `charge_on`
  from the power stage (the code's `charge_pin` input renamed). Charge Toggle Wait leaves on
  `time since last chg >= 50 && charge_on == 1`, so a CHARGE the power stage holds back makes it wait instead of a
  false UVLO/thermal fault. `charge_on == 0 && time in state >= 1000ms` goes to Charge not granted fault
  (`F_CHG_NOT_GRANTED` = 4, then Disabled): no power-stage wait reaches this state on the charts, so 1 s means a
  stuck driver flag (`kicker_idle` stuck at 0 with the pin quiet), which no power-stage pin check sees.
  `CHARGE_GRANT_TIMEOUT_MS = 1000`. A request that drops while it waits is not owed: whatever drops it (a hold, a
  stop, no battery) would cut a running cycle short too, and the charge machine asks again from New Charge.
* **C17:** `F_FIRE_WHILE_CHARGING` (now 17), agreed (one code for KICK and CHIP).
* **C18:** `F_CHARGE_AND_DISCHARGE` (now 18), agreed.
* **Pin checks:** `F_NO_PULSE_AFTER_FIRE` (now 12) and `F_PULSE_AFTER_STOP` (now 14), agreed.
* **C47, C48:** the self-test is a power-stage check (`F_DRIVER_SELFTEST`, crashes); the at-rest pin check every
  pass. Agreed.
* **C44, C45, C49:** stuck high split three ways: `F_STUCK_HIGH_AFTER_FIRE` (now 13, `pulse_rise_seen` without
  `pulse_fall_seen`), `F_STUCK_HIGH_AFTER_STOP` (15, `pin_high` after a stop), `F_STUCK_HIGH_AT_REST` (16,
  `pin_high` while idle). EV_FAULT: a = code, b = HV, c = driver / pin. Agreed.
* **Crash path (C28 to C43):** every power-stage fault forces all four outputs safe and crashes one pass later, from
  the power stage itself, after step 7 has sent the event; `F_CHG_PIN_READBACK` (now 19); `F_CRASH` (now 6) and the crash
  blink from `main.py`; the Pi's STATUS timeout; the drivers lock out after `shutdown()`; `main.py`'s `finally`
  holds CHIP low too. Agreed.
* **Stay crashed (2026-12-16):** no restart after a crash; `main.py` feeds the watchdog and blinks the fault code
  (long = tens, short = units) until a power cycle. Agreed. **Built** (2026-12-16): `F_CRASH` (now 6),
  `board.fault_blink_level()`, the `FAULT_BLINK_*` constants, `main.py`'s `_send_crash_event()` / `_stay_crashed()`
  and CHIP low in its `finally`. Charge faults don't crash (Disabled is already one-way and keeps STATUS going), but
  `loop.py` blinks their code the same way with a **lit** pause: lit pause = Disabled, still running; dark = crashed.
  Every round starts with 1 s dark, so a lit pause can't swallow the first blink. Every crash blinks 6 for now; once
  `PowerStageError` exists, it blinks the error's own
  code and skips the F_CRASH event (already sent).
* **Fault codes renumbered (2026-12-16):** one digit = not the power stage (1-4 charge, with `F_OVERVOLT`
  renamed `F_CHG_OVERVOLT` and `F_CHG_NOT_GRANTED` = 4; 5 `F_CAN_INIT`, 6 `F_CRASH`), 11-19 = the power stage in
  chart order, 7-10 unused; the long blink is 1.5 s (2 s felt too long on the board). Agreed and built.
* **`dischg_on`** replaces `discharging` (the chart's name). Built.
* **Stop PWM every pass (found while building, 2026-12-16):** Not Ready, Idle Mode and Charge Mode output
  `stop PWM` every pass, so on the chart each pass restarts the 10 ms stop check and it never completes in those
  states. A stop that failed there (the PIO still pulsing) is caught only indirectly: the driver isn't idle, so
  CHARGE waits and the charge machine's `F_CHG_NOT_GRANTED` fires after 1 s (in Idle the bank dumps anyway).
  Fix on the chart: the stop branch only restarts the check when a hold was running, or the Mode sheet states
  output `stop PWM` for one pass only. Waits for Henry.
