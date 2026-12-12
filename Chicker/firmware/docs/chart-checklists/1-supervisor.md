# Page 1: Supervisor

Keeps the board safe and owns the CAN link. Replaces the five ANY STATE paths, Heartbeat Lost, Shell Off and Locked
of the old mode chart.

## Legend box (text on the page)

- [ ] **Inputs:** `chg_ok` (battery monitor, 14.7 / 14.3 / 17.0 V), `heartbeat_ok` (a good CAN frame within
  `HEARTBEAT_TIMEOUT_MS` = 5 s, from CAN Receive), `shell_off` (shell not on **and** shell checked, from the Shell
  flowchart), `chg_disable_chip_level` (charge machine).
- [ ] **Outputs:** `ready`, `abort_kicker` (both to the mode machine only), events for the Pi.

## Boxes

| Done | Box | `ready` | `abort_kicker` | On entry |
|---|---|---|---|---|
| [ ] | Wait for Bat | 0 | 1 | — |
| [ ] | Start BKBM interrupt | 0 | 0 | — |
| [ ] | Ready | 1 | 0 | — |
| [ ] | Heartbeat Lost | 0 | 0 | event `EV_COMMS_LOST` |
| [ ] | Shell Off | 0 | 1 | — |
| [ ] | Locked | 0 | 1 | — (the charge machine already sent `EV_FAULT`) |

`abort_kicker = 1` asks the mode machine to cut a kick pulse in flight (battery gone, shell off, faulty charger). A
lost heartbeat lets a pulse finish. The mode machine passes it down to Kick and Damp in the same loop pass.

## ANY STATE boxes (priority order)

| Done | # | ANY STATE (except …) | Label | To |
|---|---|---|---|---|
| [ ] | 1 | except Locked | `chg_disable_chip_level == 1` | Locked |
| [ ] | 2 | except Locked, Wait for Bat | `chg_ok == 0` | Wait for Bat |
| [ ] | 3 | except Locked, Wait for Bat, Shell Off | `shell_off == 1` | Shell Off |

## Arrows

| Done | From | Label | To |
|---|---|---|---|
| [ ] | Wait for Bat | `chg_ok == 1` | Start BKBM interrupt |
| [ ] | Start BKBM interrupt | `heartbeat_ok == 1` | Ready |
| [ ] | Ready | `heartbeat_ok == 0` | Heartbeat Lost |
| [ ] | Heartbeat Lost | (none) | Start BKBM interrupt |
| [ ] | Shell Off | `shell_off == 0` | Start BKBM interrupt |
| — | Locked | no arrows out (only a reboot) | — |

The heartbeat arrow leaves **Ready only**: in Start BKBM the board is already waiting for the Pi, so it must not
loop through Heartbeat Lost.

## Flowchart: CAN Receive (runs for every frame, up to 8 per loop pass)

- [ ] Frame arrives → `protocol.decode`: valid ID, length, PW in range?
- [ ] **No** → reject, event `EV_CMD_REJECTED` (CAN id, reason). Nothing else changes; nothing is de-armed.
- [ ] **Yes** → restart the heartbeat timer (any good frame does this), then by kind:
  - [ ] `CMD_HEARTBEAT` → count missed sequence numbers (diagnostics only). Done.
  - [ ] `CMD_SHELL_CHECK` → set "shell checked" on / off → event `EV_SHELL`. Accepted in every state. Done.
  - [ ] `CMD_MODE` / `CMD_KICK` / `CMD_DAMP` → `ready == 0`? → reject: `EV_CMD_REJECTED`, reason `FAULTED` in
    Locked, else `NOT_READY`. Not saved for later.
  - [ ] → `ready == 1` → hand to the mode machine (queued, one per loop pass, in order; queue full → reject).

## Flowchart: CAN Send (every loop pass)

- [ ] Send the events every machine queued this pass, in order: supervisor, mode, kick, damp, charge.
- [ ] Every `STATUS_PERIOD_MS` (50 ms): build and send STATUS from what each machine reports.
- [ ] STATUS flags from the supervisor: `FL_BEAM` (ball in the beam), `FL_SHELL` (shell not on),
  `FL_HEARTBEAT_OK`.

## Flowchart: Shell (every `SHELL_SAMPLE_MS`, 10 ms)

- [ ] Read the reed voltage → average (`SHELL_FILTER_MS`) → reading: on / off / reed disconnected / not read yet.
- [ ] "On" needs the average below `SHELL_ZERO_MAX_V` for `SHELL_ON_WAIT_MS` (3 s).
- [ ] `shell_off = 1` when the reading is not "on" **and** the shell is checked.
- [ ] Reading changed → event `EV_SHELL` (reading, mV, checked).
- [ ] Heartbeat back (`heartbeat_ok` 0 → 1) → event `EV_SHELL`, so a restarted Pi learns whether the shell is checked.
- [ ] The Pi's "not checked" lasts until the board reboots; a lost heartbeat does not undo it.

## Flowchart: Break-beam (beam interrupt, plus once per loop pass)

- [ ] Beam changed → `beam_on` → LED on / off.
- [ ] The same beam interrupt also runs the Assign Kick flowcharts on the Kick and Damp pages. The beam is hardware
  they read directly; the supervisor sends them nothing.
- [ ] No event to the Pi; the STATUS flag `FL_BEAM` is enough (decision 4).
- [ ] Once per loop pass as well: a ball already in the beam when a kick is armed makes no interrupt.
