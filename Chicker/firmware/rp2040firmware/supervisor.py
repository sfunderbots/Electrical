# Supervisor, chart page 1: no states, only the Ready line and four flowcharts.
#
#   heartbeat_and_shell Heartbeat and Shell: heartbeat_ok, shell_fault and their events, every pass before Ready
#   update_ready        Ready: battery_ok && heartbeat_ok && !shell_fault && !charger_disabled && !power_disabled
#   receive_frame       CAN Receive: every frame from the Pi (or typed on the USB console)
#   send_reject_event   Send Reject Event: at most once per REJECT_EVENT_GAP_MS for the same CAN id and reason
#   can_send            CAN Send: every queued event, then STATUS if it is due
#
# Chart: flowcharts/fw-flowcharts/drawio/supervisor.drawio, tables in supervisor_tables.drawio. The inputs come
# from the sensors, the charge machine and the power stage, through loop.py. The outputs go to the mode machine
# (ready, commands) and to the Pi (EVENT and STATUS frames). It never touches a pin.

import utime
from comms import protocol as P
from comms import console
from hardware import sensors

# Code-only guard, not on the charts: a spamming Pi can't fill memory
COMMAND_QUEUE_MAX = 8


class Supervisor:
    """
    Decides if the board is ready, takes the Pi's frames, and sends events and STATUS back.

    Functions:
      1. heartbeat_and_shell: Heartbeat and Shell, every loop pass before Ready
      2. update_ready: the Ready line, every loop pass before CAN Receive
      3. receive_frame: CAN Receive, for every frame
      4. send_reject_event: tells the Pi a frame was not acted on
      5. queue_event: any machine's event, sent by CAN Send
      6. status_flags: STATUS byte 1
      7. can_send: CAN Send, every loop pass after every machine has run
    """
    def __init__(self, constants, can, now_ms):
        self.constants = constants
        self._can = can

        # ---- outputs to the mode machine
        self.ready = 0

        # commands waiting for the mode machine, oldest first, one handed over per loop pass
        self.commands = []

        # ---- set by Heartbeat and Shell, read by Ready and STATUS byte 1
        self.heartbeat_ok = False
        self.shell_fault = False

        # ---- set by the Pi's SHELL_MONITOR frame, lasts until reboot (start value 1)
        self.shell_monitor_on = constants.SHELL_MONITOR_ON_AT_BOOT

        # ---- heartbeat timer: None until the first recognised frame ("never started")
        self.heartbeat_time = None

        # ---- Heartbeat and Shell's last-pass values, for its "changed" diamonds
        self._last_heartbeat_ok = False
        self._last_shell_reading = sensors.SHELL_NOT_READ_YET
        self._last_shell_monitor_on = self.shell_monitor_on

        # code-only diagnostics, printed in the USB telemetry
        self.frames_recognised = 0
        self._prev_heartbeat_seq = None
        self.hb_gaps = 0
        self.hb_repeats = 0

        # ---- Send Reject Event: the last reject sent, None = none yet
        self._prev_reject = None
        self._prev_reject_time = now_ms

        # ---- CAN Send
        self._events = []

        # STATUS byte 3: the latest fault from any source, until reboot
        self.latest_fault = P.F_NONE
        self._prev_time_status = now_ms
        # -1 never matches, so the first pass always sends STATUS
        self._prev_status_mode = -1
        self._prev_status_flags = -1
        self._prev_status_fault = -1

    # ==================================================================== Heartbeat and Shell
    def heartbeat_and_shell(self, now_ms, shell_reading, shell_avg_voltage, HV_voltage):
        """Heartbeat and Shell: every pass, before Ready. Sets heartbeat_ok and shell_fault, asks for their events."""
        # voltages are sent in tenths of a volt (3.3 V = 33)
        HV_tenths = int(HV_voltage * 10)
        shell_tenths = int(shell_avg_voltage * 10)
        shell_monitor_on = 1 if self.shell_monitor_on else 0

        # ---- heartbeat timer never started?
        if self.heartbeat_time is None:
            self.heartbeat_ok = False
        else:
            time_since_heartbeat_ms = utime.ticks_diff(now_ms, self.heartbeat_time)
            self.heartbeat_ok = time_since_heartbeat_ms < self.constants.HEARTBEAT_TIMEOUT_MS

        # ---- shell_reading?
        if shell_reading == sensors.SHELL_IS_ON:
            self.shell_fault = False
        elif shell_reading == sensors.SHELL_IS_DISCONNECTED:
            # an unplugged reed gives no information, so it isn't a fault; the Pi is told instead
            self.shell_fault = False

            # only on the change, the chart runs every pass and would flood CAN
            if shell_reading != self._last_shell_reading:
                self.queue_event(P.EV_SHELL_FAILURE, shell_reading, shell_tenths, shell_monitor_on)
        else:
            # off, or not read yet: a fault only while the Pi has the monitor on
            self.shell_fault = self.shell_monitor_on

        # ---- heartbeat low to high: a (re)started Pi learns whether the shell monitor is on
        if self.heartbeat_ok and not self._last_heartbeat_ok:
            self.queue_event(P.EV_SHELL_READING, shell_reading, shell_tenths, shell_monitor_on)
            self.queue_event(P.EV_HEARTBEAT_ACQUIRED, 0, HV_tenths, 0)

        # ---- heartbeat high to low; gaps tell a flaky link from a clean drop, HV says if the bank was charged
        if not self.heartbeat_ok and self._last_heartbeat_ok:
            self.queue_event(P.EV_HEARTBEAT_LOST, self.hb_gaps, HV_tenths, 0)

        self._last_heartbeat_ok = self.heartbeat_ok

        # ---- a new shell reading, or the Pi turned the monitor on or off
        shell_reading_changed = shell_reading != self._last_shell_reading
        shell_monitor_changed = self.shell_monitor_on != self._last_shell_monitor_on
        if shell_reading_changed or shell_monitor_changed:
            self.queue_event(P.EV_SHELL_READING, shell_reading, shell_tenths, shell_monitor_on)

        self._last_shell_reading = shell_reading
        self._last_shell_monitor_on = self.shell_monitor_on

    # ==================================================================== Ready
    def update_ready(self, battery_ok, charger_disabled, power_disabled):
        """Ready line: every input must be good before the board takes commands or charges."""
        # power_disabled too: the Pi gets NOT_READY rejects, and the charge machine stops asking for CHARGE
        all_good = (battery_ok and self.heartbeat_ok and not self.shell_fault and not charger_disabled
                    and not power_disabled)
        self.ready = 1 if all_good else 0

    # ==================================================================== CAN Receive
    def receive_frame(self, can_id, data, now_ms):
        """CAN Receive: one frame from the Pi. Only recognised frames restart the heartbeat timer."""
        constants = self.constants

        # ID in the chicker block 0x2A0-0x2AF? Only the Pi sends there, so an unknown ID inside it is a Pi bug
        in_chicker_block = constants.CAN_ID_BLOCK_FIRST <= can_id <= constants.CAN_ID_BLOCK_LAST

        # outside the block is another board's frame (the Tinymovrs): Frame Processed, no event
        if in_chicker_block:
            self._receive_chicker_frame(can_id, data, now_ms)

    def _receive_chicker_frame(self, can_id, data, now_ms):
        """CAN Receive from "Valid ID, length, option byte?" on, for a frame in the chicker block."""
        commands, reject_reason = P.decode(can_id, data, self.constants)
        if reject_reason:
            # Invalid frame (an unknown ID too): nothing changes, nothing is de-armed, heartbeat timer not restarted
            self.send_reject_event(can_id, reject_reason, 0, now_ms)
        else:
            for command in commands:
                frame_recognised = True

                # switch (frame kind): one branch per kind, the else reports a missing one
                if command.kind == P.CMD_SHELL_MONITOR:
                    # checked before ready, so the Pi can clear a shell fault
                    self.shell_monitor_on = command.shell_monitor_on
                elif command.kind == P.CMD_HEARTBEAT:
                    # Code-only diagnostics: count skipped and repeated heartbeats
                    if self._prev_heartbeat_seq is not None:
                        seq_step = (command.seq - self._prev_heartbeat_seq) & P.BYTE_MAX
                        if seq_step == 0:
                            self.hb_repeats += 1
                        elif seq_step > 1:
                            self.hb_gaps += seq_step - 1

                    self._prev_heartbeat_seq = command.seq
                elif command.kind in P.COMMAND_KINDS:
                    if not self.ready:
                        # not acted on, not saved for later
                        self.send_reject_event(command.can_id, P.REJ_NOT_READY, command.kind, now_ms)
                    # Code-only guard, not on the charts: a spamming Pi can't fill memory
                    elif len(self.commands) >= COMMAND_QUEUE_MAX:
                        self.send_reject_event(command.can_id, P.REJ_KICKER_UNAVAILABLE, command.kind, now_ms)
                    else:
                        # Hand command to Mode SM
                        self.commands.append(command)
                else:
                    # firmware bug: decode passed a kind with no branch here
                    frame_recognised = False
                    self.send_reject_event(command.can_id, P.REJ_UNHANDLED, command.kind, now_ms)

                if frame_recognised:
                    # Restart heartbeat timer: a recognised frame proves the Pi is working
                    self.heartbeat_time = now_ms
                    self.frames_recognised += 1

    # ==================================================================== Send Reject Event
    def send_reject_event(self, can_id, reject_reason, command_kind, now_ms):
        """Tell the Pi a frame was not acted on. The same reject within 1 s sends nothing."""
        time_since_reject = utime.ticks_diff(now_ms, self._prev_reject_time)
        same_reject = self._prev_reject == (can_id, reject_reason)

        # Same reject < 1 s ago?
        sent_recently = same_reject and time_since_reject < self.constants.REJECT_EVENT_GAP_MS

        if not sent_recently:
            self.queue_event(P.EV_CMD_REJECTED, can_id, command_kind, reject_reason)

            # Remember the CAN id, reason and time
            self._prev_reject = (can_id, reject_reason)
            self._prev_reject_time = now_ms

    # ==================================================================== CAN Send
    def queue_event(self, event_code, value_a, value_b, value_c):
        """Queue an event for CAN Send. A fault also stays in STATUS byte 3."""
        if event_code == P.EV_FAULT:
            # so a dropped EV_FAULT can't hide the fault
            self.latest_fault = value_a

        self._events.append((event_code, value_a, value_b, value_c))

    def status_flags(self, charging, discharging, HV_voltage, armed, plunger_back, ball_in_beam):
        """STATUS byte 1, grouped down the chain: link and shell, then the caps, then the kick."""
        constants = self.constants
        flags = 0
        if self.heartbeat_ok:
            flags |= P.FL_HEARTBEAT_OK

        if self.shell_fault:
            flags |= P.FL_SHELL_FAULT

        if charging:
            flags |= P.FL_CHARGING

        if discharging:
            flags |= P.FL_DISCHARGING

        if HV_voltage >= constants.KICK_MIN_HV:
            flags |= P.FL_HV_ABOVE_KICK_MIN

        if armed:
            flags |= P.FL_ARMED

        if plunger_back:
            flags |= P.FL_PLUNGER_BACK

        if ball_in_beam:
            flags |= P.FL_BALL_IN_BEAM

        return flags

    def can_send(self, now_ms, mode_state, flags, HV_voltage):
        """CAN Send: every queued event, then STATUS if it is due."""
        constants = self.constants

        # Event waiting? Send each one, oldest first
        for event_code, value_a, value_b, value_c in self._events:
            event_frame = P.encode_event(event_code, value_a, value_b, value_c)
            self._can.send(constants.CAN_ID_EVENT, event_frame)
            # words first for people, then the numbers the bench parses
            event_words = P.describe_event(event_code, value_a, value_b, value_c)
            console.write("E %s | code=%d a=%d b=%d c=%d t=%d" % (event_words, event_code, value_a, value_b,
                                                                  value_c, now_ms))

        del self._events[:]

        time_since_status = utime.ticks_diff(now_ms, self._prev_time_status)

        # 50 ms since last STATUS? The regular snapshot
        status_period_passed = time_since_status >= constants.STATUS_PERIOD_MS

        # Byte 0, 1 or 3 changed? HV is left out, it changes every reading
        # compared one by one, a tuple each pass fed the garbage collector
        status_changed = (mode_state != self._prev_status_mode or flags != self._prev_status_flags
                          or self.latest_fault != self._prev_status_fault)

        # 5 ms since last STATUS? Caps a flickering beam at 200 a second
        min_gap_passed = time_since_status >= constants.STATUS_MIN_GAP_MS
        if status_period_passed or (status_changed and min_gap_passed):
            # Pack the 4 STATUS bytes, then send them
            status_frame = P.encode_status(mode_state, flags, HV_voltage, self.latest_fault)
            self._can.send(constants.CAN_ID_STATUS, status_frame)

            # Remember the time and bytes 0, 1, 3, for the change check
            self._prev_time_status = now_ms
            # the three bytes kept one by one
            self._prev_status_mode = mode_state
            self._prev_status_flags = flags
            self._prev_status_fault = self.latest_fault
