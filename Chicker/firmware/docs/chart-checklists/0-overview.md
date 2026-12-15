# Chart checklists: overview

One checklist per page of the new charts, written from `../plans/MODE-SPLIT-PLAN.md` (2026-12-12). Draw from these,
tick each `[ ]`, then the drawn `.drawio` is checked against them box by box before any code is written.

| File | Page | Where |
|---|---|---|
| `../archive/chart-checklists/1-supervisor.md` (drawn, archived 2026-12-14) | Supervisor: the Ready line, CAN Receive and CAN Send flowcharts (no states) | `flowcharts/supervisor.drawio` |
| `../archive/chart-checklists/2-mode.md` (drawn, archived 2026-12-14) | Mode | `flowcharts/mode-sm.drawio` (merged machine, Mode sheet, 2026-12-15); split version in `../archive/flowcharts-v2-split/` |
| `../archive/chart-checklists/3-kick.md` (drawn, archived 2026-12-14) | Kick machine + its Renew Command and Assign Kick flowcharts | `flowcharts/kick-sheet.drawio` (Kick sheet of the mode machine, 2026-12-15); split version in `../archive/flowcharts-v2-split/` |
| `../archive/chart-checklists/4-damp.md` (drawn, archived 2026-12-14) | Damp machine + its Renew Command and Assign Kick flowcharts; a kick during a damp waits for the beam | `flowcharts/damp-sheet.drawio` (Damp sheet of the mode machine, 2026-12-15); split version in `../archive/flowcharts-v2-split/` |
| `4-damp-kick-now.md` | Fallback, not built: a kick during a damp fires when asked, without the beam (DMP-5) | a separate page, kept |
| `../archive/chart-checklists/5-charge.md` (drawn, archived 2026-12-14) | Changes to the existing charge chart | `flowcharts/charge-sm.drawio` |
| `6-sensors.md` | Battery, Heartbeat, Shell machines + Shell filter, Break-beam, HV reading, DONE latch flowcharts | new page in the mode `.drawio` |
| `7-hardware.md` | Power Stage machine, kicker actions, Run kicker actions, Watchdog, Crash flowcharts | `flowcharts/hardware.drawio` (new) |

Order: 1 → 2 → 3 → 4 → 5, then 6 and 7. Signals go down the pages; pages 6 (sensors) and 7 (hardware) already work
in the code, so they are drawn last.

## Rules for every page

- **One box = one state.** No box does two chart boxes' jobs.
- **Every box lists every output of its machine** with its value in that box. Nothing is "left as it was".
- **Every arrow has its exact label** from the checklist. An arrow with no label is taken on the next loop pass.
- **ANY STATE boxes** list their exceptions, and are numbered in priority order (1 is checked first).
- **One arrow per loop pass.** The first arrow whose label is true is taken.
- **A machine writes only its own outputs.** Signals go down one chain: supervisor → mode → charge / kick / damp.
  **Only the mode machine talks to Charge, Kick and Damp.** Read "upwards": `kick_wants_chg_hold` / `damp_wants_chg_hold`
  (to the mode machine), `charger_disabled` (to the supervisor). Hardware (battery, beam, kicker driver, power stage) is
  read directly by whichever machine needs it.
- Flowcharts (CAN Receive, CAN Send, Shell filter, Break-beam, Renew Command, Assign Kick) are drawn
  as flowcharts, not states: they run to the end each time they are triggered.
- Items marked **(decision N)** follow the recommendation in the plan's "Not decided yet" list. Draw them; if Henry
  decides otherwise, they change.

## Signals between pages

```
[ ] = state machine   { } = hardware   text on an arrow = the signal

[Supervisor]      ready + CAN Receive / Send (sensors: page 6)
     │
     │  ready, command
     ▼
  [Mode] ◀──────────────────────────────────────────────────────────────────────────────────┐
     │                                                                                      │
     ├── chg_stop_mode_ctrl, chg_hold_mode_ctrl ─────▶ [Charge]                             │
     │                                                                                      │
     ├── kick_enable, command ───────────────────────▶ [Kick] ── kick_wants_chg_hold ───────┤
     │                                                                                      │
     └── damp_enable, command ───────────────────────▶ [Damp] ── damp_wants_chg_hold ───────┘

[Charge] ── charger_disabled ──▶ [Supervisor]

[Charge] ── charge_req, discharge_req ──▶ {Power stage} ── charge_on (time since last chg) ──▶ [Charge]

{Kicker driver} ── pwm_running, last pulse time ──▶ [Mode], [Kick], [Damp]

{Break-beam} ── beam_on (interrupt) ──▶ {LED}, [Supervisor] (FL_BALL_IN_BEAM), [Kick], [Damp] (Assign Kick)
```
