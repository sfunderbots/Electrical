# Wires the board, the state machines, the power stage and the kicker together.
#
# /* CHANGED: one mode machine did the kick and damp, and a bridge fed it the supervisor's values */
# One main-loop pass (run_one_loop), always in this order (docs/chart-checklists/0-overview.md):
#   1. read the sensors (HV every pass, shell every 10 ms, battery every 500 ms)
#   2. supervisor's Ready line, then CAN Receive: recognised frames restart the heartbeat timer,
#      commands wait for the mode machine
#   3. Break-beam, once per pass: Assign Kick on the Kick and Damp pages
#   4. mode machine (one command per pass from the supervisor), then Kick, then Damp
#   5. Run kicker actions, Kick's then Damp's, then service the hold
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
# /* CHANGED: charge_sm was one file, now a folder like kick and damp */
from state_machines.charge_sm.charge_sm import ChargeSM, ChargeInputs
# /* END ========================== */
# /* NEW ========================== */
from supervisor import Supervisor
# /* END ========================== */
# /* CHANGED: the old mode machine and its ACT_ actions */
from state_machines.mode_sm import ModeSM, ModeInputs, NOT_READY, IDLE_MODE
# /* CHANGED: idle states added, for the garbage collection timing */
from state_machines.kick_sm.kick_sm import KickSM, KickInputs, DE_ARM_KICK, READY as KICK_READY
from state_machines.damp_sm.damp_sm import DampSM, DampInputs, DE_ARM_DAMP, READY as DAMP_READY
# /* END ========================== */
from hardware.kicker import (ACT_NONE, ACT_FIRE_PW, ACT_START_PWM, ACT_RENEW_PWM, ACT_SET_DUTY, ACT_STOP_PWM,
                             ACT_ABORT)
# /* END ========================== */

# /* CHANGED: COMMAND_QUEUE_MAX moved to supervisor.py, NO_FRAME_YET_MS no longer needed */
# /* END ========================== */


class App:
    """Ties the board, the state machines, CAN and the USB console together."""
    def __init__(self, board, constants):
        self.board = board
        self.constants = constants
        now_ms = utime.ticks_ms()
        self._boot_time = now_ms
        self.power = PowerStage(constants, board.charge, board.not_discharge, now_ms)
        self.charge = ChargeSM(constants, now_ms)
        self.mode = ModeSM(constants, now_ms)

        # /* NEW ========================== */
        # before the beam interrupt starts, it calls their Assign Kick
        self.kick = KickSM(constants, now_ms)
        self.damp = DampSM(constants, now_ms)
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
        # Heartbeat (page 6): EV_SHELL_READING into Heartbeat OK, EV_HEARTBEAT_LOST into Heartbeat Lost
        self._prev_heartbeat_ok = False
        # /* END ========================== */

        self.mode_inputs = ModeInputs()

        # /* NEW ========================== */
        self.kick_inputs = KickInputs()
        self.damp_inputs = DampInputs()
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

        # ---- "done == 1, latched" (charge element 8). On a full bank DONE can pulse for less than one loop
        #      pass, so the DONE pin interrupt catches it. Reset in run_one_loop while CHARGE is low.
        self._done_latched = 0
        board.done.irq(trigger=Pin.IRQ_RISING, handler=self._done_latch_irq)

        # ---- Break-beam (page 6): the interrupt assigns the kick itself, as at RoboCup. Never stopped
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

        # /* CHANGED: was the old mode machine's update_breakbeam */
        # Assign Kick on the Kick page, then the Damp page. Each checks its own armed
        self.kick.assign_kick(self.beam_on)
        self.damp.assign_kick(self.beam_on)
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
        # 4. mode machine, then Kick and Damp in the same pass
        mode_inputs = self.mode_inputs
        mode_inputs.ready = supervisor.ready

        # one command per pass, the rest wait in the supervisor
        if supervisor.commands:
            mode_inputs.command = supervisor.commands.pop(0)
        else:
            mode_inputs.command = None

        mode_inputs.pwm_running = kicker.pwm_running

        # Kick and Damp run after the mode machine, so it sees their last pass
        mode_inputs.kick_wants_chg_hold = self.kick.kick_wants_chg_hold
        mode_inputs.damp_wants_chg_hold = self.damp.damp_wants_chg_hold
        self.mode.update_state(now_ms, mode_inputs)

        # read once, so Kick and Damp see the same values
        done_state = board.done.value()
        time_since_last_pulse_ms = kicker.time_since_last_pulse_ms(now_ms)

        kick_inputs = self.kick_inputs
        kick_inputs.kick_enable = self.mode.kick_enable
        kick_inputs.command = self.mode.command
        kick_inputs.HV_voltage = self.HV_voltage
        kick_inputs.done_state = done_state
        kick_inputs.time_since_last_pulse_ms = time_since_last_pulse_ms
        self.kick.update_state(now_ms, kick_inputs)

        now_us = utime.ticks_us()
        damp_inputs = self.damp_inputs
        damp_inputs.damp_enable = self.mode.damp_enable
        damp_inputs.command = self.mode.command
        damp_inputs.HV_voltage = self.HV_voltage
        damp_inputs.done_state = done_state
        damp_inputs.time_since_last_pulse_ms = time_since_last_pulse_ms
        damp_inputs.time_since_last_pulse_us = kicker.time_since_last_pulse_us(now_us)
        self.damp.update_state(now_ms, damp_inputs)

        # 5. Run kicker actions (page 7), in the order the machines asked
        self._run_kicker_action(self.kick.kicker_action)
        self._run_kicker_action(self.damp.kicker_action)
        kicker.service()
        # /* END ========================== */

        # 6. DONE latch, charge machine, then the pins
        # A new cycle starts when CHARGE goes high, so forget the old cycle's DONE while it is low
        if not self.power.charge_on:
            self._done_latched = 0

        charge_inputs = self.charge_inputs

        # /* CHANGED: was chg_ok */
        charge_inputs.battery_ok = 1 if self.battery.ok else 0
        # /* END ========================== */

        charge_inputs.chg_stop_mode_ctrl = self.mode.chg_stop_mode_ctrl
        charge_inputs.chg_hold_mode_ctrl = self.mode.chg_hold_mode_ctrl
        charge_inputs.done_state = board.done.value()
        charge_inputs.done_latched = self._done_latched
        charge_inputs.charge_pin = 1 if self.power.charge_on else 0
        charge_inputs.HV_voltage = self.HV_voltage
        self.charge.update_state(now_ms, charge_inputs)

        # /* CHANGED: renamed requests */
        self.power.apply(self.charge.charge_req, self.charge.discharge_req, now_ms)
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
    # ==================================================================== Run kicker actions (page 7)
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
        elif action_type == ACT_ABORT:
            action_ok = kicker.abort()
        else:
            # firmware bug: an action with no branch here, tell the Pi
            action_ok = False

        if not action_ok:
            # abort or stop PWM? Only those fail because the pin stayed high
            if action_type == ACT_ABORT or action_type == ACT_STOP_PWM:
                fault = P.F_KICKER_READBACK
            else:
                fault = P.F_KICKER_REFUSED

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
        """Queue every machine's events for CAN Send, in page order: sensors, kick, damp, charge."""
        supervisor = self.supervisor

        # sensors page, Heartbeat: an event only when heartbeat_ok changes
        heartbeat_ok = supervisor.heartbeat_ok
        if heartbeat_ok and not self._prev_heartbeat_ok:
            # into Heartbeat OK: a (re)started Pi learns whether the shell monitor is on
            self._shell_event()
        elif self._prev_heartbeat_ok and not heartbeat_ok:
            # into Heartbeat Lost, never at boot (Waiting for Pi)
            supervisor.queue_event(P.EV_HEARTBEAT_LOST, 0, 0, 0)

        self._prev_heartbeat_ok = heartbeat_ok

        # sensors page: a new shell reading, or the Pi turned the monitor on or off
        shell_reading_changed = self.shell.reading != self._prev_shell_reading
        shell_monitor_changed = supervisor.shell_monitor_on != self._prev_shell_monitor_on
        if shell_reading_changed or shell_monitor_changed:
            self._prev_shell_reading = self.shell.reading
            self._prev_shell_monitor_on = supervisor.shell_monitor_on
            self._shell_event()

        # each event output lasts one pass (a one-pass state), so it is sent once
        self._queue_machine_event(self.kick.event)
        self._queue_machine_event(self.damp.event)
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

        # /* CHANGED: was the old mode machine's armed */
        # FL_ARMED: Kick or Damp has armed = 1
        armed = self.kick.armed == 1 or self.damp.armed == 1
        flags = supervisor.status_flags(self.power.charge_on, self.power.discharging, self.HV_voltage,
                                        armed, self.beam_on)
        # /* END ========================== */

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

        # /* CHANGED: mode=state/mode number; armed, assigned, duty and fault came from the old mode / charge */
        armed = 1 if self.kick.armed == 1 or self.damp.armed == 1 else 0
        kick_assigned = 1 if self.kick.kick_assigned == 1 or self.damp.kick_assigned == 1 else 0
        console.write("T t=%d mode=%s kick=%s damp=%s chg=%s hv=%.1f vb=%.2f v5=%.2f done=%d beam=%d ch=%d nd=%d "
                      "kp=%d armed=%d assigned=%d duty=%.2f fault=%d kicks=%d ab=%d ur=%d rx=%d txe=%d "
                      "hbgap=%d lp=%d vs=%.2f shell=%d shchk=%d shflip=%d" % (
                          now_ms, self.mode.state_name(), self.kick.state_name(), self.damp.state_name(),
                          self.charge.state_name(),
                          self.HV_voltage, self.battery.voltage, self.voltage_5V, self.board.done.value(),
                          1 if self.beam_on else 0, 1 if self.power.charge_on else 0,
                          0 if self.power.discharging else 1, kicker.pin_level(),
                          armed, kick_assigned, self.damp.adjusted_duty, self.supervisor.latest_fault,
                          # /* END ========================== */
                          kicker.pulses, kicker.aborts, kicker.underruns,
                          # /* CHANGED: these three were app.py's, now the supervisor's */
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
        """gc.collect() every GC_QUIET_PERIOD_MS while Kick and Damp are idle."""
        kick_idle = self.kick.state == DE_ARM_KICK or self.kick.state == KICK_READY
        damp_idle = self.damp.state == DE_ARM_DAMP or self.damp.state == DAMP_READY
        kicker_quiet = kick_idle and damp_idle and not self.board.kicker.pwm_running
        time_since_gc = utime.ticks_diff(now_ms, self._prev_time_gc)

        # MicroPython's own collection stays on, the floor if a hold runs long
        if kicker_quiet and time_since_gc >= self.constants.GC_QUIET_PERIOD_MS:
            gc.collect()

            # timed from the end, so the pause isn't counted in the period
            self._prev_time_gc = utime.ticks_ms()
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
        # Kick and Damp are disabled in Not Ready and Idle Mode, so nothing else fires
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
