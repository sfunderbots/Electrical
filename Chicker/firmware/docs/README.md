# Chicker firmware docs

## Start here

| If you want to… | Read |
|---|---|
| know what the v2 firmware does and why it changed | `CHANGES-v2.md` |
| understand the mode machine split behind those charts | `plans/MODE-SPLIT-PLAN.md` |
| see why Mode, Kick and Damp are one machine on three sheets | `plans/MODE-MERGE-PLAN.md` |
| see the planned power stage (safety driver for CHARGE, ~DISCHARGE, KICK, and CHIP pins) | `plans/POWER-STAGE-PLAN.md` |
| test the firmware on the real board | `plans/BOARD-TEST-PLAN.md` |
| trace a line of code back to the decision behind it ("element 17", "note KCK-2") | `reviews/` |

## Folders

| Folder | What is in it | Current? |
|---|---|---|
| `reviews/` | The charge, mode and coupled reviews: every chart element, what was agreed and why. The current code is written from them. | Yes, until the split is built |
| `plans/` | `MODE-SPLIT-PLAN.md` (the agreed split: Supervisor, Mode, Kick, Damp), `MODE-MERGE-PLAN.md` (Mode, Kick and Damp back into one machine, built 2026-12-15), `POWER-STAGE-PLAN.md` (safety driver for CHARGE, ~DISCHARGE, KICK, and CHIP pins; not drawn yet), `BOARD-TEST-PLAN.md` (USB-only, then bench sessions; decisions waiting) | Yes |
| `archive/` | Docs and charts that are no longer current, kept for the record; its `README.md` says what replaced each | No |

`CHANGES-v2.md` stays at the top: it is the summary for the team.
