# Sensors: what `{sensors}` does, and what gets a chart

`{sensors}` (`hardware/sensors.py`, run first in `loop.py`) turns raw readings into the values the machines use.
Every part is small: a threshold with a debounce, or a latch. None of them can turn a pin on.

| Output | From | Rule | Goes to | Written down in |
|---|---|---|---|---|
| `battery_ok` | battery ADC | 1 after 3 readings in a row in 14.4–17.0 V; 0 after 3 readings ≤ 14.0 V or > 17.0 V | [Supervisor] Ready line | `CHANGES-v2.md`, Supervisor |
| `heartbeat_ok` | any recognised CAN frame | 1 while the last one is < 5 s old | Ready line, STATUS | `CHANGES-v2.md`, Supervisor |
| `shell_fault` | reed ADC, every 10 ms | 500 ms running average: > 2.5 V disconnected, 1.2–2.5 V off, < 0.3 V for 3 s on, in between keeps its last answer; `shell_fault` = not on && `shell_monitor_on` | Ready line, STATUS | `CHANGES-v2.md`, Supervisor |
| `beam_on` | break-beam pin, interrupt + once a pass | the pin's level | [mode-sm] Assign Kick, LED, STATUS | `CHANGES-v2.md`, Break-beam |
| `HV` | HV ADC, every pass, first | reading × `HV_DIVIDER` × `HV_GAIN_TRIM` + `HV_OFFSET_TRIM_V`; its time is kept | [mode-sm], [charge-sm] overvoltage, STATUS, EV_FAULT b, the watchdog | nowhere |
| `done_latched` | DONE pin, rising-edge interrupt | 1 on a rising edge; back to 0 each pass while `charge_on == 0` | [charge-sm] | nowhere (the charge chart reads it) |

## Decision

* **Battery, heartbeat, shell, beam: no chart.** Thresholds with a debounce, already in `CHANGES-v2.md`, and each
  only drops `ready` (or arms nothing).
* **DONE latch and HV reading: one small chart, `flowcharts/sensors.png`.** Both feed safety decisions: DONE ends
  each charge cycle, and its reset comes from the power stage's `charge_on`; the HV reading's age decides whether
  the watchdog is fed. Neither is drawn or written down anywhere else.

## The chart

```
{sensors}

INPUTS:
DONE pin rising edge		- interrupt (from {hardware})
charge_on					- 1 = CHARGE is high (from {power-stage})
HV ADC						- raw reading (from {hardware})

OUTPUTS:
done_latched				- 1 = DONE rose since CHARGE last went high (to [charge-sm])
HV							- bank volts (to [mode-sm], [charge-sm], [Supervisor])
time_since_HV				- ms since the last HV reading; the watchdog is fed only while <= 50 ms (to the watchdog)


DONE Latch (interrupt: DONE pin rising edge)

  Start --> (done_latched = 1) --> End


DONE Latch Reset (every pass, before [charge-sm])

  Start
    |
    v
  <charge_on?> --True--> End
    | False
    v
  (done_latched = 0) --> End


HV Reading (every pass, first in the loop)

  Start
    |
    v
  HV = HV ADC × HV_DIVIDER × HV_GAIN_TRIM + HV_OFFSET_TRIM_V
    |
    v
  (HV_read_time = now) --> End
```

* The interrupt is needed: on a nearly full bank DONE can pulse for less than one loop pass.
* 50 ms is `HV_STALE_MS`; the watchdog is `WATCHDOG_MS` (1 s). A loop that stops reading HV stops feeding it.
