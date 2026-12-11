"""Every arrow on Henry's two charts. The simulator fails if the firmware takes one that is not listed here.

    (from_state, to_state, chart_label)

ANY = from any state the "ANY STATE" box applies to. This lives here and not on the board because only the
tests need it.
"""

from sim.harness import make_constants

# puts the firmware folder on the import path
make_constants()
from state_machines import charge_sm     # noqa: E402
from state_machines.mode_sm import mode_states       # noqa: E402

ANY = -1


class NotOnChart(Exception):
    pass


# Disabled has no arrows out.
CHARGE_ARROWS = (
    # ---- ANY STATE rules, in priority order --------------------------------------------------------
    (ANY, charge_sm.FAULT_OVERVOLTAGE, "HV >= 220V (3 readings)"),
    (charge_sm.FAULT_OVERVOLTAGE, charge_sm.DISABLED, ""),
    (ANY, charge_sm.WAIT_FOR_BAT, "chg_ok == 0"),
    (ANY, charge_sm.INHIBITED, "chg_stop_mode_ctrl == 1"),
    (ANY, charge_sm.NOT_CHARGING, "chg_ok == 1 && chg_stop_mode_ctrl == 0 && chg_hold_mode_ctrl == 1"),

    # ---- battery start-up path (elements 2, 3) -------------------------------------------------------
    (charge_sm.WAIT_FOR_BAT, charge_sm.STARTUP, "chg_ok == 1 && chg_stop_mode_ctrl == 0"),
    (charge_sm.STARTUP, charge_sm.NEW_CHARGE_FROM_BAT, ""),
    (charge_sm.NEW_CHARGE_FROM_BAT, charge_sm.CHARGE_TOGGLE_RESET_FROM_BAT, "Wait for 2s"),

    # ---- mode-machine path (elements 5, 5a, 6) -------------------------------------------------------
    (charge_sm.INHIBITED, charge_sm.NOT_CHARGING, "chg_ok == 1 && chg_stop_mode_ctrl == 0"),
    (charge_sm.NOT_CHARGING, charge_sm.NEW_CHARGE, "chg_hold_mode_ctrl == 0"),
    (charge_sm.NEW_CHARGE, charge_sm.CHARGE_TOGGLE_RESET, "Wait for 50ms"),

    # ---- GUARD before every new cycle (element 7) -----------------------------------------------------
    (charge_sm.CHARGE_TOGGLE_RESET, charge_sm.CHARGE_TOGGLE_WAIT, "GUARD: time since last chg >= 500ms"),
    (charge_sm.CHARGE_TOGGLE_RESET_FROM_BAT, charge_sm.CHARGE_TOGGLE_WAIT, "GUARD: time since last chg >= 500ms"),

    # ---- did the charger start? (element 8) -----------------------------------------------------------
    (charge_sm.CHARGE_TOGGLE_WAIT, charge_sm.CHARGE_STARTED, "wait for 50ms, done == 1, latched"),
    (charge_sm.CHARGE_TOGGLE_WAIT, charge_sm.FAULT_UVLO_THERMAL, "wait for 50ms, done == 0, latched"),
    (charge_sm.FAULT_UVLO_THERMAL, charge_sm.DISABLED, ""),

    # ---- safe_chg bench test (element 9, off unless SAFE_CHARGE = 1) ---------------------------------
    (charge_sm.CHARGE_STARTED, charge_sm.CHARGED_TO_50V, "safe_chg == 1, GUARD: time since last chg >= 236ms"),
    (charge_sm.CHARGED_TO_50V, charge_sm.SAFE_CHARGE_TEST_DONE, "wait 5s"),
    (charge_sm.SAFE_CHARGE_TEST_DONE, charge_sm.DISABLED, ""),

    # ---- has it charged? (element 10) ----------------------------------------------------------------
    (charge_sm.CHARGE_STARTED, charge_sm.ASSUMING_CHARGED, "safe_chg == 0, GUARD: time since last chg >= 4500ms, done == 0"),
    (charge_sm.CHARGE_STARTED, charge_sm.FAULT_TOO_SLOW, "safe_chg == 0, GUARD: time since last chg >= 4500ms, done == 1"),
    (charge_sm.FAULT_TOO_SLOW, charge_sm.DISABLED, ""),

    # ---- 5 s top-off (element 11) --------------------------------------------------------------------
    (charge_sm.ASSUMING_CHARGED, charge_sm.CHARGE_TOGGLE, "GUARD: time since last chg >= 5000ms"),
    (charge_sm.CHARGE_TOGGLE, charge_sm.CHARGE_TOGGLE_WAIT, "CHARGE low 50ms"),
)

MODE_ARROWS = (
    # ---- ANY STATE rules, in priority order ------------------------------------------------------------
    (ANY, mode_states.LOCKED, "chg_disable_chip_level == 1"),
    (ANY, mode_states.WAIT_FOR_BAT, "chg_ok == 0"),
    (ANY, mode_states.SHELL_OFF, "shell == off"),
    (mode_states.SHELL_OFF, mode_states.START_BKBM, "shell == on"),
    (ANY, mode_states.HEARTBEAT_LOST, "heartbeat == stops"),
    (mode_states.HEARTBEAT_LOST, mode_states.START_BKBM, ""),

    # ---- a good command arrived (element 7): Command Received -> one of these ------------------------------
    (ANY, mode_states.SET_IDLE_MODE, "mode == MODE_IDLE"),
    (ANY, mode_states.SET_CHARGE_MODE, "mode == MODE_CHG"),
    (ANY, mode_states.SET_AUTOKICK_MODE, "mode == MODE_AUTOKICK && PWM not running && kick not armed"),
    (ANY, mode_states.RENEW_KICK, "mode == MODE_AUTOKICK && PWM not running && kick armed"),
    (ANY, mode_states.ARM_KICK_IN_DAMP, "mode == MODE_AUTOKICK && PWM running"),
    (ANY, mode_states.SET_DAMP_MODE, "mode == MODE_DAMP && PWM not running"),
    (ANY, mode_states.RENEW_DAMP, "mode == MODE_DAMP && PWM running"),

    # ---- start-up (elements 2, 3, 6) ----------------------------------------------------------------------
    (mode_states.WAIT_FOR_BAT, mode_states.START_BKBM, "chg_ok == 1"),
    (mode_states.START_BKBM, mode_states.SET_IDLE_MODE, "heartbeat == OK"),
    (mode_states.SET_IDLE_MODE, mode_states.WAIT_FOR_MESSAGE, ""),

    # ---- charging (element 8) -------------------------------------------------------------------------------
    (mode_states.SET_CHARGE_MODE, mode_states.ENABLE_CHARGING, ""),
    (mode_states.ENABLE_CHARGING, mode_states.WAIT_FOR_MESSAGE, ""),

    # ---- AUTOKICK (elements 9-12, 21, 23) -------------------------------------------------------------------
    (mode_states.SET_AUTOKICK_MODE, mode_states.AUTOKICK_ENABLE_CHARGING, ""),
    (mode_states.AUTOKICK_ENABLE_CHARGING, mode_states.ARM_KICK, "last kick >= KICK_MIN_INTERVAL_MS"),
    (mode_states.ARM_KICK, mode_states.WAIT_FOR_KICK, ""),
    (mode_states.RENEW_KICK, mode_states.WAIT_FOR_KICK, ""),
    (mode_states.WAIT_FOR_KICK, mode_states.CHARGE_HOLD, "HV >= 100V && kick assigned"),
    (mode_states.WAIT_FOR_KICK, mode_states.KICK_TIMED_OUT, "kick_timeout >= 2s && no ball"),
    (mode_states.KICK_TIMED_OUT, mode_states.WAIT_FOR_MESSAGE, ""),
    (mode_states.CHARGE_HOLD, mode_states.KICK_WITH_PW_ASSIGNED, "done == 0, GUARD: PW >= 100 us && PW <= 5000 us"),
    (mode_states.KICK_WITH_PW_ASSIGNED, mode_states.ENABLE_CHARGING, ""),

    # ---- DAMP (elements 14-20) ------------------------------------------------------------------------------
    (mode_states.SET_DAMP_MODE, mode_states.DAMP_ENABLE_CHARGING, ""),
    (mode_states.DAMP_ENABLE_CHARGING, mode_states.DAMP_CHARGE_HOLD, "last kick >= KICK_MIN_INTERVAL_MS && HV >= 180"),
    (mode_states.DAMP_CHARGE_HOLD, mode_states.INITIAL_KICK, "done == 0"),
    (mode_states.INITIAL_KICK, mode_states.START_DAMPING_PWM, "wait for 5 x PW = 4ms"),
    (mode_states.START_DAMPING_PWM, mode_states.DAMP_WAIT, ""),
    (mode_states.RENEW_DAMP, mode_states.DAMP_WAIT, ""),
    (mode_states.ARM_KICK_IN_DAMP, mode_states.DAMP_WAIT, ""),
    (mode_states.DAMP_WAIT, mode_states.KICK_WITH_PW_ASSIGNED, "HV >= 100V && kick assigned -> GUARD"),
    (mode_states.DAMP_WAIT, mode_states.DAMP_STOP_PWM, "HV < 100V && kick assigned"),
    (mode_states.DAMP_WAIT, mode_states.DAMP_DONE, "time since last DAMP >= timeout || max hold"),
    (mode_states.DAMP_WAIT, mode_states.HV_ADJUSTMENT, "time since last HV adjustment >= DAMP_ADJUST_PERIOD_MS"),
    (mode_states.HV_ADJUSTMENT, mode_states.SET_DUTY, ""),
    (mode_states.SET_DUTY, mode_states.DAMP_WAIT, ""),
    (mode_states.DAMP_DONE, mode_states.ENABLE_CHARGING, ""),
    (mode_states.DAMP_STOP_PWM, mode_states.RECHARGE_FOR_KICK, "wait 50ms"),
    (mode_states.RECHARGE_FOR_KICK, mode_states.WAIT_FOR_KICK, ""),
)

ARROWS = {"ChargeSM": CHARGE_ARROWS, "ModeSM": MODE_ARROWS}


def check(machine_name, names, from_state, to_state):
    """Raise if this move is not an arrow on the chart."""
    on_chart = False
    for arrow_from, arrow_to, _ in ARROWS[machine_name]:
        same_start = arrow_from == ANY or arrow_from == from_state
        if same_start and arrow_to == to_state:
            on_chart = True
    if not on_chart:
        raise NotOnChart("%s: %s -> %s is not on the chart" % (
            machine_name, names[from_state], names[to_state]))
