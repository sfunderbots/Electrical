# Power stage: the safety driver for CHARGE, ~DISCHARGE, KICK and CHIP (flowcharts/power-stage.png).
# The only code that writes CHARGE / ~DISCHARGE or asks {kicker-driver} / {chipper-driver} for a pulse.
#
# Functions, one per chart:
#   1. crash_check: Crash Check, first in every pass
#   2. run_actions: Kick/Chip Action, run for kicker_action, then for chipper_action
#   3. apply: Pins, after the charge machine

import utime
from comms import protocol as P
from hardware.kicker import NO_KICKER_ACTION, ACT_FIRE_PW, ACT_START_PWM, ACT_STOP_PWM

# EV_FAULT c: which driver
KICK_DRIVER = 0
CHIP_DRIVER = 1

# EV_FAULT c for F_CHG_PIN_READBACK: which pin read back wrong
CHARGE_PIN_WRONG = 0
NOT_DISCHARGE_PIN_WRONG = 1
BOTH_PINS_WRONG = 2


class PowerStageError(Exception):
    """Raised by the Crash Check one pass after a fault, once the event has gone out."""
    def __init__(self, fault_code):
        Exception.__init__(self, "power stage fault %d" % fault_code)

        # main.py blinks this one, the EV_FAULT already went out
        self.fault_code = fault_code


class DriverChecks:
    """One driver's variables on the Kick/Chip Action chart."""
    def __init__(self):
        # a fire or start PWM waits for its 10 ms pulse check
        self.pulse_pending = 0
        self.fire_time = 0

        # a stop PWM waits for its 10 ms no-pulse check
        self.stop_pending = 0
        self.stop_time = 0

        # a hold was started: only the next stop PWM is checked, not the repeats
        self.pwm_started = 0


class PowerStage:
    """Every safety rule for the four pins. Any fault forces all four safe; the firmware crashes one pass later."""
    def __init__(self, constants, charge_pin, not_discharge_pin, kicker, chipper, kick_edges, chip_edges, now_ms):
        self.constants = constants
        self._charge_pin = charge_pin
        self._not_discharge_pin = not_discharge_pin
        self._kicker = kicker
        self._chipper = chipper

        # Board Pin Checks (Proven): each pin's edge latches and level, read off the RP2040, not the drivers
        self._kick_edges = kick_edges
        self._chip_edges = chip_edges

        # the reset pull-downs' state: CHARGE low, discharge on
        self._charge_pin.value(0)
        self._not_discharge_pin.value(0)

        # ---- outputs
        # STATUS flags, the DONE latch reset and the charge machine
        self.charge_on = False
        self.dischg_on = True

        # none / EV_FAULT for CAN Send; one at most a pass, the first fault stops the pass
        self.event = None

        # ---- variables
        self.chg_last_off = now_ms
        self.dischg_last_off = now_ms
        self.chg_last_on = now_ms
        self.crash_pending = False
        self._crash_code = P.F_NONE
        self._kicker_checks = DriverChecks()
        self._chipper_checks = DriverChecks()

        # hardcoded for now: no machine chips yet, the checks are already there
        self.chipper_action = NO_KICKER_ACTION

        # b of the EV_FAULT, loop.py sets it every pass
        self._HV_voltage = 0.0

    # ==================================================================== Crash Check
    def crash_check(self, HV_voltage):
        """First in every pass: last pass's fault has been sent, so crash now."""
        self.event = None
        self._HV_voltage = HV_voltage

        if self.crash_pending:
            # main.py makes every pin safe again and blinks the code until a power cycle
            raise PowerStageError(self._crash_code)

    # ==================================================================== Kick/Chip Action
    def run_actions(self, kicker_action):
        """After the mode machine: the chart for kicker_action, then for the hardcoded chipper_action."""
        self._run_action(kicker_action, self._kicker, self._kick_edges, self._kicker_checks, KICK_DRIVER)
        self._run_action(self.chipper_action, self._chipper, self._chip_edges, self._chipper_checks, CHIP_DRIVER)

    def _run_action(self, action, driver, pin_edges, checks, driver_number):
        """The Kick/Chip Action chart for one driver."""
        pulse_check_ms = self.constants.PULSE_CHECK_MS

        # None = no fault so far; the first one ends the chart
        fault_code = None

        if self.crash_pending:
            # a fault already happened this pass: touch nothing else
            self._force_safe_action()

        elif not driver.ok:
            # can only fail on the first pass, before CHARGE can go high
            fault_code = P.F_DRIVER_SELFTEST

        else:
            # ---- 10 ms after a fire or start PWM: the pin must have risen and fallen
            if checks.pulse_pending and utime.ticks_diff(utime.ticks_ms(), checks.fire_time) > pulse_check_ms:
                checks.pulse_pending = 0
                if not pin_edges.rise_seen():
                    fault_code = P.F_NO_PULSE_AFTER_FIRE
                elif not pin_edges.fall_seen():
                    fault_code = P.F_STUCK_HIGH_AFTER_FIRE

            # ---- 10 ms after a stop PWM: no pulse, and the pin low
            if fault_code is None and checks.stop_pending and \
                    utime.ticks_diff(utime.ticks_ms(), checks.stop_time) > pulse_check_ms:
                checks.stop_pending = 0
                if pin_edges.rise_seen():
                    fault_code = P.F_PULSE_AFTER_STOP
                elif pin_edges.pin_high():
                    fault_code = P.F_STUCK_HIGH_AFTER_STOP

            # ---- nothing running, so the pin must be low
            if fault_code is None and driver.driver_idle() and pin_edges.pin_high():
                fault_code = P.F_STUCK_HIGH_AT_REST

            # ---- the action itself
            if fault_code is None:
                fault_code = self._hand_on_action(action, driver, pin_edges, checks)

        if fault_code is not None:
            self._fault(fault_code, driver_number)
            self._force_safe_action()

    def _hand_on_action(self, action, driver, pin_edges, checks):
        """action? on the chart. Returns a fault code, or None if the action went to the driver."""
        action_type = action[0]
        fault_code = None

        if action_type == ACT_FIRE_PW or action_type == ACT_START_PWM:
            if action_type == ACT_START_PWM:
                checks.pwm_started = 1

            if self.charge_on:
                # Kick / Damp Charge Hold drop CHARGE first, so the mode machine is broken: not fired
                fault_code = P.F_FIRE_WHILE_CHARGING
            else:
                # reset before the PIO starts: the pulse begins microseconds later, resetting after would wipe it
                pin_edges.reset()
                driver.run(action)
                checks.fire_time = utime.ticks_ms()
                checks.pulse_pending = 1

                # a new fire ends the stop check, its pulses would look like a failed stop
                checks.stop_pending = 0

        elif action_type == ACT_STOP_PWM:
            # every stop goes to the driver, a safety net if a hold is somehow running
            driver.run(action)

            # Idle / Charge Mode / Not Ready stop every pass: only reset the latches once
            if checks.pwm_started:
                checks.stop_time = utime.ticks_ms()
                checks.stop_pending = 1
                checks.pwm_started = 0

                # a stop ends the fire check, it resets the latches the fire check waits on
                checks.pulse_pending = 0

                # after the abort: the hold's last pulses before the stop must not count
                pin_edges.reset()

        else:
            # none, renew PWM, set duty: no rule, passed straight on
            driver.run(action)

        return fault_code

    # ==================================================================== Pins
    def apply(self, charge_req, discharge_req):
        """After the charge machine: CHARGE, then ~DISCHARGE, then the readback."""
        if self.crash_pending:
            # a fault already happened this pass: touch nothing else
            self._force_safe_pins()

        elif charge_req and discharge_req:
            # carrying on would let CHARGE go high while the discharge is asked for
            self._fault(P.F_CHARGE_AND_DISCHARGE, 0)
            self._force_safe_pins()

        else:
            # ---- CHARGE
            if charge_req:
                # False is a wait: charge_req stays 1, so the next pass asks again
                if self._chg_allowed():
                    self._charge_pin.value(1)
                    self.chg_last_on = utime.ticks_ms()
                    self.charge_on = True
            elif self.charge_on:
                self._charge_pin.value(0)
                self.chg_last_off = utime.ticks_ms()
                self.charge_on = False

            # ---- DISCHARGE (~DISCHARGE low = discharge on)
            if discharge_req:
                if self._dischg_allowed():
                    self._not_discharge_pin.value(0)
                    self.dischg_on = True
            elif self.dischg_on:
                self._not_discharge_pin.value(1)
                self.dischg_last_off = utime.ticks_ms()
                self.dischg_on = False

            # ---- the pins read back as written
            wrong_pin = self._wrong_pin()
            if wrong_pin is not None:
                self._fault(P.F_CHG_PIN_READBACK, wrong_pin)
                self._force_safe_pins()

    def _chg_allowed(self):
        """chg_allowed: nothing on, 50 ms since the discharge turned off, both drivers idle."""
        time_since_dischg_off = utime.ticks_diff(utime.ticks_ms(), self.dischg_last_off)

        # strict >: ticks_ms has 1 ms steps, so >= 50 could pass after 49.x ms
        return (not self.charge_on and not self.dischg_on
                and time_since_dischg_off > self.constants.CHG_DISCHARGE_DEADTIME_MS
                and self._kicker.driver_idle() and self._chipper.driver_idle())

    def _dischg_allowed(self):
        """dischg_allowed: nothing on, 50 ms since CHARGE turned off."""
        time_since_chg_off = utime.ticks_diff(utime.ticks_ms(), self.chg_last_off)
        return (not self.dischg_on and not self.charge_on
                and time_since_chg_off > self.constants.CHG_DISCHARGE_DEADTIME_MS)

    def _wrong_pin(self):
        """Which pin reads back other than written, None if both are right."""
        charge_wrong = self._charge_pin.value() != (1 if self.charge_on else 0)
        not_discharge_wrong = self._not_discharge_pin.value() != (0 if self.dischg_on else 1)

        wrong_pin = None
        if charge_wrong and not_discharge_wrong:
            wrong_pin = BOTH_PINS_WRONG
        elif charge_wrong:
            wrong_pin = CHARGE_PIN_WRONG
        elif not_discharge_wrong:
            wrong_pin = NOT_DISCHARGE_PIN_WRONG

        return wrong_pin

    # ==================================================================== outputs to the charge machine
    def time_since_last_chg(self, now_ms):
        """ms since CHARGE last went high."""
        return utime.ticks_diff(now_ms, self.chg_last_on)

    # ==================================================================== faults and force safe
    def _fault(self, fault_code, value_c):
        """event = EV_FAULT, (crash_pending = 1): the Crash Check raises next pass, after CAN Send."""
        HV_tenths = int(self._HV_voltage * 10)
        self.event = (P.EV_FAULT, fault_code, HV_tenths, value_c)
        self.crash_pending = True
        self._crash_code = fault_code

    def _force_safe_action(self):
        """Force safe on the Action chart: its own cause first, so the drivers shut down first."""
        self._kicker.shutdown()
        self._chipper.shutdown()
        self._charge_and_discharge_safe()

    def _force_safe_pins(self):
        """Force safe on the Pins chart: CHARGE first, then the drivers."""
        self._charge_and_discharge_safe()
        self._kicker.shutdown()
        self._chipper.shutdown()

    def _charge_and_discharge_safe(self):
        """CHARGE = 0 before ~DISCHARGE = 0 (discharge on); no dead time, something is already wrong."""
        self._charge_pin.value(0)
        self._not_discharge_pin.value(0)
        self.charge_on = False
        self.dischg_on = True
