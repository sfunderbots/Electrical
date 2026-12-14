# Charge state machine: decides when the LT3750 flyback charger runs and when the caps are dumped.
#
# Source: Henry's chart flowcharts/chicker-charge-state-machine-v2.drawio, agreed element by element in
# docs/reviews/CHARGE-STATE-MACHINE-REVIEW.md ("element N" below points there). State names are the chart's names.
#
# How to read this file
#   update_state() runs once per main loop pass, in two parts like a lab-style state machine.
#   1. Pick the next state, one arrow at most, first true arrow wins:
#        _next_state_from_any_state()   the ANY STATE boxes, checked first so they always win
#        _next_state_from_current_state()       switch (state), one branch per chart state
#   2. Set the outputs:
#        _output_logic()            what happens once on entering a state
#        PINS                       what each state does with CHARGE and the dump
#   The simulator checks every move against the chart (sim/chart_arrows.py).
#
# Inputs (ChargeInputs, filled by app.py every loop pass, chart names):
#   chg_ok               1 = battery present (battery monitor: 14.4-17.0 V, debounced)
#   chg_stop_mode_ctrl   1 = stop charging AND dump the caps            (written only by the mode machine)
#   chg_hold_mode_ctrl   1 = stop charging, keep the caps charged       (written only by the mode machine)
#   done_state           LT3750 DONE pin right now: 1 = charging, 0 = finished / stopped / faulted
#   done_latched         1 = DONE went high since CHARGE last went high ("done == 1, latched" on the chart)
#   charge_pin           the CHARGE pin as the power stage actually drives it (1 = high)
#   HV_voltage           bank voltage in volts (only used for the overvoltage rule X-1)
#
# Outputs (read by app.py after update_state()):
#   charge_req           True = ask the power stage for CHARGE high
#   discharge_req        True = ask the power stage to dump (~DISCHARGE low)
#   chg_disable_chip_level   1 once Disabled (never cleared until reboot); the mode machine goes to Locked
#   fault                why it is Disabled (protocol F_* code, sent to the Pi)
# This machine never touches a pin itself: the power stage (power_stage.py) drives CHARGE and ~DISCHARGE
# and adds its own 50 ms dead time so the two can never be on together (X-5).
#
# Every charge decision is made on TIMERS and the DONE pin, never on the HV reading (review note N-0).

from micropython import const
import utime
from comms import protocol as P
from state_machines.sm_base import StateMachine

# ---------------------------------------------------------------------------------------- states
WAIT_FOR_BAT = const(0)                  # "Wait for Bat"
STARTUP = const(1)                       # "Startup (reset vars)"
NEW_CHARGE_FROM_BAT = const(2)           # "New Charge from Bat" (wait 2 s after the battery appears)
CHARGE_TOGGLE_RESET_FROM_BAT = const(3)  # "Charge Toggle Reset from Bat" (waits at the 500 ms GUARD)
INHIBITED = const(4)                     # "Inhibited": stop charging and dump the caps
NOT_CHARGING = const(5)                  # "Not Charging": stop charging, keep the caps charged
NEW_CHARGE = const(6)                    # "New Charge" (CHARGE low 50 ms)
CHARGE_TOGGLE_RESET = const(7)           # "Charge Toggle Reset" (waits at the 500 ms GUARD)
CHARGE_TOGGLE_WAIT = const(8)            # "Charge Toggle Wait": CHARGE high, did the charger start?
CHARGE_STARTED = const(9)                # "Charge Started": charging, wait for the 4500 ms check
CHARGED_TO_50V = const(10)               # "Charged to ~50V" (safe_chg bench test only)
ASSUMING_CHARGED = const(11)             # "Assuming Charged": cycle verified, wait for the 5 s top-off
CHARGE_TOGGLE = const(12)                # "Charge Toggle": CHARGE low 50 ms, then a new cycle
DISABLED = const(13)                     # "Disabled, set chg_disable_chip_level = 1" (one-way)

# /* NEW: one state per fault, each one stores its reason and then goes to Disabled */
FAULT_OVERVOLTAGE = const(14)            # "HV >= 225"
FAULT_UVLO_THERMAL = const(15)           # "Charging Disabled, UVLO/thermal"
FAULT_TOO_SLOW = const(16)               # "Charging Disabled. Too slow to charge"
SAFE_CHARGE_TEST_DONE = const(17)        # safe_chg bench test finished
# /* END ========================== */

NAMES = ("WaitForBat", "Startup", "NewChargeFromBat", "ChargeToggleResetFromBat", "Inhibited",
         "NotCharging", "NewCharge", "ChargeToggleReset", "ChargeToggleWait", "ChargeStarted",
         "ChargedTo50V", "AssumingCharged", "ChargeToggle", "Disabled",
         "FaultOvervoltage", "FaultUVLOThermal", "FaultTooSlow", "SafeChargeTestDone")

# /* NEW: nothing may pull the machine out of these, or a fault would not end in Disabled */
FAULT_STATES = (FAULT_OVERVOLTAGE, FAULT_UVLO_THERMAL, FAULT_TOO_SLOW, SAFE_CHARGE_TEST_DONE)
# /* END ========================== */

# What each state asks the power stage for: state -> (charge_req, discharge_req)
# CHARGE stays high through Charge Started and Assuming Charged: the LT3750 stops by itself at its target,
# and the next cycle starts with the Charge Toggle (CHARGE low 50 ms, then high again).
PINS = {
    WAIT_FOR_BAT: (False, True),          # no battery: dump (the hardware's own safe state)
    STARTUP: (False, False),
    NEW_CHARGE_FROM_BAT: (False, False),
    CHARGE_TOGGLE_RESET_FROM_BAT: (False, False),
    INHIBITED: (False, True),             # stop charging and dump
    NOT_CHARGING: (False, False),         # stop charging, keep the charge
    NEW_CHARGE: (False, False),
    CHARGE_TOGGLE_RESET: (False, False),
    CHARGE_TOGGLE_WAIT: (True, False),
    CHARGE_STARTED: (True, False),
    CHARGED_TO_50V: (False, False),
    ASSUMING_CHARGED: (True, False),
    CHARGE_TOGGLE: (False, False),
    DISABLED: (False, True),              # faulty board: dump the caps (element 12)
    # /* NEW: safe straight away, same as Disabled */
    FAULT_OVERVOLTAGE: (False, True),
    FAULT_UVLO_THERMAL: (False, True),
    FAULT_TOO_SLOW: (False, True),
    SAFE_CHARGE_TEST_DONE: (False, True),
    # /* END ========================== */
}


class ChargeInputs:
    """Everything the charge machine reads, filled by app.py every loop pass."""
    __slots__ = ("chg_ok", "chg_stop_mode_ctrl", "chg_hold_mode_ctrl", "done_state", "done_latched", "charge_pin",
                 "HV_voltage")

    def __init__(self):
        self.chg_ok = 0
        self.chg_stop_mode_ctrl = 1
        self.chg_hold_mode_ctrl = 0
        self.done_state = 0
        self.done_latched = 0
        self.charge_pin = 0
        self.HV_voltage = 0.0


class ChargeSM(StateMachine):
    """
    Charge state machine: decides when the charger runs and when the caps are dumped.

    Functions:
      1. update_state: once per main loop pass, picks the next state and sets the outputs
      2. disabled: has it locked itself out after a fault?
    """
    def __init__(self, constants, now_ms):
        self.constants = constants
        StateMachine.__init__(self, NAMES, WAIT_FOR_BAT, now_ms)

        # Outputs read by app.py. Boots with no charging and the caps dumped.
        # /* CHANGED: requests, the power stage drives the pins */
        self.charge_req = False
        self.discharge_req = True
        # /* END ========================== */
        self.chg_disable_chip_level = 0
        self.fault = P.F_NONE
        self.cycles = 0                        # charge cycles that reached Assuming Charged
        self.events = []                       # messages for the Pi

        # What the arrows depend on
        self._last_chg_time = None             # "time since last chg" counts from here, None = never charged
        self._prev_charge_pin = 0              # the CHARGE pin on the previous pass
        self._overvolt_readings = 0            # readings in a row at or above OVERVOLT_V

    # ==================================================================== called by app.py
    def update_state(self, now_ms, inputs):
        """
        Runs once per main loop pass.
        Picks the next state from the inputs, then sets the outputs. One arrow at most per pass.
        """
        # 1. "time since last chg" starts when the CHARGE pin really goes high.
        #    The power stage can hold it back for its 50 ms dead time.
        if inputs.charge_pin == 1 and self._prev_charge_pin == 0:
            self._last_chg_time = now_ms
        self._prev_charge_pin = inputs.charge_pin

        # Count readings in a row, one noisy reading is not an overvoltage
        if inputs.HV_voltage >= self.constants.OVERVOLT_V:
            self._overvolt_readings += 1
        else:
            self._overvolt_readings = 0

        # 2. Next state logic
        next_state = self._next_state_logic(now_ms, inputs)

        # 3. Change state, then output logic. The power stage drives the real pins
        if next_state is not None:
            self._change_state(next_state, now_ms)
            self._output_logic(inputs)
        # /* CHANGED: renamed, these are requests not pins */
        self.charge_req, self.discharge_req = PINS[self.state]
        # /* END ========================== */

    def disabled(self):
        """True once a fault has locked charging out."""
        return self.state == DISABLED

    # ==================================================================== next state logic
    def _next_state_logic(self, now_ms, inputs):
        """Pick the next state, highest priority first. None means stay in this state."""
        next_state = self._next_state_from_any_state(inputs)
        if next_state is None:
            next_state = self._next_state_from_current_state(now_ms, inputs)
        return next_state

    def _next_state_from_any_state(self, inputs):
        """ANY STATE boxes, checked first because safety beats everything else."""
        stop_requested = inputs.chg_stop_mode_ctrl == 1
        hold_requested = inputs.chg_ok == 1 and not stop_requested and inputs.chg_hold_mode_ctrl == 1
        next_state = None

        if self.state == DISABLED:
            # one-way, only a reboot leaves it
            next_state = None

        # /* NEW ========================== */
        elif self.state in FAULT_STATES:
            # on its way to Disabled, even if the battery goes
            next_state = None
        # /* END ========================== */

        elif self._overvolt_readings >= self.constants.OVERVOLT_SAMPLES:
            # X-1: overcharging the caps is the worst thing that can happen
            next_state = FAULT_OVERVOLTAGE

        elif inputs.chg_ok == 0 and self.state != WAIT_FOR_BAT:
            # element 1: battery gone
            next_state = WAIT_FOR_BAT

        elif stop_requested and self.state != WAIT_FOR_BAT and self.state != INHIBITED:
            # element 4: stop and dump
            next_state = INHIBITED

        elif hold_requested and self.state != NOT_CHARGING:
            # element 5a: stop charging but keep the charge, a kick is coming
            next_state = NOT_CHARGING

        else:
            # no ANY STATE box applies, check the next function
            next_state = None

        return next_state

    def _next_state_from_current_state(self, now_ms, inputs):
        """switch (state): one branch per chart state. Only picks the next state."""
        constants = self.constants
        next_state = None

        # "time since last chg" on the chart, there is none before the first cycle
        first_cycle = self._last_chg_time is None
        time_since_last_chg = 0
        if not first_cycle:
            time_since_last_chg = utime.ticks_diff(now_ms, self._last_chg_time)

        # ---- end state
        if self.state == DISABLED:
            # one-way, only a reboot leaves it
            next_state = None

        # /* NEW ========================== */
        elif self.state in FAULT_STATES:
            # the reason was stored on entry
            next_state = DISABLED
        # /* END ========================== */

        # ---- battery start-up path (elements 2, 3)
        elif self.state == WAIT_FOR_BAT:
            if inputs.chg_ok == 1 and inputs.chg_stop_mode_ctrl == 0:
                next_state = STARTUP

        elif self.state == STARTUP:
            # no condition, the variables were reset on the way in
            next_state = NEW_CHARGE_FROM_BAT

        elif self.state == NEW_CHARGE_FROM_BAT:
            # "Wait for 2s" lets the battery settle
            if self.time_since_state_start(now_ms) >= constants.BATT_SETTLE_MS:
                next_state = CHARGE_TOGGLE_RESET_FROM_BAT

        # ---- mode-machine path (elements 5, 5a, 6)
        elif self.state == INHIBITED:
            if inputs.chg_ok == 1 and inputs.chg_stop_mode_ctrl == 0:
                next_state = NOT_CHARGING

        elif self.state == NOT_CHARGING:
            if inputs.chg_hold_mode_ctrl == 0:
                next_state = NEW_CHARGE

        elif self.state == NEW_CHARGE:
            # only a rising edge on CHARGE starts a cycle, so hold it low first
            if self.time_since_state_start(now_ms) >= constants.NEW_CHARGE_WAIT_MS:
                next_state = CHARGE_TOGGLE_RESET

        # ---- starting a cycle (elements 7, 8)
        elif self.state == CHARGE_TOGGLE_RESET or self.state == CHARGE_TOGGLE_RESET_FROM_BAT:
            # GUARD: 500 ms between cycles, but the first one can go straight away
            if first_cycle or time_since_last_chg >= constants.CHARGE_SPACING_MS:
                next_state = CHARGE_TOGGLE_WAIT

        elif self.state == CHARGE_TOGGLE_WAIT:
            # "wait for 50ms", then DONE must have gone high at some point
            charge_high_for_50ms = inputs.charge_pin == 1 and time_since_last_chg >= constants.CHARGE_START_CHECK_MS
            if charge_high_for_50ms and inputs.done_latched == 1:
                next_state = CHARGE_STARTED
            elif charge_high_for_50ms:
                # no edge: UVLO, thermal shutdown, or a broken CHARGE / DONE line
                next_state = FAULT_UVLO_THERMAL

        # ---- has it charged? (elements 9, 10)
        elif self.state == CHARGE_STARTED:
            if constants.SAFE_CHARGE:
                # bench test only: stop early at about 50 V
                if time_since_last_chg >= constants.SAFE_CHARGE_MS:
                    next_state = CHARGED_TO_50V
            elif time_since_last_chg >= constants.CHARGE_TIMEOUT_MS:
                # DONE low by 4500 ms means it reached the target
                if inputs.done_state == 0:
                    next_state = ASSUMING_CHARGED
                else:
                    next_state = FAULT_TOO_SLOW

        elif self.state == CHARGED_TO_50V:
            # "wait 5s" leaves time to measure the bank before it dumps
            if self.time_since_state_start(now_ms) >= constants.SAFE_CHARGE_WAIT_MS:
                next_state = SAFE_CHARGE_TEST_DONE

        # ---- 5 s top-off (element 11)
        elif self.state == ASSUMING_CHARGED:
            # the bank slowly drains, so top it off every 5 s
            if time_since_last_chg >= constants.TOPOFF_PERIOD_MS:
                next_state = CHARGE_TOGGLE

        elif self.state == CHARGE_TOGGLE:
            # only a rising edge on CHARGE starts a cycle, so hold it low first
            if self.time_since_state_start(now_ms) >= constants.CHARGE_TOGGLE_LOW_MS:
                next_state = CHARGE_TOGGLE_WAIT

        else:
            # every state has a branch above, so never used
            next_state = None

        return next_state

    # ==================================================================== output logic
    def _output_logic(self, inputs):
        """What happens once on entering a state. The pins come from PINS."""
        if self.state == STARTUP:
            # "reset vars": forget the last cycle, so the first one starts straight away
            self._last_chg_time = None

        elif self.state == ASSUMING_CHARGED:
            self.cycles += 1

        # /* NEW: each fault state stores its own reason */
        elif self.state == FAULT_OVERVOLTAGE:
            self.fault = P.F_OVERVOLT

        elif self.state == FAULT_UVLO_THERMAL:
            self.fault = P.F_CHG_UVLO_THERMAL

        elif self.state == FAULT_TOO_SLOW:
            self.fault = P.F_CHG_TOO_SLOW

        elif self.state == SAFE_CHARGE_TEST_DONE:
            self.fault = P.F_SAFE_CHARGE_TEST
        # /* END ========================== */

        elif self.state == DISABLED:
            # element 12: lock the mode machine too, and tell the Pi why
            self.chg_disable_chip_level = 1
            HV_tenths = int(inputs.HV_voltage * 10)
            self.events.append((P.EV_FAULT, self.fault, HV_tenths, 0))
