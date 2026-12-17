# Sensors: what `{sensors}` does, for a new chart

`{sensors}` (`hardware/sensors.py`, read in `loop.py`) turns raw readings into the values the machines use. None of it
is drawn yet, so all of it goes on one new chart, `flowcharts/sensors.png`. Assign Kick is already on the Mode sheet.

## The chart

```
{sensors}

INPUTS:
HV ADC, battery ADC, 5 V ADC, shell ADC	- raw readings (from {hardware})
DONE pin, beam pin						- pin levels (from {hardware})
charge_on								- 1 = CHARGE is high; the DONE latch reset (from {power-stage})
charger_disabled						- the LED shows the fault code instead of the beam (from [charge-sm])

OUTPUTS:
HV									- bank volts (to [mode-sm], [charge-sm], [Supervisor] STATUS, {power-stage} EV_FAULT b)
time_since_HV							- ms since the last HV reading; the watchdog is fed only while <= 50 ms (to the watchdog)
done									- DONE pin level, read when each machine runs (to [mode-sm], [charge-sm])
done_latched							- 1 = DONE rose since CHARGE last went high (to [charge-sm])
battery_ok								- (to [Supervisor], [charge-sm])
shell_reading, shell_avg					- on / off / disconnected / not read yet, and its mV (to [Supervisor] INPUTS: shell_fault,
									  EV_SHELL_READING a and b, EV_SHELL_FAILURE a and b)
beam_on								- (to [mode-sm] Assign Kick, [Supervisor] STATUS)
LED									- CAN LED shows the beam (to {hardware})
battery_V, V5, flips						- USB telemetry only

Start values: done_latched = 0, first_reading = 1, shell_reading = not read yet, last_not_zero_time = boot,
battery_ok = 0, disagree = 0.


HV Reading (every pass, first in the loop)

  Start
    |
    v
  HV_raw = average of 4 HV ADC readings
    |
    v
  HV = HV_raw × 3.3 / 65535 × HV_DIVIDER × HV_GAIN_TRIM + HV_OFFSET_TRIM_V
    |
    v
  (HV_read_time = now)
    |
    v
  End


DONE Latch (interrupt: DONE pin rising edge)

  Start
    |
    v
  (done_latched = 1)
    |
    v
  End


DONE Latch Reset (every pass, before [charge-sm])

  Start
    |
    v
  <!charge_on?> --True--> (done_latched = 0) --+
    | False                                    |
    +<-----------------------------------------+
    v
  End


Shell Reading (every 10 ms)

  Start
    |
    v
  shell_V = shell ADC × 3.3 / 65535
    |
    v
  <!first_reading && shell_V crossed 1.2 V since last_shell_V?> --True--> (flips += 1) --+
    | False                                                                              |
    +<-----------------------------------------------------------------------------------+
    v
  (last_shell_V = shell_V)
    |
    v
  <first_reading?> --True--> (shell_avg = shell_V, first_reading = 0) --+
    | False                                                             |
    v                                                                   |
  (shell_avg += (shell_V - shell_avg) × 10 / 500)                       |
    |                                                                   |
    +<------------------------------------------------------------------+
    |
    v
  <shell_avg >= 0.3 V?> --True--> (last_not_zero_time = now) --+
    | False                                                    |
    +<---------------------------------------------------------+
    |
    v
  <shell_avg > 2.5 V?> --True--> (shell_reading = disconnected) ------+
    | False                                                           |
    v                                                                 |
  <shell_avg > 1.2 V?> --True--> (shell_reading = off) ---------------+
    | False                                                           |
    v                                                                 |
  <now - last_not_zero_time >= 3 s?> --True--> (shell_reading = on) --+
    | False                                                           |
    +<----------------------------------------------------------------+
    v
  End   (False: keeps its last reading)


Battery Reading (every 500 ms)

  Start
    |
    v
  battery_V = battery ADC × 3.3 / 65535 × BATT_DIVIDER × BATT_GAIN_TRIM
    |
    v
  (V5 = 5 V ADC × 3.3 / 65535 × V5_DIVIDER)
    |
    v
  <battery_ok?> --True--> (min_V = 14.0 V) --+
    | False                                  |
    v                                        |
  (min_V = 14.4 V)                           |
    |                                        |
    +<---------------------------------------+
    v
  in_window = min_V < battery_V <= 17.0 V
    |
    v
  <in_window != battery_ok?> --True--> (disagree += 1) --+
    | False                                              |
    v                                                    |
  (disagree = 0)                                         |
    |                                                    |
    +<---------------------------------------------------+
    |
    v
  <disagree >= 3?> --True--> (battery_ok = in_window, disagree = 0) --+
    | False                                                           |
    +<----------------------------------------------------------------+
    v
  End


Beam (interrupt: beam pin either edge, and once a pass)

  Start
    |
    v
  beam_on = beam pin == 0
    |
    v
  <!charger_disabled?> --True--> (LED = beam_on) --+
    | False                                        |
    +<---------------------------------------------+
    v
  Assign Kick [mode-sm]
    |
    v
  End
```

* The DONE interrupt is needed: on a nearly full bank DONE can pulse for less than one loop pass.
* 50 ms is `HV_STALE_MS`; the watchdog is `WATCHDOG_MS` (1 s), started 3 s after boot (`WATCHDOG_START_DELAY_MS`).
  A loop that stops reading HV stops feeding it.
* The shell starts "not read yet", so with the monitor on `ready` can't be 1 for the first 3 s.
* GPIO 9 (SHELL_OFF) is set as an input with no pull; its pull-down would drag the reed voltage on the same net.
* The heartbeat, `shell_fault` and the shell and heartbeat events are the supervisor's, on its Heartbeat and Shell
  chart (`flowcharts/supervisor.png`); what still changes there is in `docs/plans/SUPERVISOR-PLAN.md` (S1, S2).
  `{sensors}` only gives `shell_reading` and `shell_avg`, and never decides a fault.
