# /* CHANGED: was in mode_sm.py, kick_sm/ and damp_sm/ */
# OUTPUT LOGIC of the mode machine: what each state outputs, and nothing else.
# Which state comes next is in mode_next_state_logic.py.

import utime
from comms import protocol as P
from hardware.kicker import (damp_duty, NO_KICKER_ACTION, ACT_FIRE_PW, ACT_START_PWM, ACT_RENEW_PWM, ACT_SET_DUTY,
                             ACT_STOP_PWM)
from state_machines.mode_sm.mode_sm import (
    NOT_READY, IDLE_MODE, CHARGE_MODE,
    DE_ARM_KICK, KICK_READY, WAIT_FOR_SPACING, ARM_KICK, WAIT_FOR_KICK, KICK_CHARGE_HOLD, KICK_WITH_PW_ASSIGNED,
    TIMEOUT,
    DE_ARM_DAMP, DAMP_READY, WAIT_FOR_SPACING_AND_HV, DAMP_CHARGE_HOLD, INITIAL_KICK, WAIT_FOR_SETTLE,
    START_DAMPING_PWM, WAIT, RENEW_DAMP, HV_DUTY_ADJUSTMENT, STOP_PWM, COIL_OFF_WAIT, DAMP_DONE,
    ARM_EXPIRED)

# The driver runs the PWM this much longer than the damp timeout, so Wait's timeout ends a normal damp
PWM_EXTRA_SEGMENTS = 2

# stop_pwm() does nothing unless the PWM runs, so a kick pulse in flight finishes
STOP_PWM_ACTION = (ACT_STOP_PWM,)


class ModeOutputLogic:
    """
    Output logic of the mode machine.

    Functions:
      1. _output_logic: the chart's defaults, then switch (state), one branch per chart state
      2. _damp_duration_us: how long the driver may run the PWM on its own
      3. _damp_done_event: EV_DAMP_DONE, sent by Stop PWM and Damp Done
    """
    def _output_logic(self, now_ms, inputs):
        """Outputs are 0 / none unless the state says otherwise (chart note). armed is set by each state."""
        constants = self.constants

        # default case: every state starts with these, then changes its own
        self.chg_stop_mode_ctrl = 0
        self.chg_hold_mode_ctrl = 0
        self.kicker_action = NO_KICKER_ACTION
        self.event = None

        # ---------------------------------------------------------------- Mode sheet
        # Each stops the damping PWM, which replaces the old Aborts
        if self.state == NOT_READY:
            # how the supervisor's stop reaches Charge and the kicker
            self.armed = 0
            self.chg_stop_mode_ctrl = 1
            self.kicker_action = STOP_PWM_ACTION
            self.mode = None
            self.damp_active = 0

        elif self.state == IDLE_MODE:
            self.armed = 0
            self.chg_stop_mode_ctrl = 1
            self.kicker_action = STOP_PWM_ACTION
            self.mode = P.MODE_IDLE
            self.damp_active = 0

        elif self.state == CHARGE_MODE:
            self.armed = 0
            self.kicker_action = STOP_PWM_ACTION
            self.mode = P.MODE_CHARGE
            self.damp_active = 0

        # ---------------------------------------------------------------- Kick sheet
        # armed is always written first
        elif self.state == DE_ARM_KICK:
            # armed first, or the beam interrupt could assign in between
            self.armed = 0

            # new_kick_request is kept, so Kick Ready starts it
            self.kick_assigned = 0
            self.mode = P.MODE_AUTOKICK

        elif self.state == KICK_READY:
            self.armed = 0

        elif self.state == WAIT_FOR_SPACING:
            self.armed = 0

        elif self.state == ARM_KICK:
            # the beam may assign from now
            self.armed = 1

        elif self.state == WAIT_FOR_KICK:
            self.armed = 1

        elif self.state == KICK_CHARGE_HOLD:
            self.armed = 1

            # CHARGE must be low before a pulse
            self.chg_hold_mode_ctrl = 1

        elif self.state == KICK_WITH_PW_ASSIGNED:
            # armed through the fire, De-arm Kick drops it
            self.armed = 1
            self.chg_hold_mode_ctrl = 1
            self.kicker_action = (ACT_FIRE_PW, self.kick_PW)

            # one AUTOKICK = one kick, an AUTOKICK this pass was only a renew
            self.new_kick_request = 0

            # /* CHANGED: was EV_KICK_FIRED here, now sent once the bank has drained */
            # the pulse starts later this pass, so this HV is from before it
            self.hv_before_kick = inputs.HV_voltage
            self.kick_fired_pending = 1
            self.kick_fire_time_ms = now_ms
            # /* END ========================== */

        elif self.state == TIMEOUT:
            self.armed = 0

            # /* CHANGED: HV in b, armed moved to c */
            # c = 1: it was armed, no ball came
            HV_tenths = int(inputs.HV_voltage * 10)
            self.event = (P.EV_ARM_EXPIRED, self.kick_PW, HV_tenths, 1)
            # /* END ========================== */

            # a late ball must not be kicked
            self.new_kick_request = 0

        # ---------------------------------------------------------------- Damp sheet
        # armed is always written first
        # ---- starting a damp
        elif self.state == DE_ARM_DAMP:
            # armed first, or the beam interrupt could assign in between
            self.armed = 0

            # every damp starts clean; new_damp_request is the DAMP that brought it here
            self.kick_assigned = 0
            self.new_kick_request = 0
            self.mode = P.MODE_DAMP

        elif self.state == DAMP_READY:
            self.armed = 0

        elif self.state == WAIT_FOR_SPACING_AND_HV:
            self.armed = 0

            # the damp is starting, so this DAMP isn't taken again as a renew
            self.new_damp_request = 0

        elif self.state == DAMP_CHARGE_HOLD:
            self.armed = 0

            # CHARGE must be low before a pulse
            self.chg_hold_mode_ctrl = 1

        elif self.state == INITIAL_KICK:
            self.armed = 0
            self.chg_hold_mode_ctrl = 1

            # throws the plunger out to meet the ball
            self.kicker_action = (ACT_FIRE_PW, self.damp_initial_kick_PW)

            # the damp has started, so an AUTOKICK from here is a real kick
            self.damp_active = 1

            # /* NEW: EV_DAMP_DONE's start HV now includes the Initial Kick */
            # the pulse starts later this pass, so this HV is from before it
            self.hv_before_damp = inputs.HV_voltage
            # /* END ========================== */

        elif self.state == WAIT_FOR_SETTLE:
            self.armed = 0
            self.chg_hold_mode_ctrl = 1

        elif self.state == START_DAMPING_PWM:
            # /* CHANGED: EV_DAMP_DONE's HV now from hv_before_damp */
            # Code-only, not on the chart: start HV for the duty formula, start time for EV_DAMP_DONE
            # /* END ========================== */
            self._pwm_start_HV_voltage = inputs.HV_voltage
            self._pwm_start_time_ms = now_ms
            held_time_ms = 0

            # duty from the command, corrected for the bank voltage
            self.adjusted_duty, _ = damp_duty(constants, self.damp_duty_percent, self._pwm_start_HV_voltage,
                                              inputs.HV_voltage, held_time_ms)
            damp_duration_us = self._damp_duration_us()
            self.armed = 0
            self.chg_hold_mode_ctrl = 1
            self.kicker_action = (ACT_START_PWM, self.damp_freq, self.adjusted_duty, damp_duration_us)

            # the wait before the PWM must not use up the timeout
            self._damp_timer_start_ms = now_ms

        # ---- the damp loop
        elif self.state == WAIT:
            # the plunger is out, so the beam can't see the ball
            self.armed = 0

            # the PWM keeps running
            self.chg_hold_mode_ctrl = 1

        elif self.state == RENEW_DAMP:
            damp_duration_us = self._damp_duration_us()
            self.armed = 0
            self.chg_hold_mode_ctrl = 1

            # no new Initial Kick, Renew Command already took the settings and restarted damp_timer
            self.kicker_action = (ACT_RENEW_PWM, damp_duration_us)
            self.new_damp_request = 0

        elif self.state == HV_DUTY_ADJUSTMENT:
            held_time_ms = utime.ticks_diff(now_ms, self._pwm_start_time_ms)

            # the caps drain while damping, so the duty must rise
            self.adjusted_duty, _ = damp_duty(constants, self.damp_duty_percent, self._pwm_start_HV_voltage,
                                              inputs.HV_voltage, held_time_ms)
            self.armed = 0
            self.chg_hold_mode_ctrl = 1

            # the driver uses it from the next 25 ms segment
            self.kicker_action = (ACT_SET_DUTY, self.adjusted_duty)
            self._hv_adjust_timer_start_ms = now_ms

        # ---- the kick: stop the PWM, then the Kick sheet fires it
        elif self.state == STOP_PWM:
            # the plunger comes back first, Wait for Kick arms
            self.armed = 0
            self.chg_hold_mode_ctrl = 1
            self.kicker_action = STOP_PWM_ACTION
            self.event = self._damp_done_event(now_ms, inputs)

            # the damp is committed to the kick, so AUTOKICK repeats are renews from here
            self.mode = P.MODE_AUTOKICK
            self.damp_active = 0

        elif self.state == COIL_OFF_WAIT:
            self.armed = 0
            self.chg_hold_mode_ctrl = 1

        # ---- the damp ends
        elif self.state == DAMP_DONE:
            self.armed = 0
            self.kicker_action = STOP_PWM_ACTION
            self.event = self._damp_done_event(now_ms, inputs)
            self.damp_active = 0

        elif self.state == ARM_EXPIRED:
            self.armed = 0

            # /* CHANGED: HV in b, armed moved to c */
            # c = 0: asked inside the 100 ms blank, never armed (the Kick sheet's c = 1 is armed, no ball)
            HV_tenths = int(inputs.HV_voltage * 10)
            self.event = (P.EV_ARM_EXPIRED, self.kick_PW, HV_tenths, 0)
            # /* END ========================== */

        # /* NEW: Kick sheet's EVERY PASS box, after the state so a state's event goes first */
        # ---------------------------------------------------------------- EVERY PASS (any state, not a state)
        # the pulse has ended and the HV settled; the charger can't restart for NEW_CHARGE_WAIT_MS
        # kick_fire_time, not the driver's pulse time: that is still the last pulse in the fire pass
        kick_drain_time_ms = self.kick_PW // 1000 + constants.KICK_HV_SETTLE_MS
        time_since_kick_fire_ms = utime.ticks_diff(now_ms, self.kick_fire_time_ms)
        kick_drained = time_since_kick_fire_ms >= kick_drain_time_ms

        # a state's event this pass wins; the kick's waits a pass, kick_fired_pending keeps it
        if self.kick_fired_pending == 1 and kick_drained and self.event is None:
            self.kick_fired_pending = 0
            hv_after_kick = inputs.HV_voltage
            self.kick_fire_time_ms = 0

            # voltages are sent in tenths of a volt
            hv_before_kick_tenths = int(self.hv_before_kick * 10)
            hv_after_kick_tenths = int(hv_after_kick * 10)
            self.event = (P.EV_KICK_FIRED, self.kick_PW, hv_before_kick_tenths, hv_after_kick_tenths)
        # /* END ========================== */

    # ==================================================================== used by two states each
    def _damp_duration_us(self):
        """How long the driver may run the PWM on its own (us). Start Damping PWM and Renew Damp."""
        extra_time_ms = PWM_EXTRA_SEGMENTS * self.constants.DAMP_SEGMENT_MS
        damp_duration_us = (self.damp_timeout_ms + extra_time_ms) * 1000
        return damp_duration_us

    def _damp_done_event(self, now_ms, inputs):
        """EV_DAMP_DONE: how long the PWM held, HV before the Initial Kick and now. Stop PWM and Damp Done."""
        # /* CHANGED: HV from before the Initial Kick, was from the PWM start */
        held_time_ms = utime.ticks_diff(now_ms, self._pwm_start_time_ms)
        hv_after_damp = inputs.HV_voltage

        # voltages are sent in tenths of a volt
        hv_before_damp_tenths = int(self.hv_before_damp * 10)
        hv_after_damp_tenths = int(hv_after_damp * 10)
        damp_done_event = (P.EV_DAMP_DONE, held_time_ms, hv_before_damp_tenths, hv_after_damp_tenths)
        # /* END ========================== */
        return damp_done_event
# /* END ========================== */
