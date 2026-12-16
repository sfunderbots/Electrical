# Archive

Docs that no longer describe the firmware or the plan, kept for the record. Nothing here is current.

When moving a doc in, add a line below: the file, the date, and what replaced it.

| File | Archived | Replaced by |
|---|---|---|
| `REVIEW-PLAN.md` | 2026-12-12 | The chart review is complete. "Tabled for later" moved to `../plans/BOARD-TEST-PLAN.md`; bench list and team items are in BOARD-TEST-PLAN and `../CHANGES-v2.md` |
| `chart-checklists/` (pages 1–5: supervisor, mode, kick, damp, charge) | 2026-12-14 | The drawn charts `flowcharts/*.drawio`, every box ticked. Open items moved: page 5 Open 7 is in `../plans/SESSION-NOTES-2026-12-14.md`, page 4's beam-blank bench check is in `../plans/BOARD-TEST-PLAN.md` (Session 2). Pages 6–7 and the damp fallback followed on 2026-12-15 (row above) |
| `chart-checklists/` (0 overview, 4 damp kick-now fallback, 6 sensors, 7 hardware) | 2026-12-15 | No chart for sensors and hardware: thresholds and drivers, described in `../CHANGES-v2.md`. The kick-now fallback is replaced by the AUTOKICK stopping the hold (`../plans/MODE-MERGE-PLAN.md`). Hardware Open 2 moved to CHANGES-v2's Kicker section |
| `flowcharts-v2-split/` (mode, kick and damp `.drawio` + `.png`; `mode-sm.png` recovered from git) | 2026-12-15 | The merged mode machine (`../plans/MODE-MERGE-PLAN.md`): `flowcharts/mode-sm.png`, `kick-sheet.png`, `damp-sheet.png`. The code in `state_machines/` still follows these until the merge is built |
| `flowcharts-v1/` (charge and mode `.drawio` + `.png`) | 2026-12-12 | `flowcharts/*-v2.*` (2026-10-25). Kept because column 1 of the two review docs is these charts |
