# Every state machine on the real chip, end to end: the real MainLoop, PIO kicker, power stage pins and CAN,
# with fake_plant.py answering in place of the bank and the LT3750. Each scenario starts a fresh board.
# Checks the order of the states, the events sent to the Pi, and the time of every timed arrow:
# never early, and late by at most two loop passes (one to see the input, one to act on it).
#
# From Chicker/firmware, battery unplugged, bank measured at 0 V:
#   normal speed   mpremote mount . run bench/onboard/scenarios.py
#   slow motion    mpremote mount . exec "import sys; sys.path.insert(0, '/remote/bench/onboard');
#                                         import scenarios; scenarios.run_all(True)"
# Slow motion stretches the kicker timings (fake_board.py) so the CAN LED shows each pulse and hold.
#   real shell     ... import scenarios; scenarios.run_real_shell()
# See docs/plans/BOARD-TEST-PLAN.md, Session 1.

import sys
# mpremote mount puts the PC's firmware folder at /remote, ahead of any old files on the board
sys.path.insert(0, "/remote/rp2040firmware")
sys.path.insert(0, "/remote/bench/onboard")

import gc
import utime
# the real reed ADC, for run_real_shell
from machine import ADC, Pin
from comms import protocol as P
from hardware import sensors
# the scenario number uses the fault blink
from hardware.board import fault_blink_level, fault_blink_round_ms
from hardware.kicker import ACT_FIRE_PW
from hardware.power_stage import KICK_DRIVER, CHARGE_PIN_WRONG, NOT_DISCHARGE_PIN_WRONG
from loop import MainLoop
from fake_board import FakeBoard, make_test_constants, BATTERY_V
from fake_plant import FakePlant

# ---- the fake Pi
HEARTBEAT_PERIOD_MS = 200       # the Pi's 5 Hz
# the shell average + one battery reading, with room to spare
READY_TIMEOUT_MS = 6000
SHELL_OFF_V = 1.65              # reed open
NO_BATTERY_V = 0.0

# ---- timing checks
# one pass to see the input, one to act on it
LATE_PASSES = 2
# ticks_ms counts whole milliseconds at both ends
TICK_ROUNDING_MS = 2
# extra time a wait allows past the arrow it waits for
WAIT_MARGIN_MS = 1000
# a few passes, for "next pass" arrows
SHORT_WAIT_MS = 200
# outside the hardware filter's 0x2A0-0x2AF
UNKNOWN_CAN_ID = 0x123
# inside 0x2A0-0x2AF, no frame uses it
UNUSED_CHICKER_ID = 0x2A5
# no such mode
BAD_MODE = 7
# reed unplugged, the pull-up wins
SHELL_DISCONNECTED_V = 3.3
COMMANDS_FOR_SPAM = 10

# long enough for ~100 passes, short enough to fit in a damp
PROFILE_WINDOW_MS = 500
# collection off this long, well inside the free heap
BYTES_WINDOW_MS = 300


class Bench:
    """
    The real MainLoop on the stand-in board, with the fake plant and the fake Pi.

    Functions:
      1. run_one_pass / run_for: the main loop, with the plant and the heartbeat
      2. wait_for_state / wait_for_pin: run until something happens, return when it did
      3. send_*: frames from the fake Pi, through the same decoder as CAN
      4. check_*: PASS / FAIL lines
      5. finish: every pin safe
    """
    def __init__(self, test_constants, results, board=None):
        gc.collect()
        self.constants = test_constants
        self.results = results

        # guided.py brings a board with the real sensor pins
        if board is None:
            board = FakeBoard(test_constants)

        self.board = board
        self.app = MainLoop(self.board, test_constants)
        now_ms = utime.ticks_ms()
        self.plant = FakePlant(self.board, now_ms)

        # by name, so a scenario says "mode" instead of app.mode
        self.machines = {"mode": self.app.mode, "charge": self.app.charge}

        # ---- the fake Pi
        self.heartbeat_on = True
        self._heartbeat_seq = 0

        # backdated, so the first heartbeat goes on the first pass
        self.prev_time_heartbeat = utime.ticks_add(now_ms, -HEARTBEAT_PERIOD_MS)

        # ---- what happened: (time ms, name, value)
        self.state_changes = []
        self.pin_changes = []

        # (time ms, event code, a, b, c)
        self.events = []

        # each machine's last state, to spot a change after each pass
        self._prev_states = {}
        for machine_name in self.machines:
            self._prev_states[machine_name] = self.machines[machine_name].state_name()

        self._prev_pins = self._read_pins()

        # ---- loop time: main loop alone, and the whole cycle with the plant
        self.slowest_loop_us = 0
        self.slowest_cycle_ms = 0
        self._prev_cycle_start_us = None

        # the average tells spikes from a slow loop
        self.total_loop_us = 0
        self.pass_count = 0

        # True only inside print_pass_bytes
        self.measuring_bytes = False

        # every event on its way to CAN Send
        queue_event_in_supervisor = self.app.supervisor.queue_event

        def record_event(event_code, value_a, value_b, value_c):
            """Keep a copy of the event, then queue it as normal."""
            self.events.append((utime.ticks_ms(), event_code, value_a, value_b, value_c))
            queue_event_in_supervisor(event_code, value_a, value_b, value_c)

        # from now on the supervisor's queue goes through the copy
        self.app.supervisor.queue_event = record_event

    # ==================================================================== the main loop
    def run_one_pass(self):
        """Plant, heartbeat, one main loop pass, then note what changed."""
        cycle_start_us = utime.ticks_us()

        # cycle = pass start to pass start, plant and heartbeat included
        if self._prev_cycle_start_us is not None:
            cycle_us = utime.ticks_diff(cycle_start_us, self._prev_cycle_start_us)
            cycle_ms = (cycle_us + 999) // 1000
            self.slowest_cycle_ms = max(self.slowest_cycle_ms, cycle_ms)

        self._prev_cycle_start_us = cycle_start_us

        pass_start_ms = utime.ticks_ms()

        # the plant answers what the pins did last pass
        self.plant.update(pass_start_ms)

        # the fake Pi's heartbeat at 5 Hz, unless a scenario stops it
        if self.heartbeat_on and \
                utime.ticks_diff(pass_start_ms, self.prev_time_heartbeat) >= HEARTBEAT_PERIOD_MS:
            self.prev_time_heartbeat = pass_start_ms
            self._heartbeat_seq = (self._heartbeat_seq + 1) & P.BYTE_MAX
            self.app.inject_frame(self.constants.CAN_ID_HEARTBEAT, P.encode_heartbeat(self._heartbeat_seq))

        # the firmware's own bytes, while print_pass_bytes measures
        if self.measuring_bytes:
            bytes_before_loop = gc.mem_alloc()

        # the main loop alone, as the firmware times itself
        loop_start_us = utime.ticks_us()
        self.app.run_one_loop()
        loop_us = utime.ticks_diff(utime.ticks_us(), loop_start_us)
        self.slowest_loop_us = max(self.slowest_loop_us, loop_us)

        # a scheduled collection frees memory, so that pass is skipped
        if self.measuring_bytes:
            loop_bytes = gc.mem_alloc() - bytes_before_loop
            if loop_bytes >= 0:
                self.measured_loop_bytes += loop_bytes
                self.measured_passes += 1

        # summed for the average pass
        self.total_loop_us += loop_us
        self.pass_count += 1

        self._record_changes(pass_start_ms)

    def run_for(self, duration_ms):
        """Run the main loop for this long."""
        start_ms = utime.ticks_ms()
        while utime.ticks_diff(utime.ticks_ms(), start_ms) < duration_ms:
            self.run_one_pass()

    def _read_pins(self):
        """The real CHARGE and ~DISCHARGE pins, and the kicker's LED."""
        board = self.board
        pin_levels = {"CHARGE": board.charge.value(), "~DISCHARGE": board.not_discharge.value(),
                      "kick LED": board.kicker.pin_level()}
        return pin_levels

    def _record_changes(self, pass_start_ms):
        """Note every state and pin that changed this pass. Slow motion prints them as they happen."""
        for machine_name in self.machines:
            machine = self.machines[machine_name]
            state_name = machine.state_name()

            # one arrow per pass, so checking after each pass misses no state
            if state_name != self._prev_states[machine_name]:
                self._prev_states[machine_name] = state_name

                # the firmware's own time for the arrow
                self.state_changes.append((machine.state_start_time, machine_name, state_name))
                if self.constants.SLOW_MOTION:
                    print("  %8d  %-7s-> %s" % (machine.state_start_time, machine_name, state_name))

        pin_levels = self._read_pins()
        for pin_name in pin_levels:
            if pin_levels[pin_name] != self._prev_pins[pin_name]:
                # the pin changed during this pass, so never later than its start
                self.pin_changes.append((pass_start_ms, pin_name, pin_levels[pin_name]))
                if self.constants.SLOW_MOTION:
                    print("  %8d  %-10s = %d" % (pass_start_ms, pin_name, pin_levels[pin_name]))

        self._prev_pins = pin_levels

    # ==================================================================== waits
    def wait_for_state(self, machine_name, state_name, timeout_ms):
        """Run until the machine is in that state. Returns when it got there, or None (FAIL)."""
        machine = self.machines[machine_name]
        start_ms = utime.ticks_ms()
        timed_out = False

        # one pass at a time, so a one-pass state is still seen
        while machine.state_name() != state_name and not timed_out:
            self.run_one_pass()
            timed_out = utime.ticks_diff(utime.ticks_ms(), start_ms) >= timeout_ms

        # the firmware's own entry time, not the PC's
        if machine.state_name() == state_name:
            entered_ms = machine.state_start_time
        else:
            entered_ms = None
            self.check(machine_name + " reaches " + state_name, False,
                       "still in %s after %d ms" % (machine.state_name(), timeout_ms))

        return entered_ms

    def wait_for_pin(self, pin_name, level, timeout_ms):
        """Run until the pin is at that level. Returns when it changed, or None (FAIL)."""
        start_ms = utime.ticks_ms()
        timed_out = False
        while self._prev_pins[pin_name] != level and not timed_out:
            self.run_one_pass()
            timed_out = utime.ticks_diff(utime.ticks_ms(), start_ms) >= timeout_ms

        changed_ms = None
        if self._prev_pins[pin_name] == level:
            # the latest change of this pin
            for pin_change in self.pin_changes:
                if pin_change[1] == pin_name:
                    changed_ms = pin_change[0]
        else:
            self.check(pin_name + " goes to %d" % level, False, "not within %d ms" % timeout_ms)

        return changed_ms

    def wait_until_ready(self):
        """Battery, shell and heartbeat good: the mode machine leaves Not Ready."""
        return self.wait_for_state("mode", "IdleMode", READY_TIMEOUT_MS)

    def charge_until_full(self):
        """Charge Mode, then wait for the first cycle to be verified."""
        constants = self.constants
        self.send_mode(P.MODE_CHARGE)
        full_timeout_ms = constants.BATT_SETTLE_MS + constants.CHARGE_TIMEOUT_MS + WAIT_MARGIN_MS
        return self.wait_for_state("charge", "AssumingCharged", full_timeout_ms)

    # ==================================================================== the fake Pi's frames
    def send_frame(self, can_id, data):
        """Any frame, through the same decoder as a real CAN frame."""
        self.app.inject_frame(can_id, data)

    def send_mode(self, mode):
        """MODE frame: Idle or Charge."""
        self.send_frame(self.constants.CAN_ID_MODE, P.encode_mode(mode))

    def send_kick(self):
        """KICK frame (AUTOKICK) with this speed's pulse width."""
        self.send_frame(self.constants.CAN_ID_KICK, P.encode_kick(self.constants.TEST_KICK_PW_US))

    def send_damp(self):
        """DAMP frame with this speed's settings. Initial Kick 0 = the constant's."""
        constants = self.constants
        damp_frame = P.encode_damp(constants.TEST_DAMP_FREQ_HZ, constants.TEST_DAMP_DUTY_PERCENT,
                                   constants.TEST_DAMP_TIMEOUT_MS, 0)
        self.send_frame(constants.CAN_ID_DAMP, damp_frame)

    # ==================================================================== checks
    def check(self, description, passed, detail):
        """One PASS / FAIL line."""
        if passed:
            verdict = "PASS"
        else:
            verdict = "FAIL"

        print("  %s  %s  (%s)" % (verdict, description, detail))
        self.results.append((verdict, description))

    def check_state(self, machine_name, state_name):
        """The machine is in that state now."""
        current_state = self.machines[machine_name].state_name()
        self.check("%s is in %s" % (machine_name, state_name), current_state == state_name, current_state)

    def check_pin(self, pin_name, level):
        """The pin is at that level now."""
        current_level = self._prev_pins[pin_name]
        self.check("%s is %d" % (pin_name, level), current_level == level, "reads %d" % current_level)

    def check_gap(self, description, start_ms, end_ms, expected_ms):
        """A timed arrow: never early, late by at most two passes."""
        # one pass to see the input, one to act on it
        latest_ms = expected_ms + LATE_PASSES * self.slowest_cycle_ms + TICK_ROUNDING_MS
        self.check_gap_between(description, start_ms, end_ms, expected_ms, latest_ms)

    def check_gap_between(self, description, start_ms, end_ms, earliest_ms, latest_ms):
        """The time from start to end is inside the window."""
        if start_ms is None or end_ms is None:
            self.check(description, False, "never got there")
        else:
            gap_ms = utime.ticks_diff(end_ms, start_ms)
            gap_ok = earliest_ms <= gap_ms <= latest_ms
            self.check(description, gap_ok, "%d ms, want %d-%d" % (gap_ms, earliest_ms, latest_ms))

    def check_event(self, description, event_code, value_name, wanted_value, since_index):
        """An event sent since since_index, with one of its values (a, b or c) as wanted."""
        # an event is (time, code, a, b, c)
        if value_name == "a":
            value_position = 2
        elif value_name == "b":
            value_position = 3
        else:
            value_position = 4

        found_value = None

        # the first matching event since the mark
        for event in self.events[since_index:]:
            if event[1] == event_code and found_value is None:
                found_value = event[value_position]

        # wanted None = any value will do
        event_ok = found_value is not None and (wanted_value is None or found_value == wanted_value)
        self.check(description, event_ok, "event %d %s=%s" % (event_code, value_name, found_value))

    def check_no_event(self, description, event_code, since_index):
        """No event of this kind since since_index."""
        event_count = 0
        for event in self.events[since_index:]:
            if event[1] == event_code:
                event_count += 1

        self.check(description, event_count == 0, "%d sent" % event_count)

    def finish(self):
        """Every pin safe before the next scenario builds a new board."""
        self.board.safe_shutdown(self.constants.CHG_DISCHARGE_DEADTIME_MS)
        # the average pass printed beside the slowest
        average_loop_us = 0
        if self.pass_count > 0:
            average_loop_us = self.total_loop_us // self.pass_count

        print("  loop: slowest pass %d us, average pass %d us over %d passes, slowest cycle with the plant %d ms" % (
            self.slowest_loop_us, average_loop_us, self.pass_count, self.slowest_cycle_ms))

        # collect first, so only live objects count
        gc.collect()
        print("  ram: %d bytes free, %d used" % (gc.mem_free(), gc.mem_alloc()))

    # where a pass spends its time, and the memory it makes
    # ==================================================================== profile of one pass
    def start_profile(self):
        """Time each part of the pass, until print_profile. Timers only, so passes run at normal speed."""
        app = self.app

        # every call run_one_loop makes, in its order
        self.profile_owners = (
            ("sensors", app, "_read_sensors"),
            ("CAN poll", app, "_poll_can"),
            ("supervisor", app.supervisor, "update_ready"),
            ("break-beam", app, "_breakbeam_handler"),
            ("mode", app.mode, "update_state"),
            ("kick/chip action", app.power, "run_actions"),
            ("kicker service", self.board.kicker, "service"),
            ("charge", app.charge, "update_state"),
            ("power stage", app.power, "apply"),
            ("events to CAN", app, "_forward_events"),
            ("report", app, "_report"),
            ("watchdog", app, "_watchdog"))

        # one [name, total us, calls, slowest us] per part
        self.profile_parts = []
        for part_name, owner, method_name in self.profile_owners:
            part_totals = [part_name, 0, 0, 0]
            self.profile_parts.append(part_totals)

            # on the instance, so del puts the class's method back
            setattr(owner, method_name, self._timed(getattr(owner, method_name), part_totals))

        self.profile_start_count = self.pass_count
        self.profile_start_loop_us = self.total_loop_us

    @staticmethod
    def _timed(original_method, part_totals):
        """original_method, with its time added to part_totals."""
        def timed_method(*args):
            start_us = utime.ticks_us()
            result = original_method(*args)
            elapsed_us = utime.ticks_diff(utime.ticks_us(), start_us)
            part_totals[1] += elapsed_us
            part_totals[2] += 1

            # a collection shows up as one very slow call
            if elapsed_us > part_totals[3]:
                part_totals[3] = elapsed_us

            return result

        return timed_method

    def print_profile(self, title):
        """The table since start_profile, then the parts' own methods back."""
        passes = self.pass_count - self.profile_start_count
        print("  profile: %s, %d passes" % (title, passes))
        print("    %-15s %8s %12s %7s" % ("part", "avg us", "slowest us", "calls"))

        parts_us_per_pass = 0
        for part_name, total_us, calls, slowest_us in self.profile_parts:
            average_us = 0
            if calls > 0:
                average_us = total_us // calls

            # per pass, as kicker actions runs twice a pass
            if passes > 0:
                parts_us_per_pass += total_us // passes

            print("    %-15s %8d %12d %7d" % (part_name, average_us, slowest_us, calls))

        if passes > 0:
            loop_us = (self.total_loop_us - self.profile_start_loop_us) // passes
            print("    parts add up to %d us a pass, the whole pass %d us" % (parts_us_per_pass, loop_us))

        # back to the class's own methods
        for part_name, owner, method_name in self.profile_owners:
            delattr(owner, method_name)

    def print_pass_bytes(self, title):
        """New memory the firmware's pass makes, the test's own left out."""
        # start clean, so the window can't run out
        gc.collect()
        free_bytes = gc.mem_free()
        self.measured_loop_bytes = 0
        self.measured_passes = 0
        passes_before = self.pass_count
        loop_us_before = self.total_loop_us

        # counted around run_one_loop only, the fake plant and recording left out
        self.measuring_bytes = True
        gc.disable()
        try:
            self.run_for(BYTES_WINDOW_MS)
        finally:
            # collection back on, even after an error
            gc.enable()
            self.measuring_bytes = False

        passes = self.pass_count - passes_before
        if passes > 0 and self.measured_passes > 0:
            bytes_per_pass = self.measured_loop_bytes // self.measured_passes
            average_loop_us = (self.total_loop_us - loop_us_before) // passes

            if bytes_per_pass > 0:
                # at this rate, how long until the free heap is full and a collection must run
                fill_ms = free_bytes * average_loop_us // (bytes_per_pass * 1000)
                print("  memory: %s, %d bytes a pass over %d passes, %d bytes free fills in %d ms" % (
                    title, bytes_per_pass, self.measured_passes, free_bytes, fill_ms))
            else:
                print("  memory: %s, 0 bytes a pass over %d passes" % (title, self.measured_passes))


# ---------------------------------------------------------------------------------------- fault injection
# a broken line can't be made on the bench, so these stand in for one
class StuckReadPin:
    """CHARGE or ~DISCHARGE with its read-back stuck at one level. Writes still reach the real pin."""
    def __init__(self, real_pin, stuck_level):
        self.real_pin = real_pin
        self.stuck_level = stuck_level

    def value(self, *new_level):
        """Pin.value(): a write goes to the real pin, a read gives the stuck level."""
        level_read = None
        if new_level:
            self.real_pin.value(new_level[0])
        else:
            level_read = self.stuck_level

        return level_read


class ForcedEdges:
    """The kicker's edge latches with one reading forced. The other readings come from the real pin."""
    def __init__(self, real_edges, forced_reading, forced_value):
        self.real_edges = real_edges
        self.forced_reading = forced_reading
        self.forced_value = forced_value

    def _read(self, reading_name, real_reading):
        """The forced value for the forced reading, the real pin's for the rest."""
        if reading_name == self.forced_reading:
            reading = self.forced_value
        else:
            reading = real_reading()

        return reading

    def rise_seen(self):
        return self._read("rise_seen", self.real_edges.rise_seen)

    def fall_seen(self):
        return self._read("fall_seen", self.real_edges.fall_seen)

    def pin_high(self):
        return self._read("pin_high", self.real_edges.pin_high)

    def reset(self):
        self.real_edges.reset()


def check_power_disabled(bench, fault_code, value_c, events_before):
    """A power-stage fault: EV_FAULT, latched, Not Ready, every pin safe, and the loop still answers."""
    # the pin checks run PULSE_CHECK_MS after a fire or a stop
    bench.wait_for_state("mode", "NotReady", bench.constants.PULSE_CHECK_MS + SHORT_WAIT_MS)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_FAULT code", P.EV_FAULT, "a", fault_code, events_before)
    bench.check_event("EV_FAULT which pin or driver", P.EV_FAULT, "c", value_c, events_before)
    power_disabled = bench.app.power.power_disabled
    bench.check("power_disabled latched", power_disabled == 1, "power_disabled=%d" % power_disabled)

    # the real pins, not the stand-ins
    bench.check_pin("CHARGE", 0)
    bench.check_pin("~DISCHARGE", 0)
    bench.check_pin("kick LED", 0)

    # not a crash: the loop runs on and refuses commands
    events_before = len(bench.events)
    bench.send_mode(P.MODE_CHARGE)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("charge rejected, not ready", P.EV_CMD_REJECTED, "c", P.REJ_NOT_READY, events_before)


# ---------------------------------------------------------------------------------------- scenarios
def scenario_no_battery(bench):
    """No battery: Not Ready, dumping, commands rejected. Then the battery arrives."""
    bench.plant.battery_voltage = NO_BATTERY_V

    # long enough to become ready, if it could
    bench.run_for(READY_TIMEOUT_MS)
    bench.check_state("mode", "NotReady")
    bench.check_state("charge", "WaitForBat")
    bench.check_pin("CHARGE", 0)
    bench.check_pin("~DISCHARGE", 0)

    # only events from here on count
    events_before = len(bench.events)
    bench.send_mode(P.MODE_CHARGE)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("charge rejected, not ready", P.EV_CMD_REJECTED, "c", P.REJ_NOT_READY, events_before)

    # battery back: the board must become ready by itself
    bench.plant.battery_voltage = BATTERY_V
    bench.wait_until_ready()


def scenario_charge_cycle(bench):
    """Wait for Bat -> 2 s -> first cycle -> 4500 ms check -> 5 s top-off -> Idle dumps."""
    constants = bench.constants
    bench.wait_until_ready()

    # Wait for Bat -> New Charge from Bat in the same pass
    bench.send_mode(P.MODE_CHARGE)
    from_bat_ms = bench.wait_for_state("charge", "NewChargeFromBat", SHORT_WAIT_MS)
    toggle_reset_ms = bench.wait_for_state("charge", "ChargeToggleReset", constants.BATT_SETTLE_MS + WAIT_MARGIN_MS)
    bench.check_gap("New Charge from Bat waits 2 s", from_bat_ms, toggle_reset_ms, constants.BATT_SETTLE_MS)
    bench.wait_for_state("charge", "ChargeToggleWait", constants.CHARGE_SPACING_MS + WAIT_MARGIN_MS)

    # every charge timer counts from the CHARGE rise
    charge_rise_ms = bench.wait_for_pin("CHARGE", 1, SHORT_WAIT_MS)
    started_ms = bench.wait_for_state("charge", "ChargeStarted", SHORT_WAIT_MS)
    bench.check_gap("DONE checked 50 ms after CHARGE rises", charge_rise_ms, started_ms,
                    constants.CHARGE_START_CHECK_MS)
    assumed_ms = bench.wait_for_state("charge", "AssumingCharged", constants.CHARGE_TIMEOUT_MS + WAIT_MARGIN_MS)
    bench.check_gap("Charge Started waits 4500 ms", charge_rise_ms, assumed_ms, constants.CHARGE_TIMEOUT_MS)
    toggle_ms = bench.wait_for_state("charge", "ChargeToggle", constants.TOPOFF_PERIOD_MS + WAIT_MARGIN_MS)
    bench.check_gap("top-off 5 s after CHARGE rose", charge_rise_ms, toggle_ms, constants.TOPOFF_PERIOD_MS)

    # on a full bank DONE pulses shorter than a pass, only the latch sees it
    bench.wait_for_state("charge", "ChargeStarted", SHORT_WAIT_MS)

    # Idle: CHARGE low first, then the dump
    bench.send_mode(P.MODE_IDLE)
    bench.wait_for_state("charge", "Inhibited", SHORT_WAIT_MS)
    charge_low_ms = bench.wait_for_pin("CHARGE", 0, SHORT_WAIT_MS)
    dump_on_ms = bench.wait_for_pin("~DISCHARGE", 0, SHORT_WAIT_MS)
    bench.check_gap("dump waits 50 ms after CHARGE drops", charge_low_ms, dump_on_ms,
                    constants.CHG_DISCHARGE_DEADTIME_MS)


def scenario_charge_spacing(bench):
    """Idle then Charge again at once: 50 ms dead time both ways, 500 ms between CHARGE cycles."""
    constants = bench.constants
    bench.wait_until_ready()
    bench.send_mode(P.MODE_CHARGE)
    bench.wait_for_state("charge", "ChargeStarted", constants.BATT_SETTLE_MS + WAIT_MARGIN_MS)
    first_rise_ms = bench.wait_for_pin("CHARGE", 1, SHORT_WAIT_MS)

    # straight back to Charge after this, so the 500 ms guard has to hold
    bench.send_mode(P.MODE_IDLE)
    charge_low_ms = bench.wait_for_pin("CHARGE", 0, SHORT_WAIT_MS)
    dump_on_ms = bench.wait_for_pin("~DISCHARGE", 0, SHORT_WAIT_MS)
    bench.check_gap("dump waits 50 ms after CHARGE drops", charge_low_ms, dump_on_ms,
                    constants.CHG_DISCHARGE_DEADTIME_MS)
    bench.send_mode(P.MODE_CHARGE)

    # Not Charging keeps the caps, so the dump turns off
    dump_off_ms = bench.wait_for_pin("~DISCHARGE", 1, SHORT_WAIT_MS)
    toggle_wait_ms = bench.wait_for_state("charge", "ChargeToggleWait", constants.CHARGE_SPACING_MS + WAIT_MARGIN_MS)
    second_rise_ms = bench.wait_for_pin("CHARGE", 1, SHORT_WAIT_MS)
    bench.check_gap("500 ms between CHARGE cycles", first_rise_ms, toggle_wait_ms, constants.CHARGE_SPACING_MS)

    # strict ">" in the power stage, so at least one more ms
    bench.check_gap_between("CHARGE waits 50 ms after the dump turns off", dump_off_ms, second_rise_ms,
                            constants.CHG_DISCHARGE_DEADTIME_MS, constants.CHARGE_SPACING_MS + WAIT_MARGIN_MS)


def scenario_uvlo_fault(bench):
    """No DONE edge after CHARGE rises: UVLO / thermal fault, Disabled, commands refused."""
    constants = bench.constants

    # the LT3750 never answers CHARGE
    bench.plant.charger_dead = True
    bench.wait_until_ready()
    events_before = len(bench.events)
    bench.send_mode(P.MODE_CHARGE)
    charge_rise_ms = bench.wait_for_pin("CHARGE", 1, constants.BATT_SETTLE_MS + WAIT_MARGIN_MS)
    fault_ms = bench.wait_for_state("charge", "FaultUVLOThermal", SHORT_WAIT_MS)
    bench.check_gap("no DONE edge found 50 ms after CHARGE rises", charge_rise_ms, fault_ms,
                    constants.CHARGE_START_CHECK_MS)
    bench.wait_for_state("charge", "Disabled", SHORT_WAIT_MS)
    bench.check_event("EV_FAULT UVLO / thermal", P.EV_FAULT, "a", P.F_CHG_UVLO_THERMAL, events_before)

    # Disabled drops ready, so the mode machine follows
    bench.wait_for_state("mode", "NotReady", SHORT_WAIT_MS)
    bench.wait_for_pin("~DISCHARGE", 0, SHORT_WAIT_MS)
    bench.check_pin("CHARGE", 0)
    events_before = len(bench.events)
    bench.send_mode(P.MODE_CHARGE)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("charge rejected, not ready", P.EV_CMD_REJECTED, "c", P.REJ_NOT_READY, events_before)


def scenario_too_slow(bench):
    """DONE still high 4500 ms after CHARGE rose: too slow fault, Disabled."""
    constants = bench.constants

    # DONE never drops: the charger never finishes
    bench.plant.done_stuck_high = True
    bench.wait_until_ready()
    events_before = len(bench.events)
    bench.send_mode(P.MODE_CHARGE)
    charge_rise_ms = bench.wait_for_pin("CHARGE", 1, constants.BATT_SETTLE_MS + WAIT_MARGIN_MS)
    fault_ms = bench.wait_for_state("charge", "FaultTooSlow", constants.CHARGE_TIMEOUT_MS + WAIT_MARGIN_MS)
    bench.check_gap("too slow found 4500 ms after CHARGE rose", charge_rise_ms, fault_ms,
                    constants.CHARGE_TIMEOUT_MS)
    bench.wait_for_state("charge", "Disabled", SHORT_WAIT_MS)
    bench.check_event("EV_FAULT too slow", P.EV_FAULT, "a", P.F_CHG_TOO_SLOW, events_before)


def scenario_overvoltage(bench):
    """The LT3750 overshoots past 225 V: overvoltage fault, Disabled, dumping."""
    constants = bench.constants

    # the LT3750 overshoots past the 225 V trip
    bench.plant.target_HV = constants.OVERVOLT_V + 5.0
    bench.wait_until_ready()
    events_before = len(bench.events)
    bench.send_mode(P.MODE_CHARGE)
    full_timeout_ms = constants.BATT_SETTLE_MS + constants.CHARGE_TIMEOUT_MS + WAIT_MARGIN_MS
    bench.wait_for_state("charge", "FaultOvervoltage", full_timeout_ms)
    bench.check("HV at the fault is at or above 225 V", bench.app.HV_voltage >= constants.OVERVOLT_V,
                "%.1f V" % bench.app.HV_voltage)
    bench.wait_for_state("charge", "Disabled", SHORT_WAIT_MS)
    bench.check_event("EV_FAULT overvoltage", P.EV_FAULT, "a", P.F_CHG_OVERVOLT, events_before)
    bench.wait_for_pin("~DISCHARGE", 0, SHORT_WAIT_MS)


def scenario_battery_loss(bench):
    """Battery gone while charged: Wait for Bat within one reading, Not Ready, dumping."""
    constants = bench.constants
    bench.wait_until_ready()
    bench.charge_until_full()

    # the next battery reading sees it, 0-500 ms after the loss
    battery_lost_ms = utime.ticks_ms()
    bench.plant.battery_voltage = NO_BATTERY_V
    one_reading_ms = constants.BATT_SAMPLE_MS
    wait_for_bat_ms = bench.wait_for_state("charge", "WaitForBat", one_reading_ms + WAIT_MARGIN_MS)

    earliest_ms = 0
    latest_ms = one_reading_ms + LATE_PASSES * bench.slowest_cycle_ms + TICK_ROUNDING_MS
    bench.check_gap_between("battery loss seen within one reading", battery_lost_ms, wait_for_bat_ms,
                            earliest_ms, latest_ms)
    bench.wait_for_state("mode", "NotReady", SHORT_WAIT_MS)
    bench.check_pin("CHARGE", 0)
    bench.wait_for_pin("~DISCHARGE", 0, SHORT_WAIT_MS)


def scenario_heartbeat_loss(bench):
    """The Pi goes quiet: Not Ready 5 s after its last frame, EV_HEARTBEAT_LOST, back when it returns."""
    constants = bench.constants
    bench.wait_until_ready()
    events_before = len(bench.events)

    # the Pi goes quiet
    bench.heartbeat_on = False
    last_heartbeat_ms = bench.prev_time_heartbeat
    not_ready_ms = bench.wait_for_state("mode", "NotReady", constants.HEARTBEAT_TIMEOUT_MS + WAIT_MARGIN_MS)
    bench.check_gap("Not Ready 5 s after the last heartbeat", last_heartbeat_ms, not_ready_ms,
                    constants.HEARTBEAT_TIMEOUT_MS)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_HEARTBEAT_LOST", P.EV_HEARTBEAT_LOST, "a", None, events_before)

    # the Pi comes back: ready again
    bench.heartbeat_on = True
    bench.wait_until_ready()


def scenario_shell_off(bench):
    """Shell off while monitored: Not Ready. The Pi turns the monitor off: ready again."""
    bench.wait_until_ready()
    events_before = len(bench.events)

    # reed open, the filter takes about half a second
    bench.board.adc_shell.voltage = SHELL_OFF_V
    bench.wait_for_state("mode", "NotReady", bench.constants.SHELL_FILTER_MS * 4)
    bench.check_event("EV_SHELL_READING off", P.EV_SHELL_READING, "a", sensors.SHELL_IS_OFF, events_before)

    # the Pi turns the shell monitor off
    bench.send_frame(bench.constants.CAN_ID_SHELL_MONITOR, P.encode_shell_monitor(0))
    bench.wait_until_ready()


def scenario_autokick(bench):
    """AUTOKICK, the ball breaks the beam, one pulse on the LED, EV_KICK_FIRED."""
    constants = bench.constants
    kicker = bench.board.kicker
    bench.wait_until_ready()
    bench.charge_until_full()
    events_before = len(bench.events)

    # counted first, so exactly one pulse can be checked
    pulses_before = kicker.pulses
    bench.send_kick()
    # one machine, the Kick sheet's states
    bench.wait_for_state("mode", "DeArmKick", SHORT_WAIT_MS)
    bench.wait_for_state("mode", "WaitForKick", constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    bench.check("kick armed", bench.app.mode.armed == 1, "armed=%d" % bench.app.mode.armed)

    # the ball breaks the beam: the interrupt assigns the kick
    # beam time kept, for the beam to kick delay
    beam_ms = utime.ticks_ms()
    bench.board.set_beam(True)
    bench.wait_for_state("mode", "KickChargeHold", SHORT_WAIT_MS)
    fire_ms = bench.wait_for_state("mode", "KickWithPWAssigned", SHORT_WAIT_MS)
    bench.check("one pulse fired", kicker.pulses == pulses_before + 1, "%d" % (kicker.pulses - pulses_before))

    # the loop fires the pulse, so this grows with the pass time
    if fire_ms is not None:
        print("  info  beam to kick pulse: %d ms" % utime.ticks_diff(fire_ms, beam_ms))

    # the ball leaves
    bench.board.set_beam(False)
    bench.wait_for_state("mode", "KickReady", SHORT_WAIT_MS)

    # EV_KICK_FIRED waits PW + 25 ms for the HV to settle
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_KICK_FIRED with the PW", P.EV_KICK_FIRED, "a", constants.TEST_KICK_PW_US, events_before)
    bench.wait_for_pin("kick LED", 0, SHORT_WAIT_MS)


def scenario_arm_timeout(bench):
    """AUTOKICK and no ball: Timeout after 2 s, EV_ARM_EXPIRED, nothing fired."""
    constants = bench.constants
    kicker = bench.board.kicker
    bench.wait_until_ready()
    bench.charge_until_full()
    events_before = len(bench.events)
    pulses_before = kicker.pulses
    bench.send_kick()
    autokick_ms = bench.wait_for_state("mode", "DeArmKick", SHORT_WAIT_MS)

    # no ball: the 2 s from the AUTOKICK runs out
    timeout_ms = bench.wait_for_state("mode", "Timeout", constants.KICK_ARM_TIMEOUT_MS + WAIT_MARGIN_MS)
    bench.check_gap("armed kick expires after 2 s", autokick_ms, timeout_ms, constants.KICK_ARM_TIMEOUT_MS)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_ARM_EXPIRED with the PW", P.EV_ARM_EXPIRED, "a", constants.TEST_KICK_PW_US, events_before)
    bench.check("nothing fired", kicker.pulses == pulses_before, "%d" % (kicker.pulses - pulses_before))

    bench.check_state("mode", "KickReady")


def scenario_kick_spacing(bench):
    """A second AUTOKICK straight after a kick arms only 500 ms after the first pulse."""
    constants = bench.constants
    bench.wait_until_ready()
    bench.charge_until_full()
    bench.send_kick()
    bench.wait_for_state("mode", "WaitForKick", constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    bench.board.set_beam(True)
    fire_ms = bench.wait_for_state("mode", "KickWithPWAssigned", SHORT_WAIT_MS)
    bench.board.set_beam(False)
    bench.wait_for_state("mode", "KickReady", SHORT_WAIT_MS)
    bench.send_kick()

    # the second AUTOKICK waits out the spacing first
    arm_ms = bench.wait_for_state("mode", "ArmKick", constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    bench.check_gap("next kick arms 500 ms after the last pulse", fire_ms, arm_ms, constants.KICK_MIN_INTERVAL_MS)


def scenario_idle_ends_kick(bench):
    """Idle while a kick is armed: Idle Mode, disarmed, nothing fires, LED low."""
    constants = bench.constants
    kicker = bench.board.kicker
    bench.wait_until_ready()
    bench.charge_until_full()
    bench.send_kick()
    bench.wait_for_state("mode", "WaitForKick", constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)

    # Idle while armed: no PWM runs, so its stop PWM does nothing
    pulses_before = kicker.pulses
    bench.send_mode(P.MODE_IDLE)
    bench.wait_for_state("mode", "IdleMode", SHORT_WAIT_MS)
    bench.check("disarmed", bench.app.mode.armed == 0, "armed=%d" % bench.app.mode.armed)

    # a ball now must not be kicked
    bench.board.set_beam(True)
    bench.run_for(SHORT_WAIT_MS)
    bench.board.set_beam(False)
    bench.check("nothing fired", kicker.pulses == pulses_before, "%d" % (kicker.pulses - pulses_before))
    bench.check_pin("kick LED", 0)
    bench.check_state("charge", "Inhibited")


def start_damp(bench, plunger_back_at_rest=False, plunger_back_when_out=False):
    """Charged, DAMP sent, run to Wait. Returns when Start Damping PWM ran.
    The Break2 levels default to "clear" both times, a robot without Break2."""
    constants = bench.constants
    bench.wait_until_ready()
    bench.charge_until_full()

    # Initial Kick reads Break2 with the plunger at rest
    bench.board.set_plunger_back(plunger_back_at_rest)

    # Damp sheet: De-arm Damp -> Damp Ready -> Wait for Spacing and HV -> Damp Charge Hold -> Initial Kick
    bench.send_damp()
    bench.wait_for_state("mode", "DeArmDamp", SHORT_WAIT_MS)
    bench.wait_for_state("mode", "WaitForSpacingAndHV", SHORT_WAIT_MS)
    bench.wait_for_state("mode", "DampChargeHold", constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    initial_kick_ms = bench.wait_for_state("mode", "InitialKick", SHORT_WAIT_MS)

    # the Initial Kick pushed the plunger out, Start Damping PWM reads it
    bench.board.set_plunger_back(plunger_back_when_out)
    bench.wait_for_state("mode", "WaitForSettle", SHORT_WAIT_MS)

    # 5 x PW from the Initial Kick's start
    settle_ms = constants.DAMP_SETTLE_PW_MULTIPLE * constants.DAMP_INITIAL_KICK_US // 1000
    pwm_start_ms = bench.wait_for_state("mode", "StartDampingPWM", settle_ms + WAIT_MARGIN_MS)
    bench.check_gap("Wait for Settle: 5 x PW after the Initial Kick", initial_kick_ms, pwm_start_ms, settle_ms)
    bench.wait_for_state("mode", "Wait", SHORT_WAIT_MS)
    bench.check("PWM running", bench.board.kicker.pwm_running, "pwm_running=%s" % bench.board.kicker.pwm_running)
    return pwm_start_ms


def scenario_damp(bench):
    """A damp to its timeout: duty adjusted every 25 ms, Damp Timeout, EV_DAMP_TIMEOUT (timeout), LED off."""
    constants = bench.constants
    events_before = len(bench.events)
    pwm_start_ms = start_damp(bench)
    damp_timeout_ms = bench.wait_for_state("mode", "DampTimeout", constants.TEST_DAMP_TIMEOUT_MS + WAIT_MARGIN_MS)
    bench.check_gap("damp timeout from the PWM start", pwm_start_ms, damp_timeout_ms, constants.TEST_DAMP_TIMEOUT_MS)

    # every HV Duty Adjustment, to check their spacing
    adjustment_times = []
    for state_change in bench.state_changes:
        if state_change[1] == "mode" and state_change[2] == "HVDutyAdjustment":
            adjustment_times.append(state_change[0])

    shortest_gap_ms = None
    for adjustment_number in range(1, len(adjustment_times)):
        gap_ms = utime.ticks_diff(adjustment_times[adjustment_number], adjustment_times[adjustment_number - 1])
        if shortest_gap_ms is None or gap_ms < shortest_gap_ms:
            shortest_gap_ms = gap_ms

    bench.check("duty adjusted no faster than every 25 ms",
                shortest_gap_ms is not None and shortest_gap_ms >= constants.DAMP_ADJUST_PERIOD_MS,
                "%d adjustments, shortest gap %s ms" % (len(adjustment_times), shortest_gap_ms))
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_DAMP_TIMEOUT, the timeout", P.EV_DAMP_TIMEOUT, "a", P.DAMP_TIMEOUT_TIMEOUT, events_before)
    bench.check_state("mode", "DampReady")
    bench.check("PWM stopped", not bench.board.kicker.pwm_running, "")
    bench.check_pin("kick LED", 0)

    # a pass longer than a segment empties the PWM queue
    underruns = bench.board.kicker.underruns
    bench.check("no PWM underruns", underruns == 0, "%d" % underruns)


def scenario_damp_renew(bench):
    """A repeat DAMP during the hold: Renew Damp, the timeout counts from the renew."""
    constants = bench.constants
    start_damp(bench)
    bench.run_for(constants.TEST_DAMP_TIMEOUT_MS // 2)

    # damp_timer restarts in the pass the DAMP arrives, maybe a pass before Renew Damp
    damp_sent_ms = utime.ticks_ms()
    bench.send_damp()
    bench.wait_for_state("mode", "RenewDamp", SHORT_WAIT_MS)
    damp_timeout_ms = bench.wait_for_state("mode", "DampTimeout", constants.TEST_DAMP_TIMEOUT_MS + WAIT_MARGIN_MS)
    bench.check_gap("timeout restarted by the renew", damp_sent_ms, damp_timeout_ms, constants.TEST_DAMP_TIMEOUT_MS)

    # the longest hold, so the likeliest to run dry
    underruns = bench.board.kicker.underruns
    bench.check("no PWM underruns", underruns == 0, "%d" % underruns)


def scenario_kick_during_damp(bench):
    """AUTOKICK during the hold: the PWM stops on the next pass, coil off wait, Wait for Kick arms, the ball fires."""
    constants = bench.constants
    events_before = len(bench.events)
    start_damp(bench)
    kick_sent_ms = utime.ticks_ms()
    bench.send_kick()

    # Damp Done lasts one pass, so wait for it straight away
    stop_ms = bench.wait_for_state("mode", "DampDone", SHORT_WAIT_MS)
    bench.check_gap("PWM stops on the next pass", kick_sent_ms, stop_ms, 0)

    # damp_active kept ANY STATE 2 off, so the damp's Wait took the AUTOKICK
    status_mode = bench.app.mode.status_mode()
    bench.check("AUTOKICK taken by the damp", status_mode == 4, "status mode %d" % status_mode)
    bench.wait_for_state("mode", "CoilOffWait", SHORT_WAIT_MS)

    # Damp Done set mode to AUTOKICK, so a repeat is a renew
    bench.send_kick()
    armed_ms = bench.wait_for_state("mode", "WaitForKick", constants.DAMP_COIL_OFF_WAIT_MS + WAIT_MARGIN_MS)
    bench.check_gap("Coil Off Wait before arming", stop_ms, armed_ms, constants.DAMP_COIL_OFF_WAIT_MS)

    # the robot drives the ball into the beam
    bench.board.set_beam(True)
    bench.wait_for_state("mode", "KickWithPWAssigned", SHORT_WAIT_MS)
    bench.board.set_beam(False)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_DAMP_DONE at the stop", P.EV_DAMP_DONE, "a", None, events_before)
    bench.check_event("EV_KICK_FIRED with the PW", P.EV_KICK_FIRED, "a", constants.TEST_KICK_PW_US, events_before)


def scenario_damp_kick_low_hv(bench):
    """Kick during a damp with the bank under 100 V: Wait for Kick lets the charger top up, then the fire."""
    constants = bench.constants
    events_before = len(bench.events)
    start_damp(bench)
    bench.send_kick()

    # too low to kick: the charger must top up first
    bench.plant.HV_voltage = constants.KICK_MIN_HV - 10.0

    # the AUTOKICK stops the PWM itself, the ball comes in once Wait for Kick arms
    bench.wait_for_state("mode", "DampDone", SHORT_WAIT_MS)
    bench.wait_for_state("mode", "WaitForKick", constants.DAMP_COIL_OFF_WAIT_MS + WAIT_MARGIN_MS)
    bench.board.set_beam(True)
    recharge_timeout_ms = constants.CHARGE_SPACING_MS + constants.CHARGE_TIMEOUT_MS
    bench.wait_for_state("mode", "KickChargeHold", recharge_timeout_ms)
    bench.wait_for_state("mode", "KickWithPWAssigned", constants.CHARGE_TIMEOUT_MS)
    bench.board.set_beam(False)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_KICK_FIRED with the PW", P.EV_KICK_FIRED, "a", constants.TEST_KICK_PW_US, events_before)


def scenario_damp_low_hv(bench):
    """The bank falls to 30 V during the hold: Damp Timeout straight away, EV_DAMP_TIMEOUT (HV floor)."""
    constants = bench.constants
    events_before = len(bench.events)
    start_damp(bench)

    # the hold doesn't work this low, so the damp must end
    bench.plant.HV_voltage = constants.DAMP_MIN_HOLD_HV - 5.0
    bench.wait_for_state("mode", "DampTimeout", SHORT_WAIT_MS)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_DAMP_TIMEOUT, the HV floor", P.EV_DAMP_TIMEOUT, "a", P.DAMP_TIMEOUT_HV_FLOOR, events_before)


# the two damp states no scenario reached
def scenario_idle_stops_damp(bench):
    """Idle during the hold: Idle Mode's stop PWM ends it at once, LED low."""
    kicker = bench.board.kicker
    start_damp(bench)

    # Idle mid-damp must cut the PWM, not wait for the timeout
    aborts_before = kicker.aborts
    bench.send_mode(P.MODE_IDLE)
    bench.wait_for_state("mode", "IdleMode", SHORT_WAIT_MS)
    bench.check("kicker aborted", kicker.aborts > aborts_before, "%d" % (kicker.aborts - aborts_before))
    bench.check("PWM stopped", not kicker.pwm_running, "")
    bench.check_pin("kick LED", 0)

    # Idle dumps the bank, same as during a kick
    bench.check_state("charge", "Inhibited")


def scenario_damp_kick_no_ball(bench):
    """AUTOKICK during the hold, no ball: the PWM stops, Wait for Kick times out after 2 s, EV_ARM_EXPIRED."""
    constants = bench.constants
    events_before = len(bench.events)
    start_damp(bench)
    autokick_ms = utime.ticks_ms()
    bench.send_kick()
    bench.wait_for_state("mode", "WaitForKick", constants.DAMP_COIL_OFF_WAIT_MS + WAIT_MARGIN_MS)

    # kick_timer counts from the AUTOKICK, not from Wait for Kick
    timeout_ms = bench.wait_for_state("mode", "Timeout", constants.KICK_ARM_TIMEOUT_MS + WAIT_MARGIN_MS)
    bench.check_gap("armed kick expires 2 s after the AUTOKICK", autokick_ms, timeout_ms, constants.KICK_ARM_TIMEOUT_MS)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_ARM_EXPIRED with the PW", P.EV_ARM_EXPIRED, "a", constants.TEST_KICK_PW_US, events_before)
    bench.check_no_event("no kick fired", P.EV_KICK_FIRED, events_before)
    bench.check_state("mode", "KickReady")
    bench.check_pin("kick LED", 0)


def scenario_damp_kick_as_it_ends(bench):
    """AUTOKICK in the pass the damp ends: Wait's (2) goes before (4), so the kick still fires."""
    constants = bench.constants
    events_before = len(bench.events)
    start_damp(bench)
    hold_HV_voltage = bench.plant.HV_voltage

    # both arrive in the same pass: the old 100 ms blank dropped this kick
    bench.send_kick()
    bench.plant.HV_voltage = constants.DAMP_MIN_HOLD_HV - 5.0

    # Damp Done lasts one pass; Damp Timeout instead never reaches it
    bench.wait_for_state("mode", "DampDone", SHORT_WAIT_MS)
    bench.plant.HV_voltage = hold_HV_voltage
    bench.wait_for_state("mode", "WaitForKick", constants.DAMP_COIL_OFF_WAIT_MS + WAIT_MARGIN_MS)

    # the robot drives the ball into the beam
    bench.board.set_beam(True)
    bench.wait_for_state("mode", "KickWithPWAssigned", SHORT_WAIT_MS)
    bench.board.set_beam(False)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_KICK_FIRED with the PW", P.EV_KICK_FIRED, "a", constants.TEST_KICK_PW_US, events_before)


def scenario_damp_catch(bench):
    """Break2 working: the plunger bounces home and out between passes, the latch still catches it.
    Then the caught ball is kicked: Damp Ready, ANY STATE 2, the Kick sheet."""
    constants = bench.constants
    events_before = len(bench.events)
    start_damp(bench, True, False)
    bench.check_no_event("Break2 read right at both checks", P.EV_BREAK2_FAILURE, events_before)

    # the ball knocks the plunger home, it bounces out before the next pass
    bench.board.set_plunger_back(True)
    bench.board.set_plunger_back(False)
    bench.wait_for_state("mode", "BallCaught", SHORT_WAIT_MS)
    bench.wait_for_state("mode", "DampReady", SHORT_WAIT_MS)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_BALL_CAUGHT", P.EV_BALL_CAUGHT, "a", None, events_before)
    bench.check_no_event("no timeout", P.EV_DAMP_TIMEOUT, events_before)
    bench.check("PWM stopped", not bench.board.kicker.pwm_running, "")
    bench.check_pin("kick LED", 0)

    # the ball holds the plunger home and sits in Break1
    bench.board.set_plunger_back(True)
    bench.board.set_beam(True)

    # Ball Caught cleared damp_active, so ANY STATE 2 takes the AUTOKICK
    bench.send_kick()
    bench.wait_for_state("mode", "DeArmKick", SHORT_WAIT_MS)

    # Kick Ready's spacing, then the charger may top up after the catch
    fire_timeout_ms = constants.KICK_MIN_INTERVAL_MS + constants.CHARGE_TIMEOUT_MS + WAIT_MARGIN_MS
    bench.wait_for_state("mode", "KickWithPWAssigned", fire_timeout_ms)
    bench.board.set_beam(False)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_KICK_FIRED with the PW", P.EV_KICK_FIRED, "a", constants.TEST_KICK_PW_US, events_before)


def scenario_break2_stuck_clear(bench):
    """No Break2 (unplugged reads clear): EV_BREAK2_FAILURE stuck clear, and a later "back" is no catch."""
    events_before = len(bench.events)
    start_damp(bench)
    bench.check_event("EV_BREAK2_FAILURE, stuck clear", P.EV_BREAK2_FAILURE, "a", P.BREAK2_STUCK_CLEAR,
                      events_before)

    # break2_ok = 0, so the latch can't end this damp
    bench.board.set_plunger_back(True)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_no_event("no catch", P.EV_BALL_CAUGHT, events_before)
    bench.check("PWM still running", bench.board.kicker.pwm_running, "")


def scenario_break2_stuck_back(bench):
    """Break2 frozen "back": EV_BREAK2_FAILURE stuck back, and the latch set every pass never ends the damp."""
    events_before = len(bench.events)
    start_damp(bench, True, True)
    bench.check_event("EV_BREAK2_FAILURE, stuck back", P.EV_BREAK2_FAILURE, "a", P.BREAK2_STUCK_BACK,
                      events_before)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_no_event("no catch", P.EV_BALL_CAUGHT, events_before)
    bench.check("PWM still running", bench.board.kicker.pwm_running, "")


def scenario_break2_both_wrong(bench):
    """Break2 "clear" at rest and "back" out (wired inverted): EV_BREAK2_FAILURE both wrong, no catch."""
    events_before = len(bench.events)
    start_damp(bench, False, True)
    bench.check_event("EV_BREAK2_FAILURE, both wrong", P.EV_BREAK2_FAILURE, "a", P.BREAK2_BOTH_WRONG,
                      events_before)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_no_event("no catch", P.EV_BALL_CAUGHT, events_before)


def scenario_bad_frames(bench):
    """A short frame is rejected, another board's frame ignored, a burst of commands capped at 8."""
    constants = bench.constants
    bench.wait_until_ready()
    events_before = len(bench.events)

    # a MODE frame with no data
    bench.send_frame(constants.CAN_ID_MODE, bytes())
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("short MODE frame rejected", P.EV_CMD_REJECTED, "c", P.REJ_BAD_LENGTH, events_before)
    bench.check_state("mode", "IdleMode")
    events_before = len(bench.events)

    # another board's ID: ignored, no reject
    bench.send_frame(UNKNOWN_CAN_ID, bytes((1,)))
    bench.run_for(SHORT_WAIT_MS)
    bench.check_no_event("another board's frame ignored", P.EV_CMD_REJECTED, events_before)
    events_before = len(bench.events)

    # all before one pass, so the supervisor's queue of 8 overflows
    for command_count in range(COMMANDS_FOR_SPAM):
        bench.send_mode(P.MODE_CHARGE)

    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("command burst capped", P.EV_CMD_REJECTED, "c", P.REJ_KICKER_UNAVAILABLE, events_before)
    bench.check_state("mode", "ChargeMode")


def scenario_charge_pin_readback(bench):
    """CHARGE reads back low after it is written high: F_CHG_PIN_READBACK c = 0, everything safe."""
    constants = bench.constants
    bench.wait_until_ready()
    events_before = len(bench.events)

    # the power stage reads back through this; the real pin still gets every write
    bench.app.power._charge_pin = StuckReadPin(bench.board.charge, 0)
    bench.send_mode(P.MODE_CHARGE)
    bench.wait_for_state("charge", "ChargeToggleWait", constants.BATT_SETTLE_MS + WAIT_MARGIN_MS)
    check_power_disabled(bench, P.F_CHG_PIN_READBACK, CHARGE_PIN_WRONG, events_before)


def scenario_discharge_pin_readback(bench):
    """~DISCHARGE still reads low (dumping) after the dump is turned off: F_CHG_PIN_READBACK c = 1."""
    bench.wait_until_ready()
    events_before = len(bench.events)

    # reads "dumping" whatever is written, like a shorted line
    bench.app.power._not_discharge_pin = StuckReadPin(bench.board.not_discharge, 0)

    # Charge Mode keeps the caps, so the dump turns off
    bench.send_mode(P.MODE_CHARGE)
    bench.run_for(SHORT_WAIT_MS)
    check_power_disabled(bench, P.F_CHG_PIN_READBACK, NOT_DISCHARGE_PIN_WRONG, events_before)


def scenario_charge_and_discharge(bench):
    """One pass asks for CHARGE and the dump together: F_CHARGE_AND_DISCHARGE, everything safe."""
    constants = bench.constants
    power = bench.app.power
    bench.wait_until_ready()
    bench.send_mode(P.MODE_CHARGE)
    bench.wait_for_state("charge", "ChargeStarted", constants.BATT_SETTLE_MS + WAIT_MARGIN_MS)
    events_before = len(bench.events)

    # the charge machine never asks for both, so this pass does it in its place
    def apply_both_once(charge_req, discharge_req):
        """Both requests for one pass, then the real apply again."""
        del power.apply
        power.apply(1, 1)

    power.apply = apply_both_once
    bench.run_one_pass()
    check_power_disabled(bench, P.F_CHARGE_AND_DISCHARGE, 0, events_before)


def scenario_fire_while_charging(bench):
    """A fire handed to the power stage while CHARGE is high: F_FIRE_WHILE_CHARGING, nothing fired."""
    constants = bench.constants
    power = bench.app.power
    kicker = bench.board.kicker
    bench.wait_until_ready()
    bench.send_mode(P.MODE_CHARGE)
    bench.wait_for_state("charge", "ChargeStarted", constants.BATT_SETTLE_MS + WAIT_MARGIN_MS)
    events_before = len(bench.events)
    pulses_before = kicker.pulses

    # Kick Charge Hold always drops CHARGE first, so this pass skips it
    def fire_once(kicker_action, HV_voltage):
        """A fire for one pass, then the real run_actions again."""
        del power.run_actions
        power.run_actions((ACT_FIRE_PW, constants.TEST_KICK_PW_US), HV_voltage)

    power.run_actions = fire_once
    bench.run_one_pass()
    check_power_disabled(bench, P.F_FIRE_WHILE_CHARGING, KICK_DRIVER, events_before)
    bench.check("nothing fired", kicker.pulses == pulses_before, "%d" % (kicker.pulses - pulses_before))


def scenario_driver_selftest(bench):
    """The kicker's boot self-test failed: F_DRIVER_SELFTEST on the first pass, the board never gets ready."""
    events_before = len(bench.events)

    # as if Board's PIO self-test had failed
    bench.board.kicker.ok = False
    bench.run_one_pass()
    check_power_disabled(bench, P.F_DRIVER_SELFTEST, KICK_DRIVER, events_before)


def scenario_kick_stuck_at_rest(bench):
    """The kicker pin reads high with nothing running: F_STUCK_HIGH_AT_REST, everything safe."""
    bench.wait_until_ready()
    events_before = len(bench.events)
    bench.app.power._kick_edges = ForcedEdges(bench.board.kick_edges, "pin_high", 1)
    bench.run_one_pass()
    check_power_disabled(bench, P.F_STUCK_HIGH_AT_REST, KICK_DRIVER, events_before)


def fault_at_kick(bench, forced_reading, forced_value, fault_code):
    """Charged, AUTOKICK, the ball: the pulse fires, then the forced edge reading fails its 10 ms check."""
    constants = bench.constants
    bench.wait_until_ready()
    bench.charge_until_full()
    events_before = len(bench.events)
    bench.app.power._kick_edges = ForcedEdges(bench.board.kick_edges, forced_reading, forced_value)
    bench.send_kick()
    bench.wait_for_state("mode", "WaitForKick", constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    bench.board.set_beam(True)
    bench.wait_for_state("mode", "KickWithPWAssigned", SHORT_WAIT_MS)
    bench.board.set_beam(False)
    check_power_disabled(bench, fault_code, KICK_DRIVER, events_before)


def scenario_no_pulse_after_fire(bench):
    """No rising edge 10 ms after a fire: F_NO_PULSE_AFTER_FIRE."""
    fault_at_kick(bench, "rise_seen", 0, P.F_NO_PULSE_AFTER_FIRE)


def scenario_stuck_high_after_fire(bench):
    """Rose but never fell 10 ms after a fire: F_STUCK_HIGH_AFTER_FIRE."""
    fault_at_kick(bench, "fall_seen", 0, P.F_STUCK_HIGH_AFTER_FIRE)


def fault_at_stop(bench, forced_reading, fault_code):
    """A damp hold, then Idle stops it with the forced edge reading in place."""
    constants = bench.constants
    start_damp(bench)

    # past the start PWM's own pin check, so only the stop is judged
    bench.run_for(constants.PULSE_CHECK_MS * 2)
    events_before = len(bench.events)
    bench.app.power._kick_edges = ForcedEdges(bench.board.kick_edges, forced_reading, 1)
    bench.send_mode(P.MODE_IDLE)
    check_power_disabled(bench, fault_code, KICK_DRIVER, events_before)


def scenario_pulse_after_stop(bench):
    """A rising edge after the stop PWM: F_PULSE_AFTER_STOP."""
    fault_at_stop(bench, "rise_seen", P.F_PULSE_AFTER_STOP)


def scenario_stuck_high_after_stop(bench):
    """The pin still high after the stop PWM. The rest check runs every pass, so it reports first."""
    fault_at_stop(bench, "pin_high", P.F_STUCK_HIGH_AT_REST)


def scenario_charge_not_granted(bench):
    """The power stage never lets CHARGE rise: Charge not granted 1 s into Charge Toggle Wait, Disabled."""
    constants = bench.constants
    bench.wait_until_ready()
    events_before = len(bench.events)

    # as if a stuck flag in the power stage blocked every CHARGE request
    def never_allowed():
        return False

    bench.app.power._chg_allowed = never_allowed
    bench.send_mode(P.MODE_CHARGE)
    toggle_wait_ms = bench.wait_for_state("charge", "ChargeToggleWait", constants.BATT_SETTLE_MS + WAIT_MARGIN_MS)
    fault_ms = bench.wait_for_state("charge", "FaultNotGranted", constants.CHARGE_GRANT_TIMEOUT_MS + WAIT_MARGIN_MS)
    bench.check_gap("not granted 1 s into Charge Toggle Wait", toggle_wait_ms, fault_ms,
                    constants.CHARGE_GRANT_TIMEOUT_MS)
    bench.wait_for_state("charge", "Disabled", SHORT_WAIT_MS)
    bench.check_event("EV_FAULT not granted", P.EV_FAULT, "a", P.F_CHG_NOT_GRANTED, events_before)
    bench.wait_for_state("mode", "NotReady", SHORT_WAIT_MS)
    bench.check_pin("CHARGE", 0)
    bench.wait_for_pin("~DISCHARGE", 0, SHORT_WAIT_MS)


def scenario_safe_charge(bench):
    """safe_chg: Charged to ~50V 236 ms after CHARGE rises, 5 s, Safe Charge Test Done, Disabled."""
    constants = bench.constants
    events_before = len(bench.events)

    # the bench-only branch, put back after so the other scenarios run normally
    real_safe_charge = constants.SAFE_CHARGE
    constants.SAFE_CHARGE = 1
    try:
        bench.wait_until_ready()
        bench.send_mode(P.MODE_CHARGE)
        charge_rise_ms = bench.wait_for_pin("CHARGE", 1, constants.BATT_SETTLE_MS + WAIT_MARGIN_MS)
        at_50V_ms = bench.wait_for_state("charge", "ChargedTo50V", constants.SAFE_CHARGE_MS + WAIT_MARGIN_MS)
        bench.check_gap("Charged to ~50V 236 ms after CHARGE rose", charge_rise_ms, at_50V_ms,
                        constants.SAFE_CHARGE_MS)
        done_ms = bench.wait_for_state("charge", "SafeChargeTestDone", constants.SAFE_CHARGE_WAIT_MS + WAIT_MARGIN_MS)
        bench.check_gap("Safe Charge Test Done 5 s later", at_50V_ms, done_ms, constants.SAFE_CHARGE_WAIT_MS)
        bench.wait_for_state("charge", "Disabled", SHORT_WAIT_MS)
        bench.run_for(SHORT_WAIT_MS)
        bench.check_event("EV_SAFE_CHG_DONE", P.EV_SAFE_CHG_DONE, "b", None, events_before)
        bench.wait_for_state("mode", "NotReady", SHORT_WAIT_MS)
        bench.check_pin("CHARGE", 0)
        bench.wait_for_pin("~DISCHARGE", 0, SHORT_WAIT_MS)
    finally:
        constants.SAFE_CHARGE = real_safe_charge


def scenario_battery_loss_in_damp(bench):
    """Battery gone during the hold: Not Ready stops the PWM at once, LED low, CHARGE low, dumping."""
    constants = bench.constants
    kicker = bench.board.kicker
    start_damp(bench)
    aborts_before = kicker.aborts
    bench.plant.battery_voltage = NO_BATTERY_V

    # the next battery reading sees it, inside the damp
    bench.wait_for_state("mode", "NotReady", constants.BATT_SAMPLE_MS + WAIT_MARGIN_MS)
    bench.check("kicker aborted", kicker.aborts > aborts_before, "%d" % (kicker.aborts - aborts_before))
    bench.check("PWM stopped", not kicker.pwm_running, "")
    bench.check_pin("kick LED", 0)
    bench.check_state("charge", "WaitForBat")
    bench.check_pin("CHARGE", 0)
    bench.wait_for_pin("~DISCHARGE", 0, SHORT_WAIT_MS)


def scenario_shell_off_while_armed(bench):
    """Shell off while a kick is armed: Not Ready disarms, a ball then fires nothing, the bank dumps."""
    constants = bench.constants
    kicker = bench.board.kicker
    bench.wait_until_ready()
    bench.charge_until_full()
    bench.send_kick()
    bench.wait_for_state("mode", "WaitForKick", constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    pulses_before = kicker.pulses

    # the filter takes about half a second, inside the 2 s arm
    bench.board.adc_shell.voltage = SHELL_OFF_V
    bench.wait_for_state("mode", "NotReady", constants.SHELL_FILTER_MS * 4)
    bench.check("disarmed", bench.app.mode.armed == 0, "armed=%d" % bench.app.mode.armed)

    # a ball now must not be kicked
    bench.board.set_beam(True)
    bench.run_for(SHORT_WAIT_MS)
    bench.board.set_beam(False)
    bench.check("nothing fired", kicker.pulses == pulses_before, "%d" % (kicker.pulses - pulses_before))
    bench.check_pin("kick LED", 0)
    bench.check_pin("CHARGE", 0)
    bench.wait_for_pin("~DISCHARGE", 0, SHORT_WAIT_MS)


def scenario_charge_stops_damp(bench):
    """CHARGE during the hold: Charge Mode stops the PWM at once and keeps the caps (no dump)."""
    kicker = bench.board.kicker
    start_damp(bench)
    aborts_before = kicker.aborts
    bench.send_mode(P.MODE_CHARGE)
    bench.wait_for_state("mode", "ChargeMode", SHORT_WAIT_MS)
    bench.check("kicker aborted", kicker.aborts > aborts_before, "%d" % (kicker.aborts - aborts_before))
    bench.check("PWM stopped", not kicker.pwm_running, "")
    bench.check_pin("kick LED", 0)

    # Charge Mode keeps the caps, so the dump stays off
    bench.run_for(SHORT_WAIT_MS)
    bench.check_pin("~DISCHARGE", 1)


def scenario_damp_while_armed(bench):
    """DAMP while a kick is armed: De-arm Damp disarms, the damp starts with its Initial Kick."""
    constants = bench.constants
    bench.wait_until_ready()
    bench.charge_until_full()
    bench.send_kick()
    bench.wait_for_state("mode", "WaitForKick", constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    bench.send_damp()
    bench.wait_for_state("mode", "DeArmDamp", SHORT_WAIT_MS)
    bench.check("disarmed", bench.app.mode.armed == 0, "armed=%d" % bench.app.mode.armed)
    bench.wait_for_state("mode", "InitialKick", constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    bench.wait_for_state("mode", "Wait", SHORT_WAIT_MS)
    bench.check("PWM running", bench.board.kicker.pwm_running, "pwm_running=%s" % bench.board.kicker.pwm_running)


def scenario_autokick_from_idle(bench):
    """AUTOKICK straight from Idle, bank dumped: the charger tops up, the ball fires once HV >= 100 V."""
    constants = bench.constants
    bench.wait_until_ready()

    # never charged since boot, so Idle leaves it in Wait for Bat (dumping)
    bench.check_state("charge", "WaitForBat")
    events_before = len(bench.events)
    bench.send_kick()
    bench.wait_for_state("mode", "WaitForKick", constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)

    # the ball is assigned at once, so the 2 s timeout can't end it while the charger works
    bench.board.set_beam(True)
    recharge_timeout_ms = constants.CHARGE_SPACING_MS + constants.CHARGE_TIMEOUT_MS
    bench.wait_for_state("mode", "KickChargeHold", recharge_timeout_ms)
    bench.check("HV at least 100 V before the fire", bench.app.HV_voltage >= constants.KICK_MIN_HV,
                "%.1f V" % bench.app.HV_voltage)
    bench.wait_for_state("mode", "KickWithPWAssigned", constants.CHARGE_TIMEOUT_MS)
    bench.board.set_beam(False)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_KICK_FIRED with the PW", P.EV_KICK_FIRED, "a", constants.TEST_KICK_PW_US, events_before)


def scenario_kick_width_capped(bench):
    """AUTOKICK with a width under 100 us: it still fires, at 100 us (Renew Command's cap)."""
    constants = bench.constants
    bench.wait_until_ready()
    bench.charge_until_full()
    events_before = len(bench.events)

    # the low side, so the frame's 2 bytes fit at both speeds
    too_short_us = constants.KICK_MIN_US - 50
    bench.send_frame(constants.CAN_ID_KICK, P.encode_kick(too_short_us))
    bench.wait_for_state("mode", "WaitForKick", constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    bench.board.set_beam(True)
    bench.wait_for_state("mode", "KickWithPWAssigned", SHORT_WAIT_MS)
    bench.board.set_beam(False)
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("EV_KICK_FIRED at the 100 us cap", P.EV_KICK_FIRED, "a", constants.KICK_MIN_US, events_before)


def scenario_shell_disconnected(bench):
    """Reed unplugged: EV_SHELL_FAILURE, not a fault, the board ends up ready."""
    constants = bench.constants
    bench.wait_until_ready()
    events_before = len(bench.events)
    changes_before = len(bench.state_changes)
    bench.board.adc_shell.voltage = SHELL_DISCONNECTED_V
    bench.run_for(constants.SHELL_FILTER_MS * 4)
    bench.check_event("EV_SHELL_FAILURE, disconnected", P.EV_SHELL_FAILURE, "a", sensors.SHELL_IS_DISCONNECTED,
                      events_before)
    bench.check_state("mode", "IdleMode")

    # the average crosses the "off" band on its way up
    went_not_ready = False
    for state_change in bench.state_changes[changes_before:]:
        if state_change[1] == "mode" and state_change[2] == "NotReady":
            went_not_ready = True

    print("  info  Not Ready on the way to disconnected: %s" % went_not_ready)


def scenario_frame_rejects(bench):
    """Bad value, an unused chicker ID, the same reject twice in 1 s sent once, and the old 0x2AA frame."""
    constants = bench.constants
    bench.wait_until_ready()
    events_before = len(bench.events)
    bench.send_frame(constants.CAN_ID_MODE, bytes((BAD_MODE,)))
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("bad MODE value rejected", P.EV_CMD_REJECTED, "c", P.REJ_BAD_VALUE, events_before)

    # the same reject inside 1 s: not sent again
    events_before = len(bench.events)
    bench.send_frame(constants.CAN_ID_MODE, bytes((BAD_MODE,)))
    bench.run_for(SHORT_WAIT_MS)
    bench.check_no_event("repeat reject inside 1 s not sent", P.EV_CMD_REJECTED, events_before)

    # only the Pi sends in the chicker block, so an unused ID there is a Pi bug
    events_before = len(bench.events)
    bench.send_frame(UNUSED_CHICKER_ID, bytes((1,)))
    bench.run_for(SHORT_WAIT_MS)
    bench.check_event("unused chicker ID rejected", P.EV_CMD_REJECTED, "c", P.REJ_UNKNOWN_ID, events_before)

    # the old frame still drives the modes
    bench.send_frame(constants.CAN_ID_LEGACY, P.encode_legacy(P.LEGACY_MODE_CHARGE, 0, 0))
    bench.wait_for_state("mode", "ChargeMode", SHORT_WAIT_MS)
    bench.send_frame(constants.CAN_ID_LEGACY, P.encode_legacy(P.LEGACY_MODE_IDLE, 0, 0))
    bench.wait_for_state("mode", "IdleMode", SHORT_WAIT_MS)


def scenario_battery_window(bench):
    """Over 17 V never ready; once on, 14.2 V stays on; under 14.0 V off, and 14.2 V doesn't bring it back."""
    constants = bench.constants

    # two readings, so the window has been checked
    two_readings_ms = 2 * constants.BATT_SAMPLE_MS + SHORT_WAIT_MS
    bench.plant.battery_voltage = constants.BATT_MAX_V + 1.0
    bench.run_for(two_readings_ms)
    bench.check_state("mode", "NotReady")
    bench.check_state("charge", "WaitForBat")
    bench.plant.battery_voltage = BATTERY_V
    bench.wait_until_ready()

    # between the two limits the hysteresis keeps it on
    between_limits_v = (constants.BATT_ON_MIN_V + constants.BATT_OFF_MIN_V) / 2
    bench.plant.battery_voltage = between_limits_v
    bench.run_for(two_readings_ms)
    bench.check_state("mode", "IdleMode")
    bench.plant.battery_voltage = constants.BATT_OFF_MIN_V - 0.2
    bench.wait_for_state("mode", "NotReady", two_readings_ms)
    bench.check_state("charge", "WaitForBat")

    # it must pass 14.4 V to come back
    bench.plant.battery_voltage = between_limits_v
    bench.run_for(two_readings_ms)
    bench.check_state("mode", "NotReady")


def scenario_can_init_fault(bench):
    """CAN failed to start at power-up: EV_FAULT F_CAN_INIT queued at boot."""
    # a second MainLoop on the same board, as if the MCP2515 hadn't answered
    bench.board.can.ok = False
    failed_can_loop = MainLoop(bench.board, bench.constants)
    found_fault = False
    for event in failed_can_loop.supervisor._events:
        if event[0] == P.EV_FAULT and event[1] == P.F_CAN_INIT:
            found_fault = True

    bench.check("EV_FAULT CAN init at boot", found_fault, "%d boot events" % len(failed_can_loop.supervisor._events))


SCENARIOS = (scenario_no_battery, scenario_charge_cycle, scenario_charge_spacing, scenario_uvlo_fault,
             scenario_too_slow, scenario_overvoltage, scenario_battery_loss, scenario_heartbeat_loss,
             scenario_shell_off, scenario_autokick, scenario_arm_timeout, scenario_kick_spacing,
             scenario_idle_ends_kick, scenario_damp, scenario_damp_renew, scenario_kick_during_damp,
             scenario_damp_kick_low_hv, scenario_damp_low_hv, scenario_idle_stops_damp,
             scenario_damp_kick_no_ball, scenario_damp_kick_as_it_ends, scenario_damp_catch,
             scenario_break2_stuck_clear, scenario_break2_stuck_back, scenario_break2_both_wrong, scenario_bad_frames,
             scenario_charge_pin_readback, scenario_discharge_pin_readback, scenario_charge_and_discharge,
             scenario_fire_while_charging, scenario_driver_selftest, scenario_kick_stuck_at_rest,
             scenario_no_pulse_after_fire, scenario_stuck_high_after_fire, scenario_pulse_after_stop,
             scenario_stuck_high_after_stop, scenario_charge_not_granted, scenario_safe_charge,
             scenario_battery_loss_in_damp, scenario_shell_off_while_armed, scenario_charge_stops_damp,
             scenario_damp_while_armed, scenario_autokick_from_idle, scenario_kick_width_capped,
             scenario_shell_disconnected, scenario_frame_rejects, scenario_battery_window,
             scenario_can_init_fault)


# not a test, so kept out of run_all
def run_profile(slow_motion):
    """Where a pass spends its time and memory: charged in Charge Mode, then during a damp hold."""
    test_constants = make_test_constants(slow_motion)
    results = []
    bench = Bench(test_constants, results)
    try:
        bench.wait_until_ready()
        bench.charge_until_full()

        # most of a match: charged, nothing to do
        bench.start_profile()
        bench.run_for(PROFILE_WINDOW_MS)
        bench.print_profile("charged, Charge Mode")
        bench.print_pass_bytes("charged, Charge Mode")

        # the pass the damp PWM depends on
        bench.send_damp()
        hold_timeout_ms = test_constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS
        bench.wait_for_state("mode", "Wait", hold_timeout_ms)
        bench.start_profile()
        bench.run_for(PROFILE_WINDOW_MS)
        bench.print_profile("damp hold")
        bench.print_pass_bytes("damp hold")
    except Exception as error:      # noqa - pins safe and the error shown
        sys.print_exception(error)
    finally:
        bench.finish()


# each step waits this long for the shell to be moved
OPERATOR_WAIT_MS = 20000


def run_real_shell():
    """Real reed: shell off -> Not Ready, the Pi's 0x2A3 overrides it, shell back on -> Idle."""
    test_constants = make_test_constants(False)
    results = []
    bench = Bench(test_constants, results)
    try:
        # the real reed in place of the fake one; Board already set GPIO 9 to no pull
        bench.board.adc_shell = ADC(Pin(test_constants.ADC_SHELL_PIN))

        # the shell monitor is on at boot, so ready needs the reed closed
        print("\n== put the shell ON (reed closed)")
        bench.wait_for_state("mode", "IdleMode", OPERATOR_WAIT_MS)

        print("\n== take the shell OFF")
        events_before = len(bench.events)
        bench.wait_for_state("mode", "NotReady", OPERATOR_WAIT_MS)
        bench.check_event("EV_SHELL_READING off", P.EV_SHELL_READING, "a", sensors.SHELL_IS_OFF, events_before)

        # shell still off: the Pi can always get the board back by ignoring the shell
        bench.send_frame(test_constants.CAN_ID_SHELL_MONITOR, P.encode_shell_monitor(0))
        bench.wait_until_ready()

        # monitor back on with the shell still off: not ready again
        bench.send_frame(test_constants.CAN_ID_SHELL_MONITOR, P.encode_shell_monitor(1))
        bench.wait_for_state("mode", "NotReady", SHORT_WAIT_MS)

        # "on" once the average falls below 1.2 V
        print("\n== put the shell back ON")
        events_before = len(bench.events)
        bench.wait_for_state("mode", "IdleMode", OPERATOR_WAIT_MS)
        bench.check_event("EV_SHELL_READING on", P.EV_SHELL_READING, "a", sensors.SHELL_IS_ON, events_before)
    except Exception as error:      # noqa - pins safe and the error shown
        sys.print_exception(error)
    finally:
        bench.finish()

    # the summary at the end
    failures = 0
    for result in results:
        if result[0] == "FAIL":
            failures += 1

    print("\n%d checks, %d failed" % (len(results), failures))


# which scenario is next, readable off the board
def blink_number(constants, number):
    """One round of the number on the CAN LED, the crash blink's: long blinks for tens, short for units, then dark."""
    led = Pin(constants.CAN_LED_PIN, Pin.OUT, value=0)
    round_ms = fault_blink_round_ms(number, constants)
    start_ms = utime.ticks_ms()
    time_ms = 0
    while time_ms < round_ms:
        led.value(fault_blink_level(number, time_ms, 0, constants))
        utime.sleep_ms(constants.FAULT_BLINK_STEP_MS)
        time_ms = utime.ticks_diff(utime.ticks_ms(), start_ms)

    led.value(0)


def run_all(slow_motion):
    """Every scenario on a fresh board, then the PASS / FAIL count."""
    test_constants = make_test_constants(slow_motion)
    results = []
    # numbered, and in slow motion the number blinks first
    for index, scenario in enumerate(SCENARIOS):
        scenario_number = index + 1

        # MicroPython drops docstrings, so only the name
        print("\n== %d %s" % (scenario_number, scenario.__name__))

        # slow motion is the watched run, so show which scenario this is
        if slow_motion:
            blink_number(test_constants, scenario_number)

        # a fresh board each time, Disabled is one-way
        bench = Bench(test_constants, results)
        try:
            scenario(bench)
        except Exception as error:      # noqa - one broken scenario must not stop the rest
            bench.check("ran to the end", False, repr(error))
            sys.print_exception(error)
        finally:
            # pins safe even after a crash
            bench.finish()

        # every state change, for run_board_tests.py's chart check
        for state_change in bench.state_changes:
            print("S %8d  %-6s %s" % state_change)

    # the summary at the end
    failures = 0
    for result in results:
        if result[0] == "FAIL":
            failures += 1

    print("\n%d checks, %d failed" % (len(results), failures))
    for result in results:
        if result[0] == "FAIL":
            print("  FAIL  " + result[1])


# "mpremote run" runs this file as __main__, normal speed
if __name__ == "__main__":
    run_all(False)
