# NEXT STATE LOGIC of the mode machine: which state comes next, and nothing else.
# What each state does is in mode_output_logic.py.

import utime
from comms import protocol as P
from state_machines.mode_sm.mode_states import (
    WAIT_FOR_BAT, START_BKBM, HEARTBEAT_LOST, SHELL_OFF, SET_IDLE_MODE, WAIT_FOR_MESSAGE, LOCKED, SET_CHARGE_MODE,
    ENABLE_CHARGING, SET_AUTOKICK_MODE, AUTOKICK_ENABLE_CHARGING, ARM_KICK, WAIT_FOR_KICK, RENEW_KICK, KICK_TIMED_OUT,
    CHARGE_HOLD, KICK_WITH_PW_ASSIGNED, SET_DAMP_MODE, DAMP_ENABLE_CHARGING, DAMP_CHARGE_HOLD, INITIAL_KICK,
    START_DAMPING_PWM, DAMP_WAIT, HV_ADJUSTMENT, SET_DUTY, RENEW_DAMP, ARM_KICK_IN_DAMP, DAMP_DONE, DAMP_STOP_PWM,
    RECHARGE_FOR_KICK, ON_KICK_PATH, NOT_ACCEPTING_COMMANDS)


class ModeNextStateLogic:
    """
    Next state logic of the mode machine.

    Functions:
      1. _next_state_logic: the next state, or None to stay in this one
      2. _next_state_from_any_state: the ANY STATE boxes
      3. _next_state_from_command: "Command Received"
      4. _next_state_from_current_state: switch (state), one branch per chart state
    """
    def _next_state_logic(self, now_ms, inputs):
        """Pick the next state, highest priority first. None means stay in this state."""
        next_state = self._next_state_from_any_state(inputs)
        if next_state is None:
            next_state = self._next_state_from_command(inputs)
        if next_state is None:
            next_state = self._next_state_from_current_state(now_ms, inputs)
        return next_state

    # ==================================================================== next state: ANY STATE boxes
    def _next_state_from_any_state(self, inputs):
        """ANY STATE boxes, checked first because safety beats everything else."""
        not_started = self.state in (WAIT_FOR_BAT, START_BKBM, HEARTBEAT_LOST, SHELL_OFF)
        next_state = None

        if self.state == LOCKED:
            # end state, only a reboot leaves it
            next_state = None

        elif inputs.chg_disable_chip_level == 1:
            # element 5: the charger is faulty, this board can't play
            next_state = LOCKED

        elif inputs.chg_ok == 0 and self.state != WAIT_FOR_BAT:
            # element 1: battery gone
            next_state = WAIT_FOR_BAT

        # /* NEW ========================== */
        elif inputs.shell_off == 1 and self.state != WAIT_FOR_BAT and self.state != SHELL_OFF:
            # someone could touch the caps
            next_state = SHELL_OFF
        # /* END ========================== */

        elif not inputs.heartbeat_ok and not not_started:
            # element 4: no frame from the Pi for 5 s
            # /* CHANGED: used to go straight to START_BKBM */
            next_state = HEARTBEAT_LOST
            # /* END ========================== */

        else:
            # no ANY STATE box applies, check the next function
            next_state = None

        return next_state

    # ==================================================================== next state: Command Received (element 7)
    def _next_state_from_command(self, inputs):
        """Where each good command from the Pi goes, from any ready state."""
        command = inputs.command
        next_state = None

        # /* CHANGED: the new kick states count too, see ON_KICK_PATH */
        kick_armed = self.armed == 1 and self.state in ON_KICK_PATH
        # /* END ========================== */

        if command is None or self.state in NOT_ACCEPTING_COMMANDS:
            # nothing to act on
            next_state = None

        # /* CHANGED: every command now goes to its own "Set ... Mode", "Renew ..." or "Arm ..." state */
        elif command.mode == P.MODE_IDLE:
            next_state = SET_IDLE_MODE

        elif command.mode == P.MODE_CHG:
            next_state = SET_CHARGE_MODE

        elif command.mode == P.MODE_AUTOKICK:
            if inputs.pwm_running:
                # element 18: keep holding the ball until it breaks the beam
                next_state = ARM_KICK_IN_DAMP
            elif kick_armed:
                # element 23: the Pi is still asking, so stay armed
                next_state = RENEW_KICK
            else:
                next_state = SET_AUTOKICK_MODE

        elif command.mode == P.MODE_DAMP:
            if inputs.pwm_running:
                # element 17: already damping, no second Initial Kick
                next_state = RENEW_DAMP
            else:
                next_state = SET_DAMP_MODE
        # /* END ========================== */

        else:
            # not a mode we know, so ignore it
            next_state = None

        # Act on each command exactly once
        if next_state is not None:
            self._command = command
            inputs.command = None

        return next_state

    # ==================================================================== next state: each state's own arrows
    def _next_state_from_current_state(self, now_ms, inputs):
        """switch (state): one branch per chart state. Only picks the next state."""
        constants = self.constants
        next_state = None

        # In the chart's order. States with no condition did their job on entry
        # ---- start-up (elements 2-4, 6)
        if self.state == WAIT_FOR_BAT:
            if inputs.chg_ok == 1:
                next_state = START_BKBM

        elif self.state == START_BKBM:
            # the first heartbeat means the Pi is alive
            if inputs.heartbeat_ok:
                # /* CHANGED: used to go straight to WAIT_FOR_MESSAGE */
                next_state = SET_IDLE_MODE
                # /* END ========================== */

        # /* NEW ========================== */
        elif self.state == HEARTBEAT_LOST:
            next_state = START_BKBM

        elif self.state == SHELL_OFF:
            # back on, wait for the Pi like after a boot
            if inputs.shell_off == 0:
                next_state = START_BKBM

        elif self.state == SET_IDLE_MODE:
            next_state = WAIT_FOR_MESSAGE
        # /* END ========================== */

        elif self.state == WAIT_FOR_MESSAGE:
            # only leaves on a command or an ANY STATE box
            next_state = None

        # ---- CHG (element 8)
        # /* NEW ========================== */
        elif self.state == SET_CHARGE_MODE:
            next_state = ENABLE_CHARGING

        elif self.state == ENABLE_CHARGING:
            next_state = WAIT_FOR_MESSAGE
        # /* END ========================== */

        # ---- AUTOKICK (elements 9-12, 21, 23)
        # /* NEW ========================== */
        elif self.state == SET_AUTOKICK_MODE:
            next_state = AUTOKICK_ENABLE_CHARGING
        # /* END ========================== */

        elif self.state == AUTOKICK_ENABLE_CHARGING:
            # two pulses too close together add up to one oversized kick
            if self._kick_spacing_ok(now_ms):
                # /* CHANGED: used to go straight to WAIT_FOR_KICK */
                next_state = ARM_KICK
                # /* END ========================== */

        # /* NEW ========================== */
        elif self.state == ARM_KICK:
            next_state = WAIT_FOR_KICK
        # /* END ========================== */

        elif self.state == WAIT_FOR_KICK:
            time_since_autokick = utime.ticks_diff(now_ms, self._autokick_time)
            kick_timed_out = time_since_autokick >= constants.KICK_ARM_TIMEOUT_MS

            if inputs.HV_voltage >= constants.KICK_MIN_HV and self.kick_assigned == 1:
                next_state = CHARGE_HOLD
            elif self.armed == 1 and self.kick_assigned == 0 and kick_timed_out:
                # element 21: no ball came and the Pi stopped asking
                # /* CHANGED: used to go straight to WAIT_FOR_MESSAGE */
                next_state = KICK_TIMED_OUT
                # /* END ========================== */

        # /* NEW ========================== */
        elif self.state == RENEW_KICK:
            next_state = WAIT_FOR_KICK

        elif self.state == KICK_TIMED_OUT:
            next_state = WAIT_FOR_MESSAGE
        # /* END ========================== */

        elif self.state == CHARGE_HOLD:
            # never kick while the charger is running
            if self._kick_guard_ok(inputs):
                # /* CHANGED: used to go straight to WAIT_FOR_MESSAGE */
                next_state = KICK_WITH_PW_ASSIGNED
                # /* END ========================== */

        # /* NEW ========================== */
        elif self.state == KICK_WITH_PW_ASSIGNED:
            # recharge, so the next kick is ready
            next_state = ENABLE_CHARGING
        # /* END ========================== */

        # ---- DAMP (elements 14-20)
        # /* NEW ========================== */
        elif self.state == SET_DAMP_MODE:
            next_state = DAMP_ENABLE_CHARGING
        # /* END ========================== */

        elif self.state == DAMP_ENABLE_CHARGING:
            # the hold needs a nearly full bank to last
            # /* CHANGED: was DAMP_START_V */
            if self._kick_spacing_ok(now_ms) and inputs.HV_voltage >= constants.DAMP_MIN_HV:
                next_state = DAMP_CHARGE_HOLD
            # /* END ========================== */

        elif self.state == DAMP_CHARGE_HOLD:
            # never kick while the charger is running
            if self._kick_guard_ok(inputs):
                next_state = INITIAL_KICK

        elif self.state == INITIAL_KICK:
            # "wait for 5 x PW = 4ms", the pulse must also be finished before the PWM starts
            time_since_initial_kick_us = utime.ticks_diff(inputs.now_us, self._initial_kick_time_us)
            # /* CHANGED: timers already cover it, as the chart */
            if time_since_initial_kick_us >= constants.DAMP_SETTLE_US:
            # /* END ========================== */
                # /* CHANGED: used to go straight to DAMP_WAIT */
                next_state = START_DAMPING_PWM
                # /* END ========================== */

        # /* NEW ========================== */
        elif self.state == START_DAMPING_PWM:
            next_state = DAMP_WAIT
        # /* END ========================== */

        elif self.state == DAMP_WAIT:
            # /* CHANGED: done only, as the chart and old code */
            charger_off = inputs.done_state == 0
            # /* END ========================== */
            time_since_last_damp = utime.ticks_diff(now_ms, self._last_damp_time)
            time_since_initial_kick = utime.ticks_diff(now_ms, self._initial_kick_time_ms)
            time_since_hv_adjustment = utime.ticks_diff(now_ms, self._prev_adjust_time)
            damp_timed_out = time_since_last_damp >= self._damp_timeout_ms
            max_hold_reached = time_since_initial_kick >= constants.DAMP_MAX_TOTAL_MS

            # kick goes before the timeout, the ball is already there
            if self.kick_assigned == 1 and inputs.HV_voltage >= constants.KICK_MIN_HV and charger_off:
                # /* CHANGED: used to go straight to WAIT_FOR_MESSAGE */
                next_state = KICK_WITH_PW_ASSIGNED
                # /* END ========================== */
            elif self.kick_assigned == 1 and inputs.HV_voltage < constants.KICK_MIN_HV:
                # element 20: too little charge left to kick, recharge first
                next_state = DAMP_STOP_PWM
            elif damp_timed_out or max_hold_reached:
                # /* CHANGED: used to go straight to WAIT_FOR_MESSAGE */
                next_state = DAMP_DONE
                # /* END ========================== */
            # /* NEW ========================== */
            elif time_since_hv_adjustment >= constants.DAMP_ADJUST_PERIOD_MS:
                next_state = HV_ADJUSTMENT
            # /* END ========================== */

        # /* NEW ========================== */
        elif self.state == HV_ADJUSTMENT:
            next_state = SET_DUTY

        elif self.state == SET_DUTY:
            next_state = DAMP_WAIT

        elif self.state == RENEW_DAMP:
            next_state = DAMP_WAIT

        elif self.state == ARM_KICK_IN_DAMP:
            next_state = DAMP_WAIT

        elif self.state == DAMP_DONE:
            # recharge, so the next kick is ready
            next_state = ENABLE_CHARGING
        # /* END ========================== */

        elif self.state == DAMP_STOP_PWM:
            # "wait 50ms" lets the solenoid current die down before charging
            if self.time_since_state_start(now_ms) >= constants.DAMP_LOW_HV_STOP_WAIT_MS:
                # /* CHANGED: used to go straight to WAIT_FOR_KICK */
                next_state = RECHARGE_FOR_KICK
                # /* END ========================== */

        # /* NEW ========================== */
        elif self.state == RECHARGE_FOR_KICK:
            next_state = WAIT_FOR_KICK
        # /* END ========================== */

        else:
            # LOCKED, only a reboot leaves it
            next_state = None

        return next_state

    # ==================================================================== guards used by two states
    def _kick_spacing_ok(self, now_ms):
        """"last kick >= 500ms" on the chart. The Initial Kick counts as a kick too."""
        if self._prev_kick_time is None:
            kick_spacing_ok = True
        else:
            time_since_last_kick = utime.ticks_diff(now_ms, self._prev_kick_time)
            kick_spacing_ok = time_since_last_kick >= self.constants.KICK_MIN_INTERVAL_MS
        return kick_spacing_ok

    def _kick_guard_ok(self, inputs):
        """Arrow into the GUARD: done == 0 (charger not running)."""
        # /* CHANGED: done only, as the chart and old code */
        charger_off = inputs.done_state == 0
        # /* END ========================== */
        # /* CHANGED: timers already cover it, as the chart */
        kick_guard_ok = charger_off
        # /* END ========================== */
        return kick_guard_ok
