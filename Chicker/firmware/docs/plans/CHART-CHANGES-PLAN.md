# Chart changes to draw

Changes already in the code, waiting to be drawn. Delete each one once it is on the chart, and the file once it is empty.

## supervisor_tables: shell voltage in dV

* Events table, `EV_SHELL_READING` b: `V_shell_avg (V)` → `V_shell_avg (dV)`.
* Events table, `EV_SHELL_FAILURE` b: `V_shell_avg (V)` → `V_shell_avg (dV)`.
* Why: whole volts lose the reading (1.65 V off sends 2). In dV, 3.3 V = 33 and 1.65 V = 16, the same as HV.
