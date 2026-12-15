# Chicker firmware docs

## Start here

| If you want to… | Read |
|---|---|
| know what the v2 firmware does and why it changed | `CHANGES-v2.md` |
| draw the last two charts (sensors, hardware) | `chart-checklists/` (start with `0-overview.md`) |
| understand the mode machine split behind those charts | `plans/MODE-SPLIT-PLAN.md` |
| see why Mode, Kick and Damp are one machine on three sheets | `plans/MODE-MERGE-PLAN.md` |
| test the firmware on the real board | `plans/BOARD-TEST-PLAN.md` |
| trace a line of code back to the decision behind it ("element 17", "note KCK-2") | `reviews/` |

## Folders

| Folder | What is in it | Current? |
|---|---|---|
| `reviews/` | The charge, mode and coupled reviews: every chart element, what was agreed and why. The current code is written from them. | Yes, until the split is built |
| `plans/` | `MODE-SPLIT-PLAN.md` (the agreed split: Supervisor, Mode, Kick, Damp), `MODE-MERGE-PLAN.md` (Mode, Kick and Damp back into one machine, built 2026-12-15), `BOARD-TEST-PLAN.md` (USB-only, then bench sessions; decisions waiting) | Yes |
| `chart-checklists/` | One checklist per chart page still to draw (6 sensors, 7 hardware) and the damp fallback: every box with its outputs, every arrow with its label. Pages 1–5 are drawn, their checklists are in `archive/chart-checklists/` | Yes |
| `archive/` | Docs and charts that are no longer current, kept for the record; its `README.md` says what replaced each | No |

`CHANGES-v2.md` stays at the top: it is the summary for the team.
