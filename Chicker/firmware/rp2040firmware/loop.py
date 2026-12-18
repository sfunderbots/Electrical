# Wires the board, the state machines, the power stage and the kicker together.
#
# One main-loop pass (run_one_loop), always in this order:
#   0. the power stage's Crash Check: last pass's fault has been sent, so crash now
#   1. read the sensors (HV every pass, shell every 10 ms, battery every 500 ms)
#   2. supervisor's Ready line, then CAN Receive: recognised frames restart the heartbeat timer,
#      commands wait for the mode machine
#   3. Break-beam, once per pass: Assign Kick on the Mode sheet
#   4. mode machine (Mode, Kick and Damp sheets), one command per pass from the supervisor
#   5. the power stage checks the kicker and chipper and hands on their actions, then the holds are serviced
#   6. DONE latch, charge machine, then the power stage drives CHARGE / ~DISCHARGE
#   7. supervisor's CAN Send (EVENT / STATUS frames, the power stage's event too), USB telemetry, feed the watchdog
# The only place signals move between machines, only those in the overview. No machine touches a pin.

import gc
import utime
from machine import Pin
from comms import protocol as P
from hardware import sensors
from comms import console
from hardware.power_stage import PowerStage
# the fault code on the LED while the charger is Disabled
from hardware.board import fault_blink_level
from state_machines.charge_sm.charge_sm import ChargeSM, ChargeInputs
from supervisor import Supervisor
from state_machines.mode_sm.mode_sm import (ModeSM, ModeInputs, NOT_READY, IDLE_MODE, CHARGE_MODE, DE_ARM_KICK,
                                            KICK_READY, DE_ARM_DAMP, DAMP_READY)
from hardware.kicker import NO_KICKER_ACTION, ACT_FIRE_PW, ACT_START_PWM, ACT_STOP_PWM


class MainLoop:
    """Ties the board, the state machines, CAN and the USB console together."""
    def __init__(self, board, constants):
        self.board = board
        self.constants = constants
        now_ms = utime.ticks_ms()
        self._boot_time = now_ms
        self.power = PowerStage(constants, board.charge, board.not_discharge, board.kicker, board.chipper, now_ms)
        self.charge = ChargeSM(constants, now_ms)

        # before the beam interrupt starts, it calls its Assign Kick
        self.mode = ModeSM(constants, now_ms)

        self.battery = sensors.BatteryMonitor(constants)
        self.shell = sensors.ShellMonitor(constants)

        # chart page 1: ready, CAN Receive, CAN Send
        self.supervisor = Supervisor(constants, board.can, now_ms)

        # EV_SHELL_READING when the Pi turns the monitor on or off
        self._prev_shell_monitor_on = self.supervisor.shell_monitor_on

        self._prev_shell_reading = sensors.SHELL_NOT_READ_YET

        # Heartbeat (sensors): EV_SHELL_READING into Heartbeat OK, EV_HEARTBEAT_LOST into Heartbeat Lost
        self._prev_heartbeat_ok = False

        self.mode_inputs = ModeInputs()

        self.charge_inputs = ChargeInputs()

        # ---- sensor readings
        self.HV_voltage = 0.0
        self.voltage_5V = 0.0
        self._prev_time_HV = now_ms
        self._prev_time_batt = utime.ticks_add(now_ms, -constants.BATT_SAMPLE_MS)
        self._prev_time_shell = utime.ticks_add(now_ms, -constants.SHELL_SAMPLE_MS)

        # Both belong to CAN Receive, so they are in supervisor.py

        self.done_latch = sensors.DoneLatch(board.done)

        # when the charger went Disabled; None while it isn't, and the LED shows the beam
        self._disabled_time_ms = None

        # ---- Break-beam (sensors): the interrupt hands beam_on to the mode machine's Assign Kick. Never stopped
        self._beam_on_level = 0 if constants.BEAM_ACTIVE_LOW else 1
        self.beam_on = False
        board.beam.irq(trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING, handler=self._breakbeam_handler)

        # ---- reporting
        # CAN Send is in supervisor.py, and the seq numbers are dropped

        self.telemetry_period_ms = constants.USB_TELEMETRY_PERIOD_MS
        self._prev_time_telemetry = now_ms

        # when the last scheduled garbage collection ran
        self._prev_time_gc = now_ms
        self.slowest_loop_us = 0
        self._slowest_loop_so_far_us = 0

        self.wdt = None

        # a bench dry fire pulses the kicker in Idle on purpose until this tick
        self.dry_fire_until = None

        # a dry fire's action waits here for one pass, so the power stage checks it
        self.dry_fire_action = NO_KICKER_ACTION
        self.console = None
        if constants.USB_CONSOLE_ENABLED:
            self.console = console.Console(constants, self)

        self.supervisor.queue_event(P.EV_BOOT, board.reset_cause, 0, constants.FW_VERSION_CODE)
        # the power stage sends F_DRIVER_SELFTEST on the first pass; this is only the USB line
        if not board.kicker.ok:
            self._log("kicker self-test failed: " + board.kicker.selftest_msg)

        if not board.chipper.ok:
            self._log("chipper self-test failed: " + board.chipper.selftest_msg)

        if not board.can.ok:
            self.supervisor.queue_event(P.EV_FAULT, P.F_CAN_INIT, 0, 0)

            self._log("CAN: " + board.can.selftest_msg + " (USB console still works)")

    # ==================================================================== pin interrupts (kept tiny)
    def _breakbeam_handler(self, pin):
        """Read the beam and show it on the LED; the mode machine decides the kick."""
        self.beam_on = pin.value() == self._beam_on_level
        if self.board.led is not None and self._disabled_time_ms is None:
            self.board.led.value(1 if self.beam_on else 0)

        # Assign Kick, drawn once on the Mode sheet
        self.mode.assign_kick(self.beam_on)

    # ==================================================================== main loop pass
    def run_one_loop(self):
        """One pass of the main loop: read everything, update every state machine, drive the pins, report."""
        loop_start_us = utime.ticks_us()
        now_ms = utime.ticks_ms()
        board = self.board
        constants = self.constants
        kicker = board.kicker

        # 0. Crash Check, first in the pass; b of any EV_FAULT this pass is the last HV reading
        self.power.crash_check(self.HV_voltage)

        # 1. sensors
        self._read_sensors(now_ms)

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

        charger_disabled = self.charge.charger_disabled == 1

        supervisor.update_ready(battery_ok, heartbeat_ok, shell_fault, charger_disabled)

        # CAN Receive (and USB console) frames
        self._poll_can()
        if self.console is not None:
            self.console.poll()

        # 3. Break-beam, the interrupt normally gets there first
        #    A ball already in the beam when the kick is armed makes no interrupt, so check here too
        self._breakbeam_handler(board.beam)

        # 4. mode machine
        mode_inputs = self.mode_inputs
        mode_inputs.ready = supervisor.ready

        # one command per pass, the rest wait in the supervisor
        if supervisor.commands:
            mode_inputs.command = supervisor.commands.pop(0)
        else:
            mode_inputs.command = None

        mode_inputs.HV_voltage = self.HV_voltage
        mode_inputs.done_state = board.done.value()
        mode_inputs.time_since_last_pulse_ms = kicker.time_since_last_pulse_ms(now_ms)
        mode_inputs.time_since_last_pulse_us = kicker.time_since_last_pulse_us(utime.ticks_us())
        self.mode.update_state(now_ms, mode_inputs)

        # 5. Kick/Chip Action (power stage), then the drivers keep their holds fed
        # a bench dry fire runs in Idle, whose stop PWM would end it at once; the checks still run
        dry_fire_running = self.dry_fire_until is not None and utime.ticks_diff(self.dry_fire_until, now_ms) > 0
        dry_fire_queued = self.dry_fire_action is not NO_KICKER_ACTION
        if dry_fire_queued:
            # handed on once, then the hold runs on its own
            kicker_action = self.dry_fire_action
            self.dry_fire_action = NO_KICKER_ACTION
        elif dry_fire_running:
            kicker_action = NO_KICKER_ACTION
        else:
            kicker_action = self.mode.kicker_action

        self.power.run_actions(kicker_action)
        kicker.service()
        board.chipper.service()

        # 6. DONE latch, charge machine, then the pins
        # the reset is in sensors.DoneLatch
        self.done_latch.update(self.power.charge_on)

        charge_inputs = self.charge_inputs

        charge_inputs.battery_ok = 1 if self.battery.ok else 0

        charge_inputs.chg_stop_mode_ctrl = self.mode.chg_stop_mode_ctrl
        charge_inputs.chg_hold_mode_ctrl = self.mode.chg_hold_mode_ctrl
        charge_inputs.done_state = board.done.value()
        charge_inputs.done_latched = self.done_latch.latched
        charge_inputs.charge_on = 1 if self.power.charge_on else 0
        charge_inputs.HV_voltage = self.HV_voltage
        self.charge.update_state(now_ms, charge_inputs)

        self.power.apply(self.charge.charge_req, self.charge.discharge_req)

        # the fault code on the LED once the charger is Disabled
        self._fault_led(now_ms)

        # 7. report, watchdog
        self._forward_events()
        self._report(now_ms)
        self._watchdog(now_ms)

        # the collection pause only lands while the kicker is quiet
        self._collect_garbage_if_quiet(now_ms)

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
            self.shell.update(sensors.shell_volts(constants, shell_raw))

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

        self.supervisor.receive_frame(can_id, data, now_ms)

    # ==================================================================== reporting
    def _shell_event(self):
        """Tell the Pi what the reed switch says, and whether the board acts on it."""
        shell_millivolts = int(self.shell.average_voltage * 1000)
        shell_monitor_on = 1 if self.supervisor.shell_monitor_on else 0
        self.supervisor.queue_event(P.EV_SHELL_READING, self.shell.reading, shell_millivolts, shell_monitor_on)

    def _forward_events(self):
        """Queue every machine's events for CAN Send, in page order: sensors, mode, charge."""
        supervisor = self.supervisor

        # sensors page, Heartbeat: an event only when heartbeat_ok changes
        heartbeat_ok = supervisor.heartbeat_ok
        if heartbeat_ok and not self._prev_heartbeat_ok:
            # into Heartbeat OK: a (re)started Pi learns whether the shell monitor is on
            self._shell_event()
        elif self._prev_heartbeat_ok and not heartbeat_ok:
            # into Heartbeat Lost, never at boot (Waiting for Pi)
            # gaps tell a flaky link from a clean drop; HV says if the bank was charged
            HV_tenths = int(self.HV_voltage * 10)
            supervisor.queue_event(P.EV_HEARTBEAT_LOST, supervisor.hb_gaps, HV_tenths, 0)

        self._prev_heartbeat_ok = heartbeat_ok

        # sensors page: a new shell reading, or the Pi turned the monitor on or off
        shell_reading_changed = self.shell.reading != self._prev_shell_reading
        shell_monitor_changed = supervisor.shell_monitor_on != self._prev_shell_monitor_on
        if shell_reading_changed or shell_monitor_changed:
            self._prev_shell_reading = self.shell.reading
            self._prev_shell_monitor_on = supervisor.shell_monitor_on
            self._shell_event()

        # each event output lasts one pass (a one-pass state), so it is sent once
        self._queue_machine_event(self.mode.event)
        self._queue_machine_event(self.charge.event)

        # the power stage's fault: sent this pass, the Crash Check raises next pass
        self._queue_machine_event(self.power.event)

    def _queue_machine_event(self, machine_event):
        """One machine's event output, None = no event this pass."""
        if machine_event is not None:
            event_code, value_a, value_b, value_c = machine_event
            self.supervisor.queue_event(event_code, value_a, value_b, value_c)

    def _report(self, now_ms):
        """CAN Send (supervisor), then telemetry to USB."""
        supervisor = self.supervisor

        # FL_ARMED: the mode machine's armed
        armed = self.mode.armed == 1
        flags = supervisor.status_flags(self.power.charge_on, self.power.dischg_on, self.HV_voltage,
                                        armed, self.beam_on)

        # STATUS byte 0: which sheet, not the state
        supervisor.can_send(now_ms, self.mode.status_mode(), flags, self.HV_voltage)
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

        mode = self.mode
        console.write("T t=%d mode=%s mnum=%d chg=%s hv=%.1f vb=%.2f v5=%.2f done=%d beam=%d ch=%d nd=%d "
                      "kp=%d armed=%d assigned=%d duty=%.2f fault=%d kicks=%d ab=%d ur=%d rx=%d txe=%d "
                      "hbgap=%d lp=%d vs=%.2f shell=%d shchk=%d shflip=%d" % (
                          now_ms, mode.state_name(), mode.status_mode(), self.charge.state_name(),
                          self.HV_voltage, self.battery.voltage, self.voltage_5V, self.board.done.value(),
                          1 if self.beam_on else 0, 1 if self.power.charge_on else 0,
                          0 if self.power.dischg_on else 1, kicker.pin_level(),
                          mode.armed, mode.kick_assigned, mode.adjusted_duty, self.supervisor.latest_fault,
                          kicker.pulses, kicker.aborts, kicker.underruns,
                          self.supervisor.frames_recognised, self.board.can.tx_errors,
                          self.supervisor.hb_gaps, self.slowest_loop_us, self.shell.average_voltage,
                          self.shell.reading, 1 if self.supervisor.shell_monitor_on else 0, self.shell.flips))

    def print_info(self):
        """Firmware version and boot self-test results on USB."""
        board = self.board
        # int= shows whether CAN receive uses the INT pin
        self._log("fw=%s reset_cause=%d kicker=%s (%s) can=%s (%s) int=%s sys_hz=%d wdt=%s" % (
            self.constants.FW_VERSION, board.reset_cause, board.kicker.ok, board.kicker.selftest_msg,
            board.can.ok, board.can.selftest_msg, board.can.int_pin_works, board.kicker.sys_hz,
            self.wdt is not None))

    def _log(self, message):
        """One log line on USB."""
        console.write("L " + message)

    # ==================================================================== garbage collection
    def _collect_garbage_if_quiet(self, now_ms):
        """gc.collect() every GC_QUIET_PERIOD_MS while no kick or damp is under way."""
        mode_state = self.mode.state
        mode_sheet = mode_state <= CHARGE_MODE
        kick_idle = mode_state == DE_ARM_KICK or mode_state == KICK_READY
        damp_idle = mode_state == DE_ARM_DAMP or mode_state == DAMP_READY
        kicker_quiet = (mode_sheet or kick_idle or damp_idle) and not self.board.kicker.pwm_running
        time_since_gc = utime.ticks_diff(now_ms, self._prev_time_gc)

        # MicroPython's own collection stays on, the floor if a hold runs long
        if kicker_quiet and time_since_gc >= self.constants.GC_QUIET_PERIOD_MS:
            gc.collect()

            # timed from the end, so the pause isn't counted in the period
            self._prev_time_gc = utime.ticks_ms()

    # the charge faults' blink; a crash blinks from main.py
    # ==================================================================== fault LED
    def _fault_led(self, now_ms):
        """Charger Disabled: the CAN LED blinks the fault code with a lit pause (a crash's is dark)."""
        charger_disabled = self.charge.charger_disabled == 1
        if not charger_disabled:
            self._disabled_time_ms = None
        elif self._disabled_time_ms is None:
            # the pattern starts from the top, so the first round is whole
            self._disabled_time_ms = now_ms

        # a dry run's LED belongs to the kicker's PIO
        if self._disabled_time_ms is not None and self.board.led is not None:
            time_disabled_ms = utime.ticks_diff(now_ms, self._disabled_time_ms)
            fault_code = self.supervisor.latest_fault
            self.board.led.value(fault_blink_level(fault_code, time_disabled_ms, 1, self.constants))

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
            loop_healthy = time_since_HV <= constants.HV_STALE_MS
            if loop_healthy:
                self.wdt.feed()

    # ==================================================================== bench dry fire
    def dry_fire(self, dry_fire_type, dry_fire_args):
        """Fire the kicker with no energy behind it: board idle, bank dumped below DRY_FIRE_MAX_V."""
        bank_empty = self.HV_voltage <= self.constants.DRY_FIRE_MAX_V

        # Not Ready and Idle Mode never fire, so nothing else pulses the kicker
        mode_state = self.mode.state
        board_idle = mode_state == NOT_READY or mode_state == IDLE_MODE
        board_safe = board_idle and self.power.dischg_on and bank_empty

        if dry_fire_type == "abort":
            # a stop PWM, so the power stage runs its stop check
            self.dry_fire_action = (ACT_STOP_PWM,)
            self.dry_fire_until = None
            self._log("dry abort queued")
        elif not board_safe:
            self._log("dry fire refused: needs the board idle and HV <= %.1f V" % self.constants.DRY_FIRE_MAX_V)
        elif dry_fire_type == "kick":
            now_ms = utime.ticks_ms()
            pulse_width_us = int(dry_fire_args[0])
            self.dry_fire_until = utime.ticks_add(now_ms, self.constants.DRY_FIRE_MARGIN_MS)
            self.dry_fire_action = (ACT_FIRE_PW, pulse_width_us)
            self._log("dry kick queued")
        elif dry_fire_type == "pwm":
            now_ms = utime.ticks_ms()
            pwm_freq = int(dry_fire_args[0])
            duty_percent = float(dry_fire_args[1])
            duration_ms = int(dry_fire_args[2])
            self.dry_fire_until = utime.ticks_add(now_ms, duration_ms + self.constants.DRY_FIRE_MARGIN_MS)
            self.dry_fire_action = (ACT_START_PWM, pwm_freq, duty_percent, duration_ms * 1000)
            self._log("dry pwm queued")
