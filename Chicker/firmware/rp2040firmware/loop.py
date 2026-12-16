# Wires the board, the state machines, the power stage and the kicker together.
#
# /* CHANGED: one mode machine did the kick and damp, and a bridge fed it the supervisor's values */
# One main-loop pass (run_one_loop), always in this order:
#   1. read the sensors (HV every pass, shell every 10 ms, battery every 500 ms)
#   2. supervisor's Ready line, then CAN Receive: recognised frames restart the heartbeat timer,
#      commands wait for the mode machine
#   3. Break-beam, once per pass: Assign Kick on the Mode sheet
#   4. mode machine (Mode, Kick and Damp sheets), one command per pass from the supervisor
#   5. Run the mode machine's kicker action, then service the hold
#   6. DONE latch, charge machine, then the power stage drives CHARGE / ~DISCHARGE
#   7. supervisor's CAN Send (EVENT / STATUS frames), USB telemetry, feed the watchdog
# The only place signals move between machines, only those in the overview. No machine touches a pin.
# /* END ========================== */

import gc
import utime
from machine import Pin
from comms import protocol as P
from hardware import sensors
from comms import console
from hardware.power_stage import PowerStage
# /* NEW: the fault code on the LED while the charger is Disabled */
from hardware.board import fault_blink_level
# /* END ========================== */
# /* CHANGED: charge_sm was one file, now a folder like kick and damp */
from state_machines.charge_sm.charge_sm import ChargeSM, ChargeInputs
# /* END ========================== */
# /* NEW ========================== */
from supervisor import Supervisor
# /* END ========================== */
# /* CHANGED: the old mode machine and its ACT_ actions */
# /* CHANGED: Mode, Kick and Damp merged into one machine; quiet states for the garbage collection */
from state_machines.mode_sm.mode_sm import (ModeSM, ModeInputs, NOT_READY, IDLE_MODE, CHARGE_MODE, DE_ARM_KICK,
                                            KICK_READY, DE_ARM_DAMP, DAMP_READY)
# /* END ========================== */
# /* CHANGED: ACT_ABORT removed, no machine sent it */
from hardware.kicker import ACT_NONE, ACT_FIRE_PW, ACT_START_PWM, ACT_RENEW_PWM, ACT_SET_DUTY, ACT_STOP_PWM
# /* END ========================== */
# /* END ========================== */

# /* CHANGED: COMMAND_QUEUE_MAX moved to supervisor.py, NO_FRAME_YET_MS no longer needed */
# /* END ========================== */


# /* CHANGED: app.py is now loop.py, App is MainLoop */
class MainLoop:
    """Ties the board, the state machines, CAN and the USB console together."""
# /* END ========================== */
    def __init__(self, board, constants):
        self.board = board
        self.constants = constants
        now_ms = utime.ticks_ms()
        self._boot_time = now_ms
        self.power = PowerStage(constants, board.charge, board.not_discharge, now_ms)
        self.charge = ChargeSM(constants, now_ms)

        # /* CHANGED: Kick and Damp were their own machines */
        # before the beam interrupt starts, it calls its Assign Kick
        self.mode = ModeSM(constants, now_ms)
        # /* END ========================== */

        self.battery = sensors.BatteryMonitor(constants)
        self.shell = sensors.ShellMonitor(constants, now_ms)

        # /* CHANGED: shell_check_enabled lived here, now supervisor.shell_monitor_on */
        # chart page 1: ready, CAN Receive, CAN Send
        self.supervisor = Supervisor(constants, board.can, now_ms)

        # EV_SHELL_READING when the Pi turns the monitor on or off
        self._prev_shell_monitor_on = self.supervisor.shell_monitor_on
        # /* END ========================== */

        self._prev_shell_reading = sensors.SHELL_NOT_READ_YET

        # /* CHANGED: also for EV_HEARTBEAT_LOST, sent by the old mode machine */
        # Heartbeat (sensors): EV_SHELL_READING into Heartbeat OK, EV_HEARTBEAT_LOST into Heartbeat Lost
        self._prev_heartbeat_ok = False
        # /* END ========================== */

        self.mode_inputs = ModeInputs()

        # /* CHANGED: KickInputs and DampInputs removed, one machine */
        # /* END ========================== */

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

        # /* CHANGED: the DONE latch moved to sensors.py, the charge chart has it from hardware sensors */
        self.done_latch = sensors.DoneLatch(board.done)
        # /* END ========================== */

        # /* NEW: before the beam interrupt, which reads it */
        # when the charger went Disabled; None while it isn't, and the LED shows the beam
        self._disabled_time_ms = None
        # /* END ========================== */

        # ---- Break-beam (sensors): the interrupt assigns the kick itself, as at RoboCup. Never stopped
        self._beam_on_level = 0 if constants.BEAM_ACTIVE_LOW else 1
        self.beam_on = False
        board.beam.irq(trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING, handler=self._breakbeam_handler)

        # ---- reporting
        # /* CHANGED: seq numbers, STATUS timing and frames_accepted were here */
        # CAN Send is in supervisor.py, and the seq numbers are dropped
        # /* END ========================== */

        self.telemetry_period_ms = constants.USB_TELEMETRY_PERIOD_MS
        self._prev_time_telemetry = now_ms

        # /* NEW: when the last scheduled garbage collection ran */
        self._prev_time_gc = now_ms
        # /* END ========================== */
        self.slowest_loop_us = 0
        self._slowest_loop_so_far_us = 0

        self.wdt = None

        # a bench dry fire pulses the kicker in Idle on purpose until this tick
        self.dry_fire_until = None
        self.console = None
        if constants.USB_CONSOLE_ENABLED:
            self.console = console.Console(constants, self)

        # /* CHANGED: sent straight away, now queued for the first CAN Send */
        # /* CHANGED: FW version moved from b to c, b kept for HV */
        self.supervisor.queue_event(P.EV_BOOT, board.reset_cause, 0, constants.FW_VERSION_CODE)
        # /* END ========================== */
        if not board.kicker.ok:
            # Not on the charts: a kicker that fails its boot self-test refuses every pulse. Tell the Pi.
            # /* CHANGED: renumbered, was F_KICKER_SELFTEST */
            self.supervisor.queue_event(P.EV_FAULT, P.F_DRIVER_SELFTEST, 0, 0)
            # /* END ========================== */
            self._log("kicker self-test failed: " + board.kicker.selftest_msg)

        if not board.can.ok:
            self.supervisor.queue_event(P.EV_FAULT, P.F_CAN_INIT, 0, 0)
        # /* END ========================== */

            self._log("CAN: " + board.can.selftest_msg + " (USB console still works)")

    # ==================================================================== pin interrupts (kept tiny)
    def _breakbeam_handler(self, pin):
        """Ball in the beam: LED on, and assign the kick if armed."""
        self.beam_on = pin.value() == self._beam_on_level
        # /* CHANGED: in Disabled the LED blinks the fault code instead */
        if self.board.led is not None and self._disabled_time_ms is None:
            self.board.led.value(1 if self.beam_on else 0)
        # /* END ========================== */

        # /* CHANGED: was the old mode machine's update_breakbeam, then Kick's and Damp's */
        # Assign Kick, drawn once on the Mode sheet
        self.mode.assign_kick(self.beam_on)
        # /* END ========================== */

    # ==================================================================== main loop pass
    def run_one_loop(self):
        """One pass of the main loop: read everything, update every state machine, drive the pins, report."""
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

        # /* CHANGED: was chg_disable_chip_level */
        charger_disabled = self.charge.charger_disabled == 1
        # /* END ========================== */

        supervisor.update_ready(battery_ok, heartbeat_ok, shell_fault, charger_disabled)
        # /* END ========================== */

        # CAN Receive (and USB console) frames
        self._poll_can()
        if self.console is not None:
            self.console.poll()

        # 3. Break-beam, the interrupt normally gets there first
        #    A ball already in the beam when the kick is armed makes no interrupt, so check here too
        self._breakbeam_handler(board.beam)

        # /* CHANGED: the old mode machine took the sensors itself, and a bridge rejected what it refused */
        # /* CHANGED: one machine now, Kick and Damp were separate */
        # /* CHANGED: pwm_running removed, the machine keeps damp_active itself */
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

        # 5. Run kicker actions (kicker driver)
        # a bench dry fire runs in Idle, whose stop PWM would end it at once
        dry_fire_running = self.dry_fire_until is not None and utime.ticks_diff(self.dry_fire_until, now_ms) > 0
        if not dry_fire_running:
            self._run_kicker_action(self.mode.kicker_action)

        kicker.service()
        # /* END ========================== */

        # 6. DONE latch, charge machine, then the pins
        # /* CHANGED: the reset is in sensors.DoneLatch */
        self.done_latch.update(self.power.charge_on)
        # /* END ========================== */

        charge_inputs = self.charge_inputs

        # /* CHANGED: was chg_ok */
        charge_inputs.battery_ok = 1 if self.battery.ok else 0
        # /* END ========================== */

        charge_inputs.chg_stop_mode_ctrl = self.mode.chg_stop_mode_ctrl
        charge_inputs.chg_hold_mode_ctrl = self.mode.chg_hold_mode_ctrl
        charge_inputs.done_state = board.done.value()
        # /* CHANGED: read from sensors.DoneLatch */
        charge_inputs.done_latched = self.done_latch.latched
        # /* END ========================== */
        # /* CHANGED: was charge_pin, the charge chart's name */
        charge_inputs.charge_on = 1 if self.power.charge_on else 0
        # /* END ========================== */
        charge_inputs.HV_voltage = self.HV_voltage
        self.charge.update_state(now_ms, charge_inputs)

        # /* CHANGED: renamed requests */
        self.power.apply(self.charge.charge_req, self.charge.discharge_req, now_ms)
        # /* END ========================== */

        # /* NEW: the fault code on the LED once the charger is Disabled */
        self._fault_led(now_ms)
        # /* END ========================== */

        # 7. report, watchdog
        self._forward_events()
        self._report(now_ms)
        self._watchdog(now_ms)

        # /* NEW: the collection pause only lands while the kicker is quiet */
        self._collect_garbage_if_quiet(now_ms)
        # /* END ========================== */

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

    # /* CHANGED: was a list of the old mode machine's actions, now one kicker_action per machine */
    # ==================================================================== Run kicker actions (kicker driver)
    def _run_kicker_action(self, kicker_action):
        """Do one machine's kicker_action this pass. A failed one sends EV_FAULT."""
        kicker = self.board.kicker
        action_type = kicker_action[0]
        if action_type == ACT_NONE:
            # nothing asked this pass
            action_ok = True
        elif action_type == ACT_FIRE_PW:
            action_ok = kicker.fire(kicker_action[1])
        elif action_type == ACT_START_PWM:
            action_ok = kicker.start_pwm(kicker_action[1], kicker_action[2], kicker_action[3])
        elif action_type == ACT_RENEW_PWM:
            action_ok = kicker.renew_pwm(kicker_action[1])
        elif action_type == ACT_SET_DUTY:
            # never fails, ignored with no hold running
            kicker.set_duty(kicker_action[1])
            action_ok = True
        elif action_type == ACT_STOP_PWM:
            action_ok = kicker.stop_pwm()
        # /* CHANGED: the ACT_ABORT branch removed, no machine sent it */
        # /* END ========================== */
        else:
            # firmware bug: an action with no branch here, tell the Pi
            action_ok = False

        if not action_ok:
            # /* CHANGED: ACT_ABORT removed */
            # stop PWM? Only it fails because the pin stayed high
            # /* CHANGED: the new codes, until the power stage takes these checks over */
            if action_type == ACT_STOP_PWM:
                fault = P.F_STUCK_HIGH_AFTER_STOP
            else:
                # the driver refuses only after its boot self-test failed
                fault = P.F_DRIVER_SELFTEST
            # /* END ========================== */
            # /* END ========================== */

            self._log("kicker refused action %d" % action_type)

            # b = which action, the supervisor keeps a in STATUS byte 3
            self.supervisor.queue_event(P.EV_FAULT, fault, action_type, 0)
    # /* END ========================== */

    # ==================================================================== reporting
    # /* CHANGED: _event, status_flags and the STATUS frame moved to supervisor.py (CAN Send) */
    def _shell_event(self):
        """Tell the Pi what the reed switch says, and whether the board acts on it."""
        shell_millivolts = int(self.shell.average_voltage * 1000)
        shell_monitor_on = 1 if self.supervisor.shell_monitor_on else 0
        self.supervisor.queue_event(P.EV_SHELL_READING, self.shell.reading, shell_millivolts, shell_monitor_on)

    # /* CHANGED: mode and charge kept event lists, now each machine has one event output */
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
            # /* CHANGED: was 0, 0, 0 */
            # gaps tell a flaky link from a clean drop; HV says if the bank was charged
            HV_tenths = int(self.HV_voltage * 10)
            supervisor.queue_event(P.EV_HEARTBEAT_LOST, supervisor.hb_gaps, HV_tenths, 0)
            # /* END ========================== */

        self._prev_heartbeat_ok = heartbeat_ok

        # sensors page: a new shell reading, or the Pi turned the monitor on or off
        shell_reading_changed = self.shell.reading != self._prev_shell_reading
        shell_monitor_changed = supervisor.shell_monitor_on != self._prev_shell_monitor_on
        if shell_reading_changed or shell_monitor_changed:
            self._prev_shell_reading = self.shell.reading
            self._prev_shell_monitor_on = supervisor.shell_monitor_on
            self._shell_event()

        # each event output lasts one pass (a one-pass state), so it is sent once
        # /* CHANGED: was Kick's then Damp's */
        self._queue_machine_event(self.mode.event)
        # /* END ========================== */
        self._queue_machine_event(self.charge.event)

    def _queue_machine_event(self, machine_event):
        """One machine's event output, None = no event this pass."""
        if machine_event is not None:
            event_code, value_a, value_b, value_c = machine_event
            self.supervisor.queue_event(event_code, value_a, value_b, value_c)
    # /* END ========================== */

    def _report(self, now_ms):
        """CAN Send (supervisor), then telemetry to USB."""
        supervisor = self.supervisor

        # /* CHANGED: was Kick's or Damp's armed, and byte 0 the old mode state */
        # FL_ARMED: the mode machine's armed
        armed = self.mode.armed == 1
        flags = supervisor.status_flags(self.power.charge_on, self.power.discharging, self.HV_voltage,
                                        armed, self.beam_on)

        # STATUS byte 0: which sheet, not the state
        supervisor.can_send(now_ms, self.mode.status_mode(), flags, self.HV_voltage)
        # /* END ========================== */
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

        # /* CHANGED: mode=state/mode number; armed, assigned, duty and fault came from the old mode / charge */
        # /* CHANGED: kick= and damp= removed, mode= names every state; mnum= is STATUS byte 0 */
        mode = self.mode
        console.write("T t=%d mode=%s mnum=%d chg=%s hv=%.1f vb=%.2f v5=%.2f done=%d beam=%d ch=%d nd=%d "
                      "kp=%d armed=%d assigned=%d duty=%.2f fault=%d kicks=%d ab=%d ur=%d rx=%d txe=%d "
                      "hbgap=%d lp=%d vs=%.2f shell=%d shchk=%d shflip=%d" % (
                          now_ms, mode.state_name(), mode.status_mode(), self.charge.state_name(),
                          self.HV_voltage, self.battery.voltage, self.voltage_5V, self.board.done.value(),
                          1 if self.beam_on else 0, 1 if self.power.charge_on else 0,
                          0 if self.power.discharging else 1, kicker.pin_level(),
                          mode.armed, mode.kick_assigned, mode.adjusted_duty, self.supervisor.latest_fault,
                          # /* END ========================== */
                          kicker.pulses, kicker.aborts, kicker.underruns,
                          # /* CHANGED: these three were the main loop's, now the supervisor's */
                          self.supervisor.frames_recognised, self.board.can.tx_errors,
                          self.supervisor.hb_gaps, self.slowest_loop_us, self.shell.average_voltage,
                          self.shell.reading, 1 if self.supervisor.shell_monitor_on else 0, self.shell.flips))
                          # /* END ========================== */

    def print_info(self):
        """Firmware version and boot self-test results on USB."""
        board = self.board
        # /* CHANGED: int= shows whether CAN receive uses the INT pin */
        self._log("fw=%s reset_cause=%d kicker=%s (%s) can=%s (%s) int=%s sys_hz=%d wdt=%s" % (
            self.constants.FW_VERSION, board.reset_cause, board.kicker.ok, board.kicker.selftest_msg,
            board.can.ok, board.can.selftest_msg, board.can.int_pin_works, board.kicker.sys_hz,
            self.wdt is not None))
        # /* END ========================== */

    def _log(self, message):
        """One log line on USB."""
        console.write("L " + message)

    # /* NEW ========================== */
    # ==================================================================== garbage collection
    def _collect_garbage_if_quiet(self, now_ms):
        """gc.collect() every GC_QUIET_PERIOD_MS while no kick or damp is under way."""
        # /* CHANGED: was Kick's and Damp's idle states */
        mode_state = self.mode.state
        mode_sheet = mode_state <= CHARGE_MODE
        kick_idle = mode_state == DE_ARM_KICK or mode_state == KICK_READY
        damp_idle = mode_state == DE_ARM_DAMP or mode_state == DAMP_READY
        kicker_quiet = (mode_sheet or kick_idle or damp_idle) and not self.board.kicker.pwm_running
        # /* END ========================== */
        time_since_gc = utime.ticks_diff(now_ms, self._prev_time_gc)

        # MicroPython's own collection stays on, the floor if a hold runs long
        if kicker_quiet and time_since_gc >= self.constants.GC_QUIET_PERIOD_MS:
            gc.collect()

            # timed from the end, so the pause isn't counted in the period
            self._prev_time_gc = utime.ticks_ms()
    # /* END ========================== */

    # /* NEW: the charge faults' blink; a crash blinks from main.py */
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
    # /* END ========================== */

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

        # /* CHANGED: was the old mode machine's idle_like() */
        # Not Ready and Idle Mode never fire, so nothing else pulses the kicker
        mode_state = self.mode.state
        board_idle = mode_state == NOT_READY or mode_state == IDLE_MODE
        board_safe = board_idle and self.power.discharging and bank_empty
        # /* END ========================== */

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
