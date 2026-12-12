# Chart checklists: overview

One checklist per page of the new charts, written from `../plans/MODE-SPLIT-PLAN.md` (2026-12-12). Draw from these,
tick each `[ ]`, then the drawn `.drawio` is checked against them box by box before any code is written.

| File | Page | Where |
|---|---|---|
| `1-supervisor.md` | Supervisor + CAN Receive, CAN Send, Break-beam, Shell flowcharts | new page in the mode `.drawio` |
| `2-mode.md` | Mode | new page in the mode `.drawio` |
| `3-kick.md` | Kick machine + its Assign Kick flowchart | new page in the mode `.drawio` |
| `4-damp.md` | Damp machine + its Assign Kick flowchart | new page in the mode `.drawio` |
| `5-charge.md` | Changes to the existing charge chart | `flowcharts/chicker-charge-state-machine-v2.drawio` |

Order: 1 → 2 → 3 → 4 → 5. Each page only reads signals from the pages before it, plus hardware.

## Rules for every page

- **One box = one state.** No box does two chart boxes' jobs.
- **Every box lists every output of its machine** with its value in that box. Nothing is "left as it was".
- **Every arrow has its exact label** from the checklist. An arrow with no label is taken on the next loop pass.
- **ANY STATE boxes** list their exceptions, and are numbered in priority order (1 is checked first).
- **One arrow per loop pass.** The first arrow whose label is true is taken.
- **A machine writes only its own outputs.** Signals go down one chain: supervisor → mode → charge / kick / damp.
  **Only the mode machine talks to Charge, Kick and Damp.** Read "upwards": `kick_wants_hold` / `damp_wants_hold`
  (to the mode machine), `chg_disable_chip_level` (to the supervisor). Hardware (battery, beam, kicker driver) is
  read directly by whichever machine needs it.
- Flowcharts (CAN Receive, CAN Send, Break-beam, Shell, Assign Kick) are drawn as flowcharts, not states: they run
  to the end each time they are triggered.
- Items marked **(decision N)** follow the recommendation in the plan's "Not decided yet" list. Draw them; if Henry
  decides otherwise, they change.

## Signals between pages

```
[ ] = state machine   { } = hardware   text on an arrow = the signal

[Supervisor]
     │
     │  ready, abort_kicker, command
     ▼
  [Mode] ◀────────────────────────────────────────────────────────────────────────────────────────────┐
     │                                                                                                │
     ├── chg_stop_mode_ctrl, chg_hold_mode_ctrl ───────────────────────▶ [Charge]                     │
     │                                                                                                │
     ├── kick_enable, kick_request_id + PW, abort_kicker_mode_ctrl ────▶ [Kick] ── kick_wants_hold ───┤
     │                                                                                                │
     └── damp_enable, damp_request_id + settings, damp_kick_request_id + PW,                          │
         abort_kicker_mode_ctrl ───────────────────────────────────────▶ [Damp] ── damp_wants_hold ───┘

[Charge] ── chg_disable_chip_level ──▶ [Supervisor]

{Kicker driver} ── pwm_running, kicker_idle, last pulse time ──▶ [Mode], [Kick], [Damp]

{Break-beam} ── beam_on (interrupt) ──▶ [Supervisor] (LED, FL_BEAM), [Kick], [Damp] (Assign Kick)
```
