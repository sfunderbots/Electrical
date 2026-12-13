# OUTPUT LOGIC of the mode machine: what each state does, and nothing else.
# Which state comes next is in mode_next_state_logic.py.

import utime
from comms import protocol as P
from hardware.kicker import damp_duty
from state_machines.mode_sm.mode_states import (
    WAIT_FOR_BAT, START_BKBM, HEARTBEAT_LOST, SHELL_OFF, SET_IDLE_MODE, WAIT_FOR_MESSAGE, LOCKED, SET_CHARGE_MODE,
    ENABLE_CHARGING, SET_AUTOKICK_MODE, AUTOKICK_ENABLE_CHARGING, ARM_KICK, WAIT_FOR_KICK, RENEW_KICK, KICK_TIMED_OUT,
    CHARGE_HOLD, KICK_WITH_PW_ASSIGNED, SET_DAMP_MODE, DAMP_ENABLE_CHARGING, DAMP_CHARGE_HOLD, INITIAL_KICK,
    START_DAMPING_PWM, DAMP_WAIT, HV_ADJUSTMENT, SET_DUTY, RENEW_DAMP, ARM_KICK_IN_DAMP, DAMP_DONE, DAMP_STOP_PWM,
    RECHARGE_FOR_KICK, ACT_ABORT, ACT_STOP_PWM, ACT_FIRE, ACT_FIRE_REPLACING_PWM, ACT_PWM_START, ACT_PWM_RENEW,
    ACT_PWM_DUTY)

# The kicker may run the PWM this much longer than the damp timeout
PWM_EXTRA_SEGMENTS = 2


class ModeOutputLogic:
    """
    Output logic of the mode machine.

    Functions:
      1. _output_logic: switch (state), what each state does
      2. the small actions it is built from, named after the boxes on the chart
      3. _report_...: messages for the Pi
    """
    # /* CHANGED: this whole function is a switch on the state now, it used to be a switch on the arrow name */
    def _output_logic(self, now_ms, inputs):
        """switch (state): what each state does, once on entry. The state alone decides."""
        command = self._command

        # In the chart's order, same as mode_next_state_logic.py
        # ---- start-up
        if self.state == WAIT_FOR_BAT:
            # abort even cuts a kick already in flight
            self.actions.append((ACT_ABORT,))
            self._de_arm_kick()
            self._disable_charging_and_discharge()

        elif self.state == START_BKBM:
            # nothing to do on entry, outputs keep their values
            pass

        # /* NEW ========================== */
        elif self.state == HEARTBEAT_LOST:
            # element 4: nobody is in control, so make the board safe and tell the Pi
            self._disable_charging_and_discharge()
            self._de_arm_kick()
            self._stop_damp_pwm()
            # /* CHANGED: was EV_COMMS_LOST */
            self.events.append((P.EV_HEARTBEAT_LOST, 0, 0, 0))
            # /* END ========================== */

        elif self.state == SHELL_OFF:
            # abort even cuts a kick already in flight
            self.actions.append((ACT_ABORT,))
            self._de_arm_kick()
            self._disable_charging_and_discharge()

        elif self.state == SET_IDLE_MODE:
            # "Set Idle Mode (chg inhibited, discharging)", nothing charges until the Pi asks
            self._de_arm_kick()
            self._stop_damp_pwm()
            self._disable_charging_and_discharge()
            self.mode = P.MODE_IDLE
        # /* END ========================== */

        elif self.state == WAIT_FOR_MESSAGE:
            # nothing to do on entry, outputs keep their values
            pass

        elif self.state == LOCKED:
            # The charge machine already stopped, dumped and told the Pi why.
            # Only the kicker is left, or a running damp keeps going.
            self.actions.append((ACT_ABORT,))
            self._de_arm_kick()

        # ---- CHG
        # /* NEW ========================== */
        elif self.state == SET_CHARGE_MODE:
            # also the Pi's "don't kick" command
            self._de_arm_kick()
            self._stop_damp_pwm()
            self.mode = P.MODE_CHG

        elif self.state == ENABLE_CHARGING:
            # only turns charging on, a kick waiting for the recharge stays assigned (element 20)
            self._enable_charging()
        # /* END ========================== */

        # ---- AUTOKICK
        # /* NEW ========================== */
        elif self.state == SET_AUTOKICK_MODE:
            # element 21: the kick timeout counts from the command
            self._de_arm_kick()
            self._autokick_time = now_ms
            # /* CHANGED: capped, not rejected, so it still fires */
            self.kick_pulse_width_us = self._capped(command.width_us, self.constants.KICK_MIN_US, self.constants.KICK_MAX_US)
            # /* END ========================== */
            self.mode = P.MODE_AUTOKICK
        # /* END ========================== */

        elif self.state == AUTOKICK_ENABLE_CHARGING:
            # charging on while waiting for "last kick >= 500ms"
            self._enable_charging()

        # /* NEW ========================== */
        elif self.state == ARM_KICK:
            # the break-beam may now assign the kick
            self.armed = 1
        # /* END ========================== */

        elif self.state == WAIT_FOR_KICK:
            # nothing to do on entry, outputs keep their values
            pass

        # /* NEW ========================== */
        elif self.state == RENEW_KICK:
            # element 23: "Renew kick timeout with new PW", charging untouched
            self._autokick_time = now_ms
            # /* CHANGED: capped, not rejected, so it still fires */
            self.kick_pulse_width_us = self._capped(command.width_us, self.constants.KICK_MIN_US, self.constants.KICK_MAX_US)
            # /* END ========================== */

        elif self.state == KICK_TIMED_OUT:
            # element 21: tell the Pi, a late ball must not be kicked
            self.events.append((P.EV_ARM_EXPIRED, self.kick_pulse_width_us, 0, 0))
            self._de_arm_kick()
            self.mode = P.MODE_CHG
        # /* END ========================== */

        elif self.state == CHARGE_HOLD:
            # stop charging but keep the caps charged, CHARGE must be low before a pulse
            self.chg_hold_mode_ctrl = 1

        # /* NEW ========================== */
        elif self.state == KICK_WITH_PW_ASSIGNED:
            # element 19: during a damp the PWM stops and the kick fires in one PIO step, so the ball is held until then
            self._send_kick_pulse(now_ms, ACT_FIRE_REPLACING_PWM, self.kick_pulse_width_us)
            self._report_kick_fired(inputs)
            if inputs.pwm_running:
                # this kick also ended the damp
                self._report_damp_done(now_ms, inputs)
            # one kick per AUTOKICK
            self._de_arm_kick()
        # /* END ========================== */

        # ---- DAMP
        # /* NEW ========================== */
        elif self.state == SET_DAMP_MODE:
            # settings are kept, the PWM only starts after the Initial Kick
            self._de_arm_kick()
            # /* CHANGED: capped, not rejected, so the damp still runs */
            constants = self.constants
            self._damp_freq = self._capped(command.freq_hz, constants.DAMP_FREQ_MIN, constants.DAMP_FREQ_MAX)
            self._damp_duty_percent = self._capped(command.duty, constants.DAMP_DUTY_MIN, constants.DAMP_DUTY_MAX)
            self._damp_timeout_ms = self._capped(command.hold_ms, 0, constants.DAMP_HOLD_MS_MAX)
            self._damp_initial_kick_us = self._capped(command.init_kick_us, constants.KICK_MIN_US, constants.KICK_MAX_US)
            # /* END ========================== */
            self.mode = P.MODE_DAMP
        # /* END ========================== */

        elif self.state == DAMP_ENABLE_CHARGING:
            # charging on while waiting for "last kick >= 500ms"
            self._enable_charging()

        elif self.state == DAMP_CHARGE_HOLD:
            # stop charging but keep the caps charged, CHARGE must be low before a pulse
            self.chg_hold_mode_ctrl = 1

        elif self.state == INITIAL_KICK:
            # throws the plunger out to meet the ball
            self._send_kick_pulse(now_ms, ACT_FIRE, self._damp_initial_kick_us)
            self._initial_kick_time_ms = now_ms
            self._initial_kick_time_us = inputs.now_us

        # /* NEW ========================== */
        elif self.state == START_DAMPING_PWM:
            # duty from the command, corrected for the bank voltage
            self._last_damp_time = now_ms
            self._prev_adjust_time = now_ms
            self._damp_start_HV_voltage = inputs.HV_voltage
            held_time_ms = 0
            self.adjusted_duty, _ = damp_duty(self.constants, self._damp_duty_percent, self._damp_start_HV_voltage,
                                              inputs.HV_voltage, held_time_ms)
            damp_duration_us = self._damp_duration_us()
            self.actions.append((ACT_PWM_START, self._damp_freq, self.adjusted_duty, damp_duration_us))
        # /* END ========================== */

        elif self.state == DAMP_WAIT:
            # nothing to do on entry, outputs keep their values
            pass

        # /* NEW ========================== */
        elif self.state == HV_ADJUSTMENT:
            # the caps drain while damping, so the duty must rise
            self._prev_adjust_time = now_ms
            held_time_ms = utime.ticks_diff(now_ms, self._initial_kick_time_ms)
            self.adjusted_duty, _ = damp_duty(self.constants, self._damp_duty_percent, self._damp_start_HV_voltage,
                                              inputs.HV_voltage, held_time_ms)

        elif self.state == SET_DUTY:
            # the kicker uses it from the next PWM segment
            self.actions.append((ACT_PWM_DUTY, self.adjusted_duty))

        elif self.state == RENEW_DAMP:
            # element 17: only the timeout restarts, a queued kick stays armed
            self._last_damp_time = now_ms
            damp_duration_us = self._damp_duration_us()
            self.actions.append((ACT_PWM_RENEW, damp_duration_us))

        elif self.state == ARM_KICK_IN_DAMP:
            # element 18: no kick timeout here, the damp's own timeout ends it
            # CAUTION (note DMP-5): the held-out plunger may block the beam
            # armed last, the break-beam interrupt can assign right after it
            # /* CHANGED: capped, not rejected, so it still fires */
            self.kick_pulse_width_us = self._capped(command.width_us, self.constants.KICK_MIN_US, self.constants.KICK_MAX_US)
            # /* END ========================== */
            self.kick_assigned = 0
            self.armed = 1

        elif self.state == DAMP_DONE:
            # an unused kick ends with the damp
            self._report_damp_done(now_ms, inputs)
            self._de_arm_kick()
            self._stop_damp_pwm()
        # /* END ========================== */

        elif self.state == DAMP_STOP_PWM:
            # element 20: the kick stays assigned and fires after the recharge
            self._stop_damp_pwm()
            self._report_damp_done(now_ms, inputs)

        # /* NEW ========================== */
        elif self.state == RECHARGE_FOR_KICK:
            # only turns charging on, a kick waiting for the recharge stays assigned (element 20)
            self._enable_charging()
        # /* END ========================== */
    # /* END of _output_logic */

    # ==================================================================== the chart's action boxes
    def _de_arm_kick(self):
        """"De-arm kick": a ball in the beam does nothing now."""
        # armed first, or the break-beam interrupt could assign in between
        self.armed = 0
        self.kick_assigned = 0

    def _enable_charging(self):
        """"Enable Charging": the charge machine runs on its own from here."""
        self.chg_stop_mode_ctrl = 0
        self.chg_hold_mode_ctrl = 0

    def _disable_charging_and_discharge(self):
        """"Disable Charging, discharge": stop charging and dump the caps."""
        self.chg_stop_mode_ctrl = 1
        self.chg_hold_mode_ctrl = 0

    # /* NEW ========================== */
    def _capped(self, value, lowest, highest):
        """Cap, don't reject: an out-of-range kick or damp still runs."""
        capped_value = value
        if value > highest:
            capped_value = highest
        elif value < lowest:
            capped_value = lowest
        return capped_value
    # /* END ========================== */

    def _send_kick_pulse(self, now_ms, kick_action, pulse_width_us):
        """Ask app.py for one pulse, and restart the spacing to the next one."""
        self.actions.append((kick_action, pulse_width_us))
        self._prev_kick_time = now_ms

    def _stop_damp_pwm(self):
        """"Stop PWM"."""
        self.actions.append((ACT_STOP_PWM,))

    def _damp_duration_us(self):
        """How long the kicker may run the PWM on its own (us)."""
        # A bit longer than the timeout, so this machine ends a normal damp and not the driver.
        # The driver still caps it at DAMP_MAX_TOTAL_MS.
        extra_time_ms = PWM_EXTRA_SEGMENTS * self.constants.DAMP_SEGMENT_MS
        damp_duration_us = (self._damp_timeout_ms + extra_time_ms) * 1000
        return damp_duration_us

    # ==================================================================== messages for the Pi
    def _report_kick_fired(self, inputs):
        """Tell the Pi a kick went out, and how hard."""
        # voltages are sent in tenths of a volt
        HV_tenths = int(inputs.HV_voltage * 10)
        self.events.append((P.EV_KICK_FIRED, self.kick_pulse_width_us, HV_tenths, 0))

    def _report_damp_done(self, now_ms, inputs):
        """Tell the Pi how long the damp held and what it used."""
        # voltages are sent in tenths of a volt
        held_time_ms = utime.ticks_diff(now_ms, self._initial_kick_time_ms)
        HV_start_tenths = int(self._damp_start_HV_voltage * 10)
        HV_end_tenths = int(inputs.HV_voltage * 10)
        self.events.append((P.EV_DAMP_DONE, held_time_ms, HV_start_tenths, HV_end_tenths))
