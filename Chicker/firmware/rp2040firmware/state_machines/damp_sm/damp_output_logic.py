# /* NEW ========================== */
# OUTPUT LOGIC of the damp machine: what each state outputs, and nothing else.
# Which state comes next is in damp_next_state_logic.py.

import utime
from comms import protocol as P
from hardware.kicker import (damp_duty, NO_KICKER_ACTION, ACT_FIRE_PW, ACT_START_PWM, ACT_RENEW_PWM, ACT_SET_DUTY,
                             ACT_STOP_PWM, ACT_ABORT)
from state_machines.damp_sm.damp_sm import (
    DE_ARM_DAMP, ABORT_DAMP, READY, WAIT_FOR_SPACING_AND_HV, CHARGE_HOLD, INITIAL_KICK, WAIT_FOR_SETTLE,
    START_DAMPING_PWM, WAIT, RENEW_DAMP, ARM_KICK, HV_DUTY_ADJUSTMENT, STOP_PWM, COIL_OFF_WAIT, RECHARGE_FOR_KICK,
    KICK_CHARGE_HOLD, KICK_WITH_PW_ASSIGNED, DAMP_DONE, ARM_EXPIRED)

# The driver runs the PWM this much longer than the damp timeout, so Wait's timeout ends a normal damp
PWM_EXTRA_SEGMENTS = 2


class DampOutputLogic:
    """
    Output logic of the damp machine.

    Functions:
      1. _output_logic: switch (state), every output, then the state's variables
      2. _damp_duration_us: how long the driver may run the PWM on its own
      3. _damp_done_event: EV_DAMP_DONE, sent by Stop PWM and Damp Done
    """
    def _output_logic(self, now_ms, inputs):
        """switch (state): every output, then the state's variables. armed is always written first."""
        constants = self.constants

        # ---- enable and disable
        if self.state == DE_ARM_DAMP:
            # armed first, or the beam interrupt could assign in between
            self.armed = 0
            self.damp_wants_chg_hold = 0
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

            # every damp starts from here
            self.kick_assigned = 0
            self.new_kick_request = 0
            self.kick_armed = 0
            self.new_damp_request = 0

        elif self.state == ABORT_DAMP:
            self.armed = 0
            self.damp_wants_chg_hold = 0

            # pin low now, cuts a pulse in flight and stops the PWM
            self.kicker_action = (ACT_ABORT,)
            self.event = None

        # ---- starting a damp
        elif self.state == READY:
            self.armed = 0
            self.damp_wants_chg_hold = 0
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == WAIT_FOR_SPACING_AND_HV:
            self.armed = 0
            self.damp_wants_chg_hold = 0
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

            # the damp is starting, so this DAMP isn't taken again as a renew
            self.new_damp_request = 0

        elif self.state == CHARGE_HOLD:
            self.armed = 0

            # CHARGE must be low before a pulse
            self.damp_wants_chg_hold = 1
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == INITIAL_KICK:
            self.armed = 0
            self.damp_wants_chg_hold = 1

            # throws the plunger out to meet the ball
            self.kicker_action = (ACT_FIRE_PW, self.damp_initial_kick_PW)
            self.event = None

        elif self.state == WAIT_FOR_SETTLE:
            self.armed = 0
            self.damp_wants_chg_hold = 1
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == START_DAMPING_PWM:
            # Code-only, not on the chart: start HV and time for the duty formula and EV_DAMP_DONE
            self._pwm_start_HV_voltage = inputs.HV_voltage
            self._pwm_start_time_ms = now_ms
            held_time_ms = 0

            # duty from the command, corrected for the bank voltage
            self.adjusted_duty, _ = damp_duty(constants, self.damp_duty_percent, self._pwm_start_HV_voltage,
                                              inputs.HV_voltage, held_time_ms)
            damp_duration_us = self._damp_duration_us()
            self.armed = 0
            self.damp_wants_chg_hold = 1
            self.kicker_action = (ACT_START_PWM, self.damp_freq, self.adjusted_duty, damp_duration_us)
            self.event = None

            # /* NEW ========================== */
            # the wait before the PWM must not use up the timeout
            self._damp_timer_start_ms = now_ms
            # /* END ========================== */

        # ---- the damp loop
        elif self.state == WAIT:
            # a kick asked for stays armed through the loop
            self.armed = self.kick_armed
            self.damp_wants_chg_hold = 1

            # the PWM keeps running
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == RENEW_DAMP:
            damp_duration_us = self._damp_duration_us()
            self.armed = self.kick_armed
            self.damp_wants_chg_hold = 1

            # no new Initial Kick, Renew Command already took the settings and restarted damp_timer
            self.kicker_action = (ACT_RENEW_PWM, damp_duration_us)
            self.event = None
            self.new_damp_request = 0

        elif self.state == ARM_KICK:
            # the beam may assign the kick from now
            self.armed = 1
            self.damp_wants_chg_hold = 1
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

            # latched until De-arm Damp, so it survives the duty updates and renews
            self.kick_armed = 1
            self.new_kick_request = 0

        elif self.state == HV_DUTY_ADJUSTMENT:
            held_time_ms = utime.ticks_diff(now_ms, self._pwm_start_time_ms)

            # the caps drain while damping, so the duty must rise
            self.adjusted_duty, _ = damp_duty(constants, self.damp_duty_percent, self._pwm_start_HV_voltage,
                                              inputs.HV_voltage, held_time_ms)
            self.armed = self.kick_armed
            self.damp_wants_chg_hold = 1

            # the driver uses it from the next 25 ms segment
            self.kicker_action = (ACT_SET_DUTY, self.adjusted_duty)
            self.event = None
            self._hv_adjust_timer_start_ms = now_ms

        # ---- the kick, the PWM always stops first
        elif self.state == STOP_PWM:
            self.armed = 1
            self.damp_wants_chg_hold = 1

            # the kick stays assigned
            self.kicker_action = (ACT_STOP_PWM,)
            self.event = self._damp_done_event(now_ms, inputs)

        elif self.state == COIL_OFF_WAIT:
            self.armed = 1
            self.damp_wants_chg_hold = 1
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == RECHARGE_FOR_KICK:
            self.armed = 1

            # releases the hold, so the charger tops the bank up to 100 V
            self.damp_wants_chg_hold = 0
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == KICK_CHARGE_HOLD:
            self.armed = 1

            # CHARGE must be low before a pulse
            self.damp_wants_chg_hold = 1
            self.kicker_action = NO_KICKER_ACTION
            self.event = None

        elif self.state == KICK_WITH_PW_ASSIGNED:
            # armed through the fire, De-arm Damp drops it
            self.armed = 1
            self.damp_wants_chg_hold = 1
            self.kicker_action = (ACT_FIRE_PW, self.kick_PW)

            # voltages are sent in tenths of a volt
            HV_tenths = int(inputs.HV_voltage * 10)
            self.event = (P.EV_KICK_FIRED, self.kick_PW, HV_tenths, 0)

        # ---- the damp ends
        elif self.state == DAMP_DONE:
            self.armed = 0
            self.damp_wants_chg_hold = 0
            self.kicker_action = (ACT_STOP_PWM,)
            self.event = self._damp_done_event(now_ms, inputs)

        elif self.state == ARM_EXPIRED:
            self.armed = 0
            self.damp_wants_chg_hold = 0
            self.kicker_action = NO_KICKER_ACTION

            # b = kick_armed: 1 = armed, no ball; 0 = asked, the damp ended inside the 100 ms
            self.event = (P.EV_ARM_EXPIRED, self.kick_PW, self.kick_armed, 0)

    # ==================================================================== used by two states each
    def _damp_duration_us(self):
        """How long the driver may run the PWM on its own (us). Start Damping PWM and Renew Damp."""
        extra_time_ms = PWM_EXTRA_SEGMENTS * self.constants.DAMP_SEGMENT_MS
        damp_duration_us = (self.damp_timeout_ms + extra_time_ms) * 1000
        return damp_duration_us

    def _damp_done_event(self, now_ms, inputs):
        """EV_DAMP_DONE: how long the PWM held, HV at its start and now. Stop PWM and Damp Done."""
        held_time_ms = utime.ticks_diff(now_ms, self._pwm_start_time_ms)

        # voltages are sent in tenths of a volt
        HV_start_tenths = int(self._pwm_start_HV_voltage * 10)
        HV_end_tenths = int(inputs.HV_voltage * 10)
        damp_done_event = (P.EV_DAMP_DONE, held_time_ms, HV_start_tenths, HV_end_tenths)
        return damp_done_event
# /* END ========================== */
