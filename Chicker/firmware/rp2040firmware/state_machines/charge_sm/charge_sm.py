# /* CHANGED: was one file, state_machines/charge_sm.py */
# Charge machine, chart page 5 (flowcharts/charge-sm.drawio, docs/archive/chart-checklists/5-charge.md).
# /* END ========================== */

from micropython import const
from state_machines.sm_base import StateMachine

# ---------------------------------------------------------------------------------------- states
# /* CHANGED: Startup and Charge Toggle Reset from Bat removed (page 5, 2026-12-13), renumbered */
WAIT_FOR_BAT = const(0)                  # "Wait for Bat" (start)
NEW_CHARGE_FROM_BAT = const(1)           # "New Charge from Bat" (wait 2 s after the battery appears)
INHIBITED = const(2)                     # "Inhibited": stop charging and dump the caps
NOT_CHARGING = const(3)                  # "Not Charging": stop charging, keep the caps charged
NEW_CHARGE = const(4)                    # "New Charge" (CHARGE low 50 ms)
CHARGE_TOGGLE_RESET = const(5)           # "Charge Toggle Reset" (waits at the 500 ms GUARD)
CHARGE_TOGGLE_WAIT = const(6)            # "Charge Toggle Wait": CHARGE high, did the charger start?
CHARGE_STARTED = const(7)                # "Charge Started": charging, wait for the 4500 ms check
CHARGED_TO_50V = const(8)                # "Charged to ~50V" (safe_chg bench test only)
ASSUMING_CHARGED = const(9)              # "Assuming Charged": cycle verified, wait for the 5 s top-off
CHARGE_TOGGLE = const(10)                # "Charge Toggle": CHARGE low for one pass, then a new cycle
DISABLED = const(11)                     # "Disabled" (one-way)
FAULT_OVERVOLTAGE = const(12)            # "overvoltage fault" (one pass)
FAULT_UVLO_THERMAL = const(13)           # "UVLO/thermal fault" (one pass)
FAULT_TOO_SLOW = const(14)               # "Too slow to charge fault" (one pass)
SAFE_CHARGE_TEST_DONE = const(15)        # "Safe Charge Test Done": bench test finished, not a fault (one pass)
# /* NEW: the power stage never granted CHARGE */
FAULT_NOT_GRANTED = const(16)            # "Charge not granted fault" (one pass)
# /* END ========================== */

# FaultNotGranted added 2026-12-16
NAMES = ("WaitForBat", "NewChargeFromBat", "Inhibited", "NotCharging", "NewCharge", "ChargeToggleReset",
         "ChargeToggleWait", "ChargeStarted", "ChargedTo50V", "AssumingCharged", "ChargeToggle", "Disabled",
         "FaultOvervoltage", "FaultUVLOThermal", "FaultTooSlow", "SafeChargeTestDone", "FaultNotGranted")
# /* END ========================== */

# /* CHANGED: FAULT_NOT_GRANTED added */
# Code-only, page 5 Open 7: nothing may pull the machine out of these, or a fault would not end in Disabled
FAULT_STATES = (FAULT_OVERVOLTAGE, FAULT_UVLO_THERMAL, FAULT_TOO_SLOW, SAFE_CHARGE_TEST_DONE, FAULT_NOT_GRANTED)
# /* END ========================== */


class ChargeInputs:
    """Everything the charge machine reads, filled by loop.py every loop pass."""
    # /* CHANGED: chg_ok renamed battery_ok, as on the chart */
    __slots__ = ("battery_ok", "chg_stop_mode_ctrl", "chg_hold_mode_ctrl", "done_state", "done_latched",
                 "charge_on", "HV_voltage")

    def __init__(self):
        # battery monitor: 1 = 14.4-17.0 V, debounced
        self.battery_ok = 0
        # /* END ========================== */

        # mode machine: 1 = stop charging AND dump the caps
        self.chg_stop_mode_ctrl = 1

        # mode machine: 1 = stop charging, keep the caps
        self.chg_hold_mode_ctrl = 0

        # LT3750 DONE pin: 1 = charging
        self.done_state = 0

        # "done == 1, latched": DONE went high since CHARGE last went high
        self.done_latched = 0

        # /* CHANGED: was charge_pin, the chart's name */
        # 1 = the power stage has granted CHARGE high
        self.charge_on = 0
        # /* END ========================== */

        # only for the overvoltage ANY STATE box
        self.HV_voltage = 0.0


# Imported after the states on purpose: the two logic files read the states from this file
from state_machines.charge_sm.charge_next_state_logic import ChargeNextStateLogic
from state_machines.charge_sm.charge_output_logic import ChargeOutputLogic


class ChargeSM(StateMachine, ChargeNextStateLogic, ChargeOutputLogic):
    """
    Charge state machine: decides when the charger runs and when the caps are dumped.

    Functions:
      1. update_state: once per main loop pass, picks the next state and sets the outputs
    """
    def __init__(self, constants, now_ms):
        self.constants = constants
        StateMachine.__init__(self, NAMES, WAIT_FOR_BAT, now_ms)

        # Outputs, Wait for Bat's values: requests, the power stage drives the pins
        self.charge_req = False
        self.discharge_req = True

        # /* CHANGED: was chg_disable_chip_level, fault and cycles, and an events list */
        # to the supervisor: 1 = Disabled, ready drops
        self.charger_disabled = 0

        # EV_FAULT / EV_SAFE_CHG_DONE for CAN Send, None otherwise
        self.event = None
        # /* END ========================== */

        # What the arrows depend on
        # /* CHANGED: was None until the first cycle (first_cycle), removed with Startup */
        # "time since last chg" counts from here; boot counts, the 2 s battery wait outlasts the 500 ms GUARD
        self._last_chg_time = now_ms
        # /* END ========================== */

        # /* CHANGED: was _prev_charge_pin */
        self._prev_charge_on = 0               # charge_on on the previous pass
        # /* END ========================== */
        self._overvolt_readings = 0            # readings in a row at or above OVERVOLT_V

    # ==================================================================== called by loop.py
    def update_state(self, now_ms, inputs):
        """
        Runs once per main loop pass.
        Picks the next state from the inputs, then sets the outputs. One arrow at most per pass.
        """
        # 1. "time since last chg" starts when the CHARGE pin really goes high.
        #    The power stage can hold it back (dead time, kicker busy).
        # /* CHANGED: charge_pin renamed charge_on */
        if inputs.charge_on == 1 and self._prev_charge_on == 0:
            self._last_chg_time = now_ms

        self._prev_charge_on = inputs.charge_on
        # /* END ========================== */

        # Count readings in a row, one noisy reading is not an overvoltage
        if inputs.HV_voltage >= self.constants.OVERVOLT_V:
            self._overvolt_readings += 1
        else:
            self._overvolt_readings = 0

        # 2. Next state logic
        next_state = self._next_state_logic(now_ms, inputs)

        # 3. Change state
        if next_state is not None:
            self._change_state(next_state, now_ms)

        # /* CHANGED: was on entry only, plus the PINS table */
        # 4. Output logic, every pass: outputs hold for the whole state
        self._output_logic(inputs)
        # /* END ========================== */
