# /* CHANGED: moved out of state_machines/charge_sm.py */
# NEXT STATE LOGIC of the charge machine: which state comes next, and nothing else.
# What each state outputs is in charge_output_logic.py.
# /* END ========================== */

import utime
from state_machines.charge_sm.charge_sm import (
    WAIT_FOR_BAT, NEW_CHARGE_FROM_BAT, INHIBITED, NOT_CHARGING, NEW_CHARGE, CHARGE_TOGGLE_RESET, CHARGE_TOGGLE_WAIT,
    CHARGE_STARTED, CHARGED_TO_50V, ASSUMING_CHARGED, CHARGE_TOGGLE, DISABLED, FAULT_OVERVOLTAGE, FAULT_UVLO_THERMAL,
    FAULT_TOO_SLOW, SAFE_CHARGE_TEST_DONE, FAULT_NOT_GRANTED, FAULT_STATES)


class ChargeNextStateLogic:
    """
    Next state logic of the charge machine.

    Functions:
      1. _next_state_logic: the next state, or None to stay in this one
      2. _next_state_from_any_state: the ANY STATE boxes
      3. _next_state_from_current_state: switch (state), one branch per chart state
    """
    def _next_state_logic(self, now_ms, inputs):
        """Pick the next state, highest priority first. None means stay in this state."""
        next_state = self._next_state_from_any_state(inputs)
        if next_state is None:
            next_state = self._next_state_from_current_state(now_ms, inputs)

        return next_state

    # ==================================================================== next state: ANY STATE boxes
    def _next_state_from_any_state(self, inputs):
        """ANY STATE boxes, checked first because safety beats everything else."""
        stop_requested = inputs.chg_stop_mode_ctrl == 1
        hold_requested = inputs.battery_ok == 1 and not stop_requested and inputs.chg_hold_mode_ctrl == 1

        # default case: no state change, unless an arrow below is true
        next_state = None

        if self.state == DISABLED:
            # one-way, only a reboot leaves it
            next_state = None

        elif self.state in FAULT_STATES:
            # Code-only (Open 7): on its way to Disabled, even if the battery goes
            next_state = None

        elif self._overvolt_readings >= self.constants.OVERVOLT_SAMPLES:
            # overcharging the caps is the worst thing that can happen
            next_state = FAULT_OVERVOLTAGE

        elif inputs.battery_ok == 0 and self.state != WAIT_FOR_BAT:
            # battery gone
            next_state = WAIT_FOR_BAT

        elif stop_requested and self.state != WAIT_FOR_BAT and self.state != INHIBITED:
            # stop and dump
            next_state = INHIBITED

        elif hold_requested and self.state != NOT_CHARGING:
            # stop charging but keep the charge, a kick is coming
            next_state = NOT_CHARGING

        else:
            # no ANY STATE box applies, check the next function
            next_state = None

        return next_state

    # ==================================================================== next state: each state's own arrows
    def _next_state_from_current_state(self, now_ms, inputs):
        """switch (state): one branch per chart state. Only picks the next state."""
        constants = self.constants

        # default case: no state change, unless an arrow below is true
        next_state = None

        # /* CHANGED: no first_cycle, the GUARD always has a last chg */
        # "time since last chg" on the chart
        time_since_last_chg = utime.ticks_diff(now_ms, self._last_chg_time)
        # /* END ========================== */

        # ---- end state
        if self.state == DISABLED:
            # one-way, only a reboot leaves it
            next_state = None

        # ---- faults, each sends its event in its one pass
        elif self.state in FAULT_STATES:
            # next pass
            next_state = DISABLED

        # ---- battery start-up path
        elif self.state == WAIT_FOR_BAT:
            # /* CHANGED: went to Startup */
            if inputs.battery_ok == 1 and inputs.chg_stop_mode_ctrl == 0:
                next_state = NEW_CHARGE_FROM_BAT
            # /* END ========================== */

        elif self.state == NEW_CHARGE_FROM_BAT:
            # "Wait for 2s" before charging, a safety feature
            if self.time_since_state_start(now_ms) >= constants.BATT_SETTLE_MS:
                # /* CHANGED: went to Charge Toggle Reset from Bat, a copy */
                next_state = CHARGE_TOGGLE_RESET
                # /* END ========================== */

        # ---- mode-machine path
        elif self.state == INHIBITED:
            if inputs.battery_ok == 1 and inputs.chg_stop_mode_ctrl == 0:
                next_state = NOT_CHARGING

        elif self.state == NOT_CHARGING:
            if inputs.chg_hold_mode_ctrl == 0:
                next_state = NEW_CHARGE

        elif self.state == NEW_CHARGE:
            # only a rising edge on CHARGE starts a cycle, so hold it low first
            if self.time_since_state_start(now_ms) >= constants.NEW_CHARGE_WAIT_MS:
                next_state = CHARGE_TOGGLE_RESET

        # ---- starting a cycle
        elif self.state == CHARGE_TOGGLE_RESET:
            # /* CHANGED: the first cycle could go straight away (first_cycle) */
            # GUARD: 500 ms between cycles
            if time_since_last_chg >= constants.CHARGE_SPACING_MS:
                next_state = CHARGE_TOGGLE_WAIT
            # /* END ========================== */

        elif self.state == CHARGE_TOGGLE_WAIT:
            # /* CHANGED: charge_on from the power stage; the not-granted timeout is new */
            # "time since last chg >= 50 && charge_on == 1": counts from the real CHARGE edge
            charge_high_for_50ms = inputs.charge_on == 1 and time_since_last_chg >= constants.CHARGE_START_CHECK_MS

            # a request the power stage never grants means a stuck flag
            charge_never_granted = inputs.charge_on == 0 and \
                self.time_since_state_start(now_ms) >= constants.CHARGE_GRANT_TIMEOUT_MS

            if charge_high_for_50ms and inputs.done_latched == 1:
                next_state = CHARGE_STARTED
            elif charge_high_for_50ms and inputs.done_latched == 0:
                # no edge: UVLO, thermal shutdown, or a broken CHARGE / DONE line
                next_state = FAULT_UVLO_THERMAL
            elif charge_never_granted:
                next_state = FAULT_NOT_GRANTED
            # /* END ========================== */

        # ---- has it charged?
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

        # ---- 5 s top-off
        elif self.state == ASSUMING_CHARGED:
            # the bank slowly drains, so top it off every 5 s
            if time_since_last_chg >= constants.TOPOFF_PERIOD_MS:
                next_state = CHARGE_TOGGLE

        elif self.state == CHARGE_TOGGLE:
            # /* CHANGED: waited CHARGE_TOGGLE_LOW_MS (50 ms), not in the old firmware */
            # next pass: CHARGE low for one pass, the LT3750 needs 20 us
            next_state = CHARGE_TOGGLE_WAIT
            # /* END ========================== */

        else:
            # every state has a branch above, so never used
            next_state = None

        return next_state
