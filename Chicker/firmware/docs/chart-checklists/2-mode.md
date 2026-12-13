# Page 2: Mode

Which mode the Pi asked for. **The referee**: only one of Kick / Damp runs at a time, and it is the only machine that
writes to Charge, Kick and Damp. No Command Received box, no Wait for Message box: each mode is a state, and the
commands are the arrows. Five states (decided 2026-12-12).

**How a command reaches Kick and Damp:** a state output, `command`. Autokick Mode and Damp Mode pass the input
`command` through unchanged (`command = command`); the other states output `command = none`. No `kick_command` /
`damp_command`, no extra states, and the supervisor never sends to Kick or Damp directly. The input `command` is only
there in the pass it arrives (one per pass from the supervisor, `none` otherwise), so a held `command = command`
still hands each AUTOKICK / DAMP down once, and a repeat is a renew. Mode runs first; Kick and Damp run next in the
same pass and take `command` only while enabled (their Take in Command flowcharts) (decided 2026-12-12).

## Legend box

- [x] **Inputs:** `ready` (supervisor), `command` (supervisor, one per loop pass, only while `ready == 1`: MODE_IDLE,
  MODE_CHARGE, MODE_AUTOKICK + PW, MODE_DAMP + settings), `pwm_running` (kicker driver: a damp holds the ball),
  `kick_wants_chg_hold` (Kick), `damp_wants_chg_hold` (Damp).
- [x] **Outputs:** `chg_stop_mode_ctrl` (to the charge machine: 1 = stop and dump), `chg_hold_mode_ctrl` (to the
  charge machine: 1 = stop charging, keep the caps; the only hold), `kick_enable` (to Kick: 1 = run, and take an
  AUTOKICK; 0 = de-arm and cut any pulse now, Kick's Abort Kick), `damp_enable` (to Damp: 1 = run, and
  take a DAMP or AUTOKICK; 0 = de-arm, stop the PWM now, Damp's De-arm Kick / Stop PWM), `command` (to Kick and Damp: the input
  passed through in Autokick / Damp Mode, else `none`). The mode machine's state is the mode reported to the Pi.

## Boxes

| Done | Box | `chg_stop_mode_ctrl` | `chg_hold_mode_ctrl` | `kick_enable` | `damp_enable` | `command` |
|---|---|---|---|---|---|---|
| [x] | Not Ready | 1 | 0 | 0 | 0 | none |
| [x] | Idle Mode | 1 | 0 | 0 | 0 | none |
| [x] | Charge Mode | 0 | 0 | 0 | 0 | none |
| [x] | Autokick Mode | 0 | = `kick_wants_chg_hold` | 1 | 0 | = `command` |
| [x] | Damp Mode | 0 | = `damp_wants_chg_hold` | 0 | 1 | = `command` |

- Every output holds for as long as the machine is in the state. Nothing is sent on entry.
- `chg_hold_mode_ctrl` copies the running machine's hold request, so only the mode machine writes a charge flag.
  The mode machine runs before Kick and Damp, so it sees the request one loop pass late. Every fire waits only
  for `done == 0`, as the old code did.
- Not Ready is how the supervisor's stop reaches Charge, Kick and Damp: `chg_stop_mode_ctrl = 1` (stop and dump),
  both enables 0. The run order (supervisor → mode → kick → damp → charge) makes it the same loop pass.
- Idle Mode and Charge Mode (and Not Ready) hold both enables at 0, so in the pass the mode changes Kick goes to
  Abort Kick and Damp to De-arm Kick / Stop PWM: armed drops, a kick pulse in flight is cut, the damp PWM stops.

## ANY STATE boxes (priority order)

| Done | # | ANY STATE (except …) | Label | To |
|---|---|---|---|---|
| [x] | 1 | except Not Ready | `ready == 0` | Not Ready |
| [x] | 2 | except Not Ready | `command` | ◇ Which Mode? |

Box 1 is checked first, so a command in the pass `ready` drops is not acted on. No command reaches Not Ready anyway:
the supervisor's CAN Receive (page 1) rejects commands while `ready == 0`, so the mode machine doesn't check a command
against `ready` itself.

## Decisions: Which Mode?, then pwm_running? on the AUTOKICK branch

```
command ──▶ ◇ Which Mode? ◇
   ├── MODE_IDLE ─────▶ Idle Mode
   ├── MODE_CHARGE ───▶ Charge Mode
   ├── MODE_AUTOKICK ─▶ ◇ pwm_running? ◇ ── Yes ──▶ Damp Mode (the kick during a damp)
   │                                    └── No ───▶ Autokick Mode
   ├── MODE_DAMP ─────▶ Damp Mode
   └── else ──────────▶ back to the state it came from
```

| Done | Decision | Label | To |
|---|---|---|---|
| [x] | Which Mode? | `MODE_IDLE` | Idle Mode |
| [x] | Which Mode? | `MODE_CHARGE` | Charge Mode |
| [x] | Which Mode? | `MODE_AUTOKICK` | ◇ pwm_running? |
| [x] | Which Mode? | `MODE_DAMP` | Damp Mode |
| [x] | Which Mode? | else | back to the state it came from (can't happen: the supervisor only passes these four) |
| [x] | pwm_running? | Yes | Damp Mode |
| [x] | pwm_running? | No | Autokick Mode |

Which Mode? only looks at the command. Whether the damp is holding the ball is a separate question that only matters
for an AUTOKICK, so it is its own diamond on that branch.

**`pwm_running?` Yes → Damp Mode** is a re-entry: `damp_enable` stays 1, so the damp is **not** restarted. In the
same pass the damp machine (page 4) takes the AUTOKICK + PW from the passed-through `command` and arms the kick from
where it is:
Take in Command sets `new_kick_request` → Wait → **Arm Kick in Damp** (`armed = 1`, takes the PW) → Wait, PWM still
holding → ball in the beam → Kick with PW Assigned (or the low-bank path). In Wait, `new_kick_request` is checked
before the damp timeout, so a kick that arrives in the last pass of a damp is still armed.

- **Re-entering the same state keeps its outputs:** `kick_enable` / `damp_enable` never drop, so a repeat AUTOKICK or
  DAMP is taken once (it is only on `command` for one pass) and Kick / Damp decide whether it is a renew. Mode never
  reads `armed`.
- `pwm_running` (kicker driver) is the only thing Mode reads to route an AUTOKICK. It is only true while the damp holds
  the ball, so an AUTOKICK then goes to Damp (the kick fires straight out of the hold). Before the PWM starts, or
  during a low-bank recharge, it goes to Autokick Mode: Damp de-arms and Kick takes the request.
- A repeat IDLE or CHARGE re-enters the same state: same outputs. Kick and Damp only take AUTOKICK / DAMP.

## Arrows

| Done | From | Label | To |
|---|---|---|---|
| [x] | Not Ready | `ready == 1` | Idle Mode |

- The mode machine gets no "done" back: it stays in Autokick Mode / Damp Mode until a different command arrives, also
  after the 2 s arm timeout (decision 2).

## What this replaces on the old mode chart

- [x] Wait for Bat, Start BKBM interrupt, Heartbeat Lost, Shell Off, Locked and their ANY STATE boxes: Not Ready,
  plus the supervisor's Ready line.
- [x] Command Received, Wait for Message: gone (the arrows above).
- [x] Message handling (#7): moved to the supervisor's CAN Receive (page 1).
- [x] Set Idle Mode, Set Charge Mode, Set Autokick Mode, Set Damp Mode: Idle Mode, Charge Mode, Autokick Mode, Damp
  Mode.
- [x] Renew Kick / Renew Damp routing: Which Mode? sends the repeat back into Autokick Mode / Damp Mode, and Kick /
  Damp decide the renew.
- [x] Arm Kick in a damp + "set mode back to MODE_DAMP": the AUTOKICK branch's `pwm_running?` Yes → Damp Mode (the
  mode never leaves Damp Mode).
- [x] The kick's and damp's own charge holds: `chg_hold_mode_ctrl` copies `kick_wants_chg_hold` / `damp_wants_chg_hold`.
