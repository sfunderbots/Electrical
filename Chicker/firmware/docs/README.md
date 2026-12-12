# Chicker firmware docs

## Start here

| If you want to… | Read |
|---|---|
| know what the v2 firmware does and why it changed | `CHANGES-v2.md` |
| draw the new charts (the next step) | `chart-checklists/` (start with `0-overview.md`) |
| understand the mode machine split behind those charts | `plans/MODE-BOSS-CHILD-PLAN.md` |
| test the firmware on the real board | `plans/BOARD-TEST-PLAN.md` |
| trace a line of code back to the decision behind it ("element 17", "note KCK-2") | `reviews/` |

## Folders

| Folder | What is in it | Current? |
|---|---|---|
| `reviews/` | The charge, mode and coupled reviews: every chart element, what was agreed and why. The current code is written from them. | Yes, until the split is built |
| `plans/` | `MODE-BOSS-CHILD-PLAN.md` (the agreed split: Supervisor, Mode boss, Kick, Damp), `BOARD-TEST-PLAN.md` (USB-only, then bench sessions; decisions waiting) | Yes |
| `chart-checklists/` | One checklist per chart page: every box with its outputs, every arrow with its label | Yes |
| `archive/` | Docs and charts that are no longer current, kept for the record; its `README.md` says what replaced each | No |

`CHANGES-v2.md` stays at the top: it is the summary for the team.
