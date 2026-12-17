# Chicker firmware docs

## Start here

| If you want to… | Read |
|---|---|
| know what the firmware does | the charts in `../flowcharts/` (the source) |
| know what the v2 firmware does and why it changed | `CHANGES-v2.md` |
| see the power stage's vulnerability fix still to build | `plans/POWER-STAGE-PLAN.md` |
| see what the sensors do, and their chart to draw | `plans/SENSORS-PLAN.md` |
| see what still changes on the supervisor chart | `plans/SUPERVISOR-PLAN.md` |
| test the firmware on the real board | `plans/BOARD-TEST-PLAN.md` |
| trace a line of code back to the decision behind it ("element 17", "note KCK-2") | `reviews/` |

## Folders

| Folder | What is in it |
|---|---|
| `plans/` | only what is not drawn or built yet: `POWER-STAGE-PLAN.md`, `SENSORS-PLAN.md`, `SUPERVISOR-PLAN.md`, `BOARD-TEST-PLAN.md` |
| `reviews/` | the October charge, mode and coupled reviews: every element of the first two charts, what was agreed and why |

`CHANGES-v2.md` stays at the top: it is the summary for the team. Older plans, session notes, chart checklists and
the earlier charts were deleted on 2026-12-16 once the charts had them; they are in git history (commit `0f64b9b`
and before).
