# Wires the board, the two state machines, the power stage and the kicker together.
#
# /* CHANGED: steps 2 and 7 were done here, now by the supervisor (supervisor.py, chart page 1) */
# One main-loop pass (run_one_loop), always in this order:
#   1. read the sensors (HV every pass, battery every 500 ms)
#   2. supervisor's Ready line, then CAN Receive: recognised frames restart the heartbeat timer,
#      commands wait for the mode machine
#   3. Breakbeam Mini State Machine (mode element 13)
#   4. mode machine step (one command per pass from the supervisor), then carry out its kicker requests
#   5. charge machine step, then the power stage drives CHARGE / ~DISCHARGE
#   6. supervisor's CAN Send (EVENT / STATUS frames), USB telemetry, feed the watchdog
# /* END ========================== */
#
# This is the only place information moves between the two machines, and it only moves the agreed signals
# (docs/reviews/COUPLED-STATE-MACHINE-REVIEW.md): chg_stop_mode_ctrl and chg_hold_mode_ctrl from the mode machine to
# the charge machine, chg_disable_chip_level the other way. Neither machine touches a pin.

import utime
from machine import Pin
from comms import protocol as P
from hardware import sensors
from comms import console
from hardware.power_stage import PowerStage
from state_machines.charge_sm import ChargeSM, ChargeInputs
# /* NEW ========================== */
from supervisor import Supervisor
# /* END ========================== */
from state_machines.mode_sm.mode_sm import ModeSM
from state_machines.mode_sm.mode_states import (ModeInputs, ACT_ABORT, ACT_STOP_PWM, ACT_FIRE, ACT_FIRE_REPLACING_PWM,
                                                ACT_PWM_START, ACT_PWM_RENEW, ACT_PWM_DUTY)

# /* CHANGED: COMMAND_QUEUE_MAX moved to supervisor.py, NO_FRAME_YET_MS no longer needed */
# /* END ========================== */


class App:
    """Ties the board, the two state machines, CAN and the USB console together."""
    def __init__(self, board, constants):
        self.board = board
        self.constants = constants
        now_ms = utime.ticks_ms()
        self._boot_time = now_ms
        self.power = PowerStage(constants, board.charge, board.not_discharge, now_ms)
        self.charge = ChargeSM(constants, now_ms)
        self.mode = ModeSM(constants, now_ms)
        self.battery = sensors.BatteryMonitor(constants)
        self.shell = sensors.ShellMonitor(constants, now_ms)
        # /* CHANGED: shell_check_enabled lived here, now supervisor.shell_monitor_on */
        # chart page 1: ready, CAN Receive, CAN Send
        self.supervisor = Supervisor(constants, board.can, now_ms)
        # EV_SHELL_READING when the Pi turns the monitor on or off
        self._prev_shell_monitor_on = self.supervisor.shell_monitor_on
        # /* END ========================== */
        self._prev_shell_reading = sensors.SHELL_NOT_READ_YET
        # /* NEW ========================== */
        # EV_SHELL_READING again when the Pi reconnects
        self._prev_heartbeat_ok = False
        # /* END ========================== */
        self.mode_inputs = ModeInputs()
        self.charge_inputs = ChargeInputs()

        # ---- sensor readings
        self.HV_voltage = 0.0
        self.voltage_5V = 0.0
        self._prev_time_HV = now_ms
        self._prev_time_batt = utime.ticks_add(now_ms, -constants.BATT_SAMPLE_MS)
        self._prev_time_shell = utime.ticks_add(now_ms, -constants.SHELL_SAMPLE_MS)

        # /* CHANGED: the heartbeat timer and the command queue were here */
        # Both belong to CAN Receive, so they are in supervisor.py
        # /* END ========================== */

        # ---- "done == 1, latched" (charge element 8). On a full bank DONE can pulse for less than one loop
        #      pass, so the DONE pin interrupt catches it. Reset in run_one_loop while CHARGE is low.
        self._done_latched = 0
        board.done.irq(trigger=Pin.IRQ_RISING, handler=self._done_latch_irq)

        # ---- break-beam (element 13): the interrupt assigns the kick itself, as at RoboCup
        self._beam_on_level = 0 if constants.BEAM_ACTIVE_LOW else 1
        self.beam_on = False
        board.beam.irq(trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING, handler=self._breakbeam_handler)

        # ---- reporting
        # /* CHANGED: seq numbers, STATUS timing and frames_accepted were here */
        # CAN Send is in supervisor.py, and the seq numbers are dropped
        # /* END ========================== */
        self.telemetry_period_ms = constants.USB_TELEMETRY_PERIOD_MS
        self._prev_time_telemetry = now_ms
        self.slowest_loop_us = 0
        self._slowest_loop_so_far_us = 0

        self.wdt = None
        # a bench dry fire pulses the kicker in Idle on purpose until this tick
        self.dry_fire_until = None
        self.console = None
        if constants.USB_CONSOLE_ENABLED:
            self.console = console.Console(constants, self)

        # /* CHANGED: sent straight away, now queued for the first CAN Send */
        self.supervisor.queue_event(P.EV_BOOT, board.reset_cause, constants.FW_VERSION_CODE, 0)
        if not board.kicker.ok:
            # Not on the charts: a kicker that fails its boot self-test refuses every pulse. Tell the Pi.
            self.supervisor.queue_event(P.EV_FAULT, P.F_KICKER_SELFTEST, 0, 0)
            self._log("kicker self-test failed: " + board.kicker.selftest_msg)
        if not board.can.ok:
            self.supervisor.queue_event(P.EV_FAULT, P.F_CAN_INIT, 0, 0)
        # /* END ========================== */
            self._log("CAN: " + board.can.selftest_msg + " (USB console still works)")

    # ==================================================================== pin interrupts (kept tiny)
    def _done_latch_irq(self, pin):
        """DONE went high: the charger started."""
        self._done_latched = 1

    def _breakbeam_handler(self, pin):
        """Ball in the beam: LED on, and assign the kick if armed."""
        self.beam_on = pin.value() == self._beam_on_level
        if self.board.led is not None:
            self.board.led.value(1 if self.beam_on else 0)
        self.mode.update_breakbeam(self.beam_on)

    # ==================================================================== main loop pass
    def run_one_loop(self):
        """One pass of the main loop: read everything, update both state machines, drive the pins, report."""
        loop_start_us = utime.ticks_us()
        now_ms = utime.ticks_ms()
        board = self.board
        constants = self.constants
        kicker = board.kicker

        # 1. sensors
        self._read_sensors(now_ms)

        # /* NEW ========================== */
        # 2. the supervisor's Ready line, before CAN Receive uses it
        supervisor = self.supervisor
        if supervisor.heartbeat_time is None:
            # no recognised frame from the Pi yet
            heartbeat_ok = False
        else:
            heartbeat_age_ms = utime.ticks_diff(now_ms, supervisor.heartbeat_time)
            heartbeat_ok = heartbeat_age_ms < constants.HEARTBEAT_TIMEOUT_MS
        shell_on = self.shell.reading == sensors.SHELL_IS_ON
        shell_fault = supervisor.shell_monitor_on and not shell_on
        battery_ok = self.battery.ok
        charger_disabled = self.charge.chg_disable_chip_level == 1
        supervisor.update_ready(battery_ok, heartbeat_ok, shell_fault, charger_disabled)
        # /* END ========================== */

        # CAN Receive (and USB console) frames
        self._poll_can()
        if self.console is not None:
            self.console.poll()

        # 3. Breakbeam Mini State Machine, the interrupt normally gets there first
        #    A ball already in the beam when the kick is armed makes no interrupt, so check here too
        self._breakbeam_handler(board.beam)

        # 4. mode machine
        mode_inputs = self.mode_inputs
        # /* CHANGED: each input was worked out here, now once for the Ready line */
        # the old mode machine still takes all four, until it is rebuilt from page 2
        mode_inputs.chg_ok = 1 if battery_ok else 0
        mode_inputs.chg_disable_chip_level = self.charge.chg_disable_chip_level
        mode_inputs.heartbeat_ok = heartbeat_ok
        mode_inputs.shell_off = 1 if shell_fault else 0
        # /* END ========================== */
        # /* CHANGED: used to forget the Pi's shell choice on a lost heartbeat */
        # Pi's shell choice lasts until reboot; heartbeat loss dumps anyway
        if mode_inputs.heartbeat_ok and not self._prev_heartbeat_ok:
            # a restarted Pi must learn the shell check is off
            self._shell_event()
        self._prev_heartbeat_ok = mode_inputs.heartbeat_ok
        # /* END ========================== */
        mode_inputs.HV_voltage = self.HV_voltage
        mode_inputs.done_state = board.done.value()
        mode_inputs.charge_pin_low = not self.power.charge_on
        mode_inputs.pwm_running = kicker.pwm_running
        mode_inputs.kicker_idle = kicker.idle()
        mode_inputs.now_us = utime.ticks_us()
        # /* CHANGED: the queue and the rejects were app.py's, now the supervisor's */
        mode_inputs.command = supervisor.commands.pop(0) if supervisor.commands else None
        self.mode.update_state(now_ms, mode_inputs)
        # Until page 2 is built: the old mode machine can still refuse a command after ready
        not_ready_reason = supervisor.not_ready_reason()
        if mode_inputs.command is not None:
            # An ANY STATE box (battery, heartbeat, Locked) went first: the command is dropped, not saved for later.
            command = mode_inputs.command
            supervisor.send_reject_event(command.can_id, not_ready_reason, command.kind, now_ms)
            mode_inputs.command = None
        if not self.mode.accepts_commands():
            for command in supervisor.commands:
                supervisor.send_reject_event(command.can_id, not_ready_reason, command.kind, now_ms)
            del supervisor.commands[:]
        # /* END ========================== */
        self._run_kicker_actions()
        kicker.service()

        # 5. charge machine, then the pins
        # A new cycle starts when CHARGE goes high, so forget the old cycle's DONE while it is low
        if not self.power.charge_on:
            self._done_latched = 0
        charge_inputs = self.charge_inputs
        charge_inputs.chg_ok = 1 if self.battery.ok else 0
        charge_inputs.chg_stop_mode_ctrl = self.mode.chg_stop_mode_ctrl
        charge_inputs.chg_hold_mode_ctrl = self.mode.chg_hold_mode_ctrl
        charge_inputs.done_state = board.done.value()
        charge_inputs.done_latched = self._done_latched
        charge_inputs.charge_pin = 1 if self.power.charge_on else 0
        charge_inputs.HV_voltage = self.HV_voltage
        self.charge.update_state(now_ms, charge_inputs)
        self.power.apply(self.charge.want_charge, self.charge.want_dump, now_ms)

        # 6. report, watchdog
        self._forward_events()
        self._report(now_ms)
        self._watchdog(now_ms)

        # the slowest pass is reported in the telemetry
        loop_time_us = utime.ticks_diff(utime.ticks_us(), loop_start_us)
        if loop_time_us > self._slowest_loop_so_far_us:
            self._slowest_loop_so_far_us = loop_time_us

    # ==================================================================== sensors
    def _read_sensors(self, now_ms):
        """HV every pass, the shell every SHELL_SAMPLE_MS, battery and 5 V every BATT_SAMPLE_MS."""
        constants = self.constants
        HV_raw = self.board.hv_raw()
        self.HV_voltage = sensors.hv_volts(constants, HV_raw)
        self._prev_time_HV = now_ms
        if utime.ticks_diff(now_ms, self._prev_time_shell) >= constants.SHELL_SAMPLE_MS:
            self._prev_time_shell = now_ms
            shell_raw = self.board.adc_shell.read_u16()
            self.shell.update(sensors.shell_volts(constants, shell_raw), now_ms)
        if utime.ticks_diff(now_ms, self._prev_time_batt) >= constants.BATT_SAMPLE_MS:
            self._prev_time_batt = now_ms
            battery_raw = self.board.adc_batt.read_u16()
            battery_voltage = sensors.batt_volts(constants, battery_raw)
            self.battery.update(battery_voltage)
            raw_5V = self.board.adc_5v.read_u16()
            self.voltage_5V = sensors.v5_volts(constants, raw_5V)

    # ==================================================================== incoming frames
    def _poll_can(self):
        """Take the waiting CAN frames, a few per pass so the loop stays fast."""
        frames_read = 0
        can_data = self.board.can.recv()
        while can_data is not None:
            self.inject_frame(can_data[0], can_data[1])
            frames_read += 1
            if frames_read < self.constants.CAN_RX_MAX_PER_LOOP:
                can_data = self.board.can.recv()
            else:
                # the rest waits for the next pass
                can_data = None

    def inject_frame(self, can_id, data):
        """Every frame, from CAN or the USB console, enters here."""
        now_ms = utime.ticks_ms()
        # /* CHANGED: message handling was written out here, now the supervisor's CAN Receive */
        self.supervisor.receive_frame(can_id, data, now_ms)
        # /* END ========================== */

    # ==================================================================== kicker requests from the mode machine
    def _run_kicker_actions(self):
        """Carry out what the mode machine asked the kicker to do this pass."""
        kicker = self.board.kicker
        for action in self.mode.actions:
            action_type = action[0]
            if action_type == ACT_ABORT:
                action_ok = kicker.abort()
            elif action_type == ACT_STOP_PWM:
                action_ok = kicker.stop_pwm()
            elif action_type == ACT_FIRE or action_type == ACT_FIRE_REPLACING_PWM:
                # Last line of defence: never pulse the gate while CHARGE is high
                if self.power.charge_on:
                    action_ok = False
                elif action_type == ACT_FIRE:
                    action_ok = kicker.fire(action[1])
                else:
                    action_ok = kicker.fire_replacing_pwm(action[1])
            elif action_type == ACT_PWM_START:
                action_ok = (not self.power.charge_on) and kicker.start_pwm(action[1], action[2], action[3])
            elif action_type == ACT_PWM_RENEW:
                action_ok = kicker.renew_pwm(action[1])
            else:
                # only ACT_PWM_DUTY is left
                kicker.set_duty(action[1])
                action_ok = True
            if not action_ok:
                # only abort and stop PWM can fail because the pin stayed high
                if action_type <= ACT_STOP_PWM:
                    fault = P.F_KICKER_READBACK
                else:
                    # /* CHANGED: was F_INTERNAL */
                    fault = P.F_KICKER_REFUSED
                    # /* END ========================== */
                self._log("kicker refused action %d" % action_type)
                # /* CHANGED: was sent straight away, now queued for CAN Send */
                self.supervisor.queue_event(P.EV_FAULT, fault, action_type, 0)
                # /* END ========================== */
        del self.mode.actions[:]

    # ==================================================================== reporting
    # /* CHANGED: _event, status_flags and the STATUS frame moved to supervisor.py (CAN Send) */
    def _shell_event(self):
        """Tell the Pi what the reed switch says, and whether the board acts on it."""
        shell_millivolts = int(self.shell.average_voltage * 1000)
        shell_monitor_on = 1 if self.supervisor.shell_monitor_on else 0
        self.supervisor.queue_event(P.EV_SHELL_READING, self.shell.reading, shell_millivolts, shell_monitor_on)

    def _forward_events(self):
        """Queue every machine's events for CAN Send, in page order: sensors, mode, charge."""
        supervisor = self.supervisor
        # sensors page: a new shell reading, or the Pi turned the monitor on or off
        shell_reading_changed = self.shell.reading != self._prev_shell_reading
        shell_monitor_changed = supervisor.shell_monitor_on != self._prev_shell_monitor_on
        if shell_reading_changed or shell_monitor_changed:
            self._prev_shell_reading = self.shell.reading
            self._prev_shell_monitor_on = supervisor.shell_monitor_on
            self._shell_event()
        for event_code, value_a, value_b, value_c in self.mode.events:
            supervisor.queue_event(event_code, value_a, value_b, value_c)
        del self.mode.events[:]
        for event_code, value_a, value_b, value_c in self.charge.events:
            supervisor.queue_event(event_code, value_a, value_b, value_c)
        del self.charge.events[:]

    def _report(self, now_ms):
        """CAN Send (supervisor), then telemetry to USB."""
        supervisor = self.supervisor
        flags = supervisor.status_flags(self.power.charge_on, self.power.discharging, self.HV_voltage,
                                        self.mode.armed, self.beam_on)
        supervisor.can_send(now_ms, self.mode.state, flags, self.HV_voltage)
        time_since_telemetry = utime.ticks_diff(now_ms, self._prev_time_telemetry)
        if self.telemetry_period_ms and time_since_telemetry >= self.telemetry_period_ms:
            self._prev_time_telemetry = now_ms
            self.print_telemetry()
            self.slowest_loop_us = self._slowest_loop_so_far_us
            self._slowest_loop_so_far_us = 0
    # /* END ========================== */

    def print_telemetry(self):
        """One telemetry line on USB, bench/ parses these keys."""
        now_ms = utime.ticks_ms()
        kicker = self.board.kicker
        mode_sm = self.mode
        console.write("T t=%d mode=%s/%d chg=%s hv=%.1f vb=%.2f v5=%.2f done=%d beam=%d ch=%d nd=%d kp=%d "
                      "armed=%d assigned=%d duty=%.2f fault=%d kicks=%d ab=%d ur=%d rx=%d txe=%d "
                      "hbgap=%d lp=%d vs=%.2f shell=%d shchk=%d shflip=%d" % (
                          now_ms, mode_sm.state_name(), mode_sm.mode, self.charge.state_name(),
                          self.HV_voltage, self.battery.voltage, self.voltage_5V, self.board.done.value(),
                          1 if self.beam_on else 0, 1 if self.power.charge_on else 0,
                          0 if self.power.discharging else 1, kicker.pin_level(),
                          mode_sm.armed, mode_sm.kick_assigned, mode_sm.adjusted_duty, self.charge.fault,
                          kicker.pulses, kicker.aborts, kicker.underruns,
                          # /* CHANGED: these three were app.py's, now the supervisor's */
                          self.supervisor.frames_recognised, self.board.can.tx_errors,
                          self.supervisor.hb_gaps, self.slowest_loop_us, self.shell.average_voltage,
                          self.shell.reading, 1 if self.supervisor.shell_monitor_on else 0, self.shell.flips))
                          # /* END ========================== */

    def print_info(self):
        """Firmware version and boot self-test results on USB."""
        board = self.board
        self._log("fw=%s reset_cause=%d kicker=%s (%s) can=%s (%s) sys_hz=%d wdt=%s" % (
            self.constants.FW_VERSION, board.reset_cause, board.kicker.ok, board.kicker.selftest_msg,
            board.can.ok, board.can.selftest_msg, board.kicker.sys_hz, self.wdt is not None))

    def _log(self, message):
        """One log line on USB."""
        console.write("L " + message)

    # ==================================================================== watchdog
    def _watchdog(self, now_ms):
        """Feed the watchdog only while the loop is healthy, or the board resets."""
        constants = self.constants
        if not constants.WATCHDOG_MS:
            # switched off in constants.py
            pass
        elif self.wdt is None:
            if utime.ticks_diff(now_ms, self._boot_time) >= constants.WATCHDOG_START_DELAY_MS:
                self.wdt = self.board.watchdog(constants.WATCHDOG_MS)
                self._log("watchdog started (%d ms)" % constants.WATCHDOG_MS)
        else:
            time_since_HV = utime.ticks_diff(now_ms, self._prev_time_HV)
            loop_healthy = time_since_HV <= constants.HV_STALE_MS and self.power.readback_ok
            if loop_healthy:
                self.wdt.feed()

    # ==================================================================== bench dry fire
    def dry_fire(self, dry_fire_type, dry_fire_args):
        """Fire the kicker with no energy behind it: board idle, bank dumped below DRY_FIRE_MAX_V."""
        kicker = self.board.kicker
        bank_empty = self.HV_voltage <= self.constants.DRY_FIRE_MAX_V
        board_safe = self.mode.idle_like() and self.power.discharging and bank_empty
        if dry_fire_type == "abort":
            self._log("dry abort -> pin %d" % (0 if kicker.abort() else 1))
        elif not board_safe:
            self._log("dry fire refused: needs the board idle and HV <= %.1f V" % self.constants.DRY_FIRE_MAX_V)
        elif dry_fire_type == "kick":
            now_ms = utime.ticks_ms()
            pulse_width_us = int(dry_fire_args[0])
            self.dry_fire_until = utime.ticks_add(now_ms, self.constants.DRY_FIRE_MARGIN_MS)
            self._log("dry kick %s" % kicker.fire(pulse_width_us))
        elif dry_fire_type == "pwm":
            now_ms = utime.ticks_ms()
            pwm_freq = int(dry_fire_args[0])
            duty_percent = float(dry_fire_args[1])
            duration_ms = int(dry_fire_args[2])
            self.dry_fire_until = utime.ticks_add(now_ms, duration_ms + self.constants.DRY_FIRE_MARGIN_MS)
            self._log("dry pwm %s" % kicker.start_pwm(pwm_freq, duty_percent, duration_ms * 1000))
