# Wires the board, the two state machines, the power stage and the kicker together.
#
# One main-loop pass (run_one_loop), always in this order:
#   1. read the sensors (HV every pass, battery every 500 ms)
#   2. read CAN frames: heartbeats refresh the heartbeat timer, good commands join the command queue
#   3. Breakbeam Mini State Machine (mode element 13)
#   4. mode machine step (one queued command per pass), then carry out its kicker requests
#   5. charge machine step, then the power stage drives CHARGE / ~DISCHARGE
#   6. report to the Pi (STATUS / EVENT frames) and the USB console, feed the watchdog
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
from state_machines.mode_sm.mode_sm import ModeSM
from state_machines.mode_sm.mode_states import (ModeInputs, ACT_ABORT, ACT_STOP_PWM, ACT_FIRE, ACT_FIRE_REPLACING_PWM,
                                                ACT_PWM_START, ACT_PWM_RENEW, ACT_PWM_DUTY)

# good commands waiting for the mode machine (one is handled per loop pass)
COMMAND_QUEUE_MAX = 8

# heartbeat age before the first frame, longer than any timeout
NO_FRAME_YET_MS = 1 << 30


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
        # the Pi can change this while running
        self.shell_check_enabled = constants.SHELL_CHECK_ENABLED
        self._prev_shell_reading = sensors.SHELL_NOT_READ_YET
        # /* NEW ========================== */
        # EV_SHELL again when the Pi reconnects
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

        # ---- heartbeat (note HB-1): any valid frame from the Pi counts
        self._can_rx_time = None          # None until the first valid frame
        self._prev_heartbeat_seq = None
        self.hb_gaps = 0                   # heartbeat sequence numbers skipped (diagnostics only)
        self.hb_repeats = 0

        # ---- good commands waiting for the mode machine, oldest first (mode element 7)
        self._commands = []

        # ---- "done == 1, latched" (charge element 8). On a full bank DONE can pulse for less than one loop
        #      pass, so the DONE pin interrupt catches it. Reset in run_one_loop while CHARGE is low.
        self._done_latched = 0
        board.done.irq(trigger=Pin.IRQ_RISING, handler=self._done_latch_irq)

        # ---- break-beam (element 13): the interrupt assigns the kick itself, as at RoboCup
        self._beam_on_level = 0 if constants.BEAM_ACTIVE_LOW else 1
        self.beam_on = False
        board.beam.irq(trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING, handler=self._breakbeam_handler)

        # ---- reporting
        self._status_seq = 0
        self._event_seq = 0
        self._prev_time_status = now_ms
        self._prev_status = None
        self.telemetry_period_ms = constants.USB_TELEMETRY_PERIOD_MS
        self._prev_time_telemetry = now_ms
        self.frames_accepted = 0
        self.slowest_loop_us = 0
        self._slowest_loop_so_far_us = 0

        self.wdt = None
        # a bench dry fire pulses the kicker in Idle on purpose until this tick
        self.dry_fire_until = None
        self.console = None
        if constants.USB_CONSOLE_ENABLED:
            self.console = console.Console(constants, self)

        self._event(P.EV_BOOT, board.reset_cause, constants.FW_VERSION_CODE, 0)
        if not board.kicker.ok:
            # Not on the charts: a kicker that fails its boot self-test refuses every pulse. Tell the Pi.
            self._event(P.EV_FAULT, P.F_KICKER_SELFTEST, 0, 0)
            self._log("kicker self-test failed: " + board.kicker.selftest_msg)
        if not board.can.ok:
            self._event(P.EV_FAULT, P.F_CAN_INIT, 0, 0)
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

        # 2. CAN (and USB console) frames
        self._poll_can()
        if self.console is not None:
            self.console.poll()

        # 3. Breakbeam Mini State Machine, the interrupt normally gets there first
        #    A ball already in the beam when the kick is armed makes no interrupt, so check here too
        self._breakbeam_handler(board.beam)

        # 4. mode machine
        mode_inputs = self.mode_inputs
        mode_inputs.chg_ok = 1 if self.battery.ok else 0
        mode_inputs.chg_disable_chip_level = self.charge.chg_disable_chip_level
        mode_inputs.heartbeat_ok = self._heartbeat_age_ms(now_ms) < constants.HEARTBEAT_TIMEOUT_MS
        # /* CHANGED: used to forget the Pi's shell choice on a lost heartbeat */
        # Pi's shell choice lasts until reboot; heartbeat loss dumps anyway
        if mode_inputs.heartbeat_ok and not self._prev_heartbeat_ok:
            # a restarted Pi must learn the shell check is off
            self._shell_event()
        self._prev_heartbeat_ok = mode_inputs.heartbeat_ok
        # /* END ========================== */
        shell_on = self.shell.reading == sensors.SHELL_IS_ON
        mode_inputs.shell_off = 1 if self.shell_check_enabled and not shell_on else 0
        mode_inputs.HV_voltage = self.HV_voltage
        mode_inputs.done_state = board.done.value()
        mode_inputs.charge_pin_low = not self.power.charge_on
        mode_inputs.pwm_running = kicker.pwm_running
        mode_inputs.kicker_idle = kicker.idle()
        mode_inputs.now_us = utime.ticks_us()
        mode_inputs.command = self._commands.pop(0) if self._commands else None
        self.mode.update_state(now_ms, mode_inputs)
        if mode_inputs.command is not None:
            # An ANY STATE box (battery, heartbeat, Locked) went first: the command is dropped, not saved for later.
            self._reject(mode_inputs.command, self._not_accepted_reason())
            mode_inputs.command = None
        if not self.mode.accepts_commands():
            for command in self._commands:
                self._reject(command, self._not_accepted_reason())
            del self._commands[:]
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
        """Every frame, from CAN or the USB console, enters here (mode element 7, message handling)."""
        now_ms = utime.ticks_ms()
        commands, reject_reason = P.decode(can_id, data, self.constants)
        if reject_reason:
            # /* CHANGED */
            # Bad command: maybe report it, change nothing (nothing is de-armed)
            # /* END */
            if reject_reason != P.REJ_UNKNOWN_ID and self.constants.CAN_SEND_REJECT_EVENTS:
                self._event(P.EV_CMD_REJECTED, can_id, reject_reason, 0)
        else:
            # any valid frame refreshes the heartbeat
            self.frames_accepted += 1
            self._can_rx_time = now_ms
            for command in commands:
                if command.kind == P.CMD_HEARTBEAT:
                    # heartbeats never reach the state machine
                    self._note_heartbeat_seq(command.seq)
                elif command.kind == P.CMD_SHELL_CHECK:
                    # works in every state, or the Pi couldn't leave Shell Off
                    self.shell_check_enabled = command.shell_check_enabled
                    self._shell_event()
                elif not self.mode.accepts_commands():
                    # not acted on, not saved for later
                    self._reject(command, self._not_accepted_reason())
                # /* NEW */
                # Code-only guard, not on the charts: a spamming Pi can't fill memory
                # /* END */
                elif len(self._commands) >= COMMAND_QUEUE_MAX:
                    self._reject(command, P.REJ_KICKER_UNAVAILABLE)
                else:
                    self._commands.append(command)

    def _note_heartbeat_seq(self, heartbeat_seq):
        """Diagnostics only: count skipped and repeated heartbeat numbers (packet loss), never act on them."""
        if self._prev_heartbeat_seq is not None:
            seq_step = (heartbeat_seq - self._prev_heartbeat_seq) & P.BYTE_MAX
            if seq_step == 0:
                self.hb_repeats += 1
            elif seq_step > 1:
                self.hb_gaps += seq_step - 1
        self._prev_heartbeat_seq = heartbeat_seq

    def _heartbeat_age_ms(self, now_ms):
        """Time since the last valid frame from the Pi."""
        if self._can_rx_time is None:
            age_ms = NO_FRAME_YET_MS
        else:
            age_ms = utime.ticks_diff(now_ms, self._can_rx_time)
        return age_ms

    def _not_accepted_reason(self):
        """What to tell the Pi when a command comes at a bad time."""
        return P.REJ_FAULTED if self.charge.disabled() else P.REJ_NOT_READY

    def _reject(self, command, reject_reason):
        # /* CHANGED */
        """Tell the Pi a command was not acted on."""
        # /* END */
        if self.constants.CAN_SEND_REJECT_EVENTS:
            self._event(P.EV_CMD_REJECTED, command.can_id, reject_reason, command.kind)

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
                    fault = P.F_INTERNAL
                self._log("kicker refused action %d" % action_type)
                self._event(P.EV_FAULT, fault, action_type, 0)
        del self.mode.actions[:]

    # ==================================================================== reporting
    def _event(self, event_code, value_a, value_b, value_c):
        """Send one EVENT frame to the Pi and the USB console."""
        self._event_seq = (self._event_seq + 1) & P.BYTE_MAX
        event_frame = P.encode_event(event_code, value_a, value_b, value_c, self._event_seq)
        self.board.can.send(self.constants.CAN_ID_EVENT, event_frame)
        console.write("E code=%d a=%d b=%d c=%d t=%d" % (event_code, value_a, value_b, value_c, utime.ticks_ms()))

    def _shell_event(self):
        """Tell the Pi what the reed switch says, and whether the board acts on it."""
        shell_millivolts = int(self.shell.average_voltage * 1000)
        check_enabled = 1 if self.shell_check_enabled else 0
        self._event(P.EV_SHELL, self.shell.reading, shell_millivolts, check_enabled)

    def _forward_events(self):
        """Send what the two state machines want to tell the Pi."""
        for event_code, value_a, value_b, value_c in self.mode.events:
            self._event(event_code, value_a, value_b, value_c)
        del self.mode.events[:]
        for event_code, value_a, value_b, value_c in self.charge.events:
            self._event(event_code, value_a, value_b, value_c)
        del self.charge.events[:]
        if self.shell.reading != self._prev_shell_reading:
            self._prev_shell_reading = self.shell.reading
            self._shell_event()

    def status_flags(self, now_ms):
        """The flags byte of the STATUS frame."""
        constants = self.constants
        flags = 0
        if self.beam_on:
            flags |= P.FL_BEAM
        if self.HV_voltage >= constants.KICK_MIN_HV:
            flags |= P.FL_KICK_READY
        if self.HV_voltage >= constants.DAMP_START_V:
            flags |= P.FL_DAMP_READY
        if self.mode.armed:
            flags |= P.FL_ARMED
        if self.power.charge_on:
            flags |= P.FL_CHARGING
        if self.power.discharging:
            flags |= P.FL_DISCHARGING
        if self._heartbeat_age_ms(now_ms) < constants.HEARTBEAT_LATE_MS:
            flags |= P.FL_HEARTBEAT_OK
        # still reported when the check is off, so the Pi always knows
        if self.shell.reading != sensors.SHELL_IS_ON:
            flags |= P.FL_SHELL
        return flags

    def _report(self, now_ms):
        """STATUS to the Pi every STATUS_PERIOD_MS or on a change, telemetry to USB."""
        constants = self.constants
        flags = self.status_flags(now_ms)
        current_status = (self.mode.state, self.charge.state, flags, self.charge.fault)
        time_since_status = utime.ticks_diff(now_ms, self._prev_time_status)
        status_due = time_since_status >= constants.STATUS_PERIOD_MS
        status_changed = current_status != self._prev_status and time_since_status >= constants.STATUS_MIN_GAP_MS
        if status_due or status_changed:
            self._prev_time_status = now_ms
            self._prev_status = current_status
            self._status_seq = (self._status_seq + 1) & P.BYTE_MAX
            # the fault byte is how Locked (mode element 5) tells the Pi to substitute
            status_frame = P.encode_status(self.mode.state, self.charge.state, flags, self.HV_voltage,
                                           self.battery.voltage, self.charge.fault, self._status_seq)
            self.board.can.send(constants.CAN_ID_STATUS, status_frame)
        time_since_telemetry = utime.ticks_diff(now_ms, self._prev_time_telemetry)
        if self.telemetry_period_ms and time_since_telemetry >= self.telemetry_period_ms:
            self._prev_time_telemetry = now_ms
            self.print_telemetry()
            self.slowest_loop_us = self._slowest_loop_so_far_us
            self._slowest_loop_so_far_us = 0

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
                          self.frames_accepted, self.board.can.tx_errors,
                          self.hb_gaps, self.slowest_loop_us, self.shell.average_voltage, self.shell.reading,
                          1 if self.shell_check_enabled else 0, self.shell.flips))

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
