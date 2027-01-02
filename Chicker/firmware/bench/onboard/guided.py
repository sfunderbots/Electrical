# Guided board test: the suite drives the board and checks it, you only move the real sensors.
# The real MainLoop at real speed, with BKBM1 (GPIO23), Break2 (GPIO13) and the shell reed (GPIO28) on their pins.
# Fake (no battery, power pillar removed): battery, HV, DONE and 5 V (fake_plant.py), the Pi's heartbeat.
# The kicker drives the CAN LED, the real KICK pin is held low.
#
# Run from the PC, which saves the log and checks every state change against the charts:
#   python bench/upload.py --port COM7, then python bench/run_board_tests.py --port COM7
# Plan and test tables: docs/plans/GUIDED-TEST-PLAN.md. Ctrl-C ends it with every pin safe.

import sys
import utime
from comms import protocol as P
from hardware import sensors
import scenarios
from scenarios import Bench, SHORT_WAIT_MS, WAIT_MARGIN_MS, READY_TIMEOUT_MS
from fake_board import make_test_constants
from walkthrough import SteppedClock, WalkBoard, set_firmware_clock, halt_kicker_when_low, FROZEN_POLL_MS

# ---- the hand
# a prompt not done in this long is a FAIL ("no action"), real time
PROMPT_TIMEOUT_MS = 30000

# ---- what a prompt asks for
BLOCK_BKBM1 = "block BKBM1"
CLEAR_BKBM1 = "clear BKBM1"
CLOSE_BREAK2 = "close Break2 (plunger back)"
OPEN_BREAK2 = "open Break2 (plunger out)"
TAP_BREAK2 = "tap Break2 (close it, then open it)"
SHELL_OFF = "shell off (reed open)"
SHELL_ON = "shell on (reed closed)"
UNPLUG_REED = "unplug the reed"
PLUG_REED = "plug the reed back in"

# the shell filter has to run to see the reed, so these don't pause; nothing is timing in Idle
SHELL_PROMPTS = (SHELL_OFF, SHELL_ON, UNPLUG_REED, PLUG_REED)


# ---------------------------------------------------------------------------------------- the bench
class GuidedBench(Bench):
    """
    scenarios.py's Bench on the walk board (real sensor pins), on the clock that stops while paused.
    Any FAIL ends the test: every step after it does nothing.

    Functions:
      1. prompt: pause, ask for a sensor, wait until the firmware reads it, go on
      2. do_nothing: say so, run on
      3. send: a command from the fake Pi
      4. expect_states / expect_ready_again: the mode's states, in order, nothing between
      5. expect_value / expect_event / expect_no_event / expect_gap: the other checks
      6. _log_state_change: an S line per state change, for the PC's chart check
    """
    def __init__(self, test_constants, results, clock):
        self.clock = clock

        # ---- a FAIL ends this test; stop_suite ends the whole run (BKBM1 the wrong way round)
        self.test_failed = False
        self.stop_suite = False

        # True while a pause holds the kicker's PIO
        self._kicker_halted = False

        # ---- the mode's states since the last expect, without the duty adjustments
        self.mode_path = []
        self._path_scanned = 0
        self._prev_path_state = "NotReady"

        # ---- the S lines: after the first, a Wait -> HV Duty Adjustment -> Wait is only counted
        self._adjustment_logged = False
        self._held_adjustment = None
        self._folded_adjustments = 0
        self._prev_logged_mode_state = "NotReady"

        # the stand-in board with both break-beams and the shell reed on their real pins
        board = WalkBoard(test_constants)
        Bench.__init__(self, test_constants, results, board)

    # ==================================================================== the log
    def check(self, description, passed, detail):
        """One PASS / FAIL line. A FAIL ends this test."""
        Bench.check(self, description, passed, detail)
        if not passed:
            self.test_failed = True

    def _record_changes(self, pass_start_ms):
        """Bench's record of this pass, then an S line for each new state."""
        changes_before = len(self.state_changes)
        Bench._record_changes(self, pass_start_ms)
        for state_change in self.state_changes[changes_before:]:
            self._log_state_change(state_change)

    def _log_state_change(self, state_change):
        """S line for the PC. 40 duty adjustments a second would slow the loop, so after the first only counted."""
        machine_name = state_change[1]
        state_name = state_change[2]
        is_mode = machine_name == "mode"
        to_adjustment = (is_mode and state_name == "HVDutyAdjustment" and self._adjustment_logged
                         and self._prev_logged_mode_state == "Wait")
        back_from_adjustment = is_mode and state_name == "Wait" and self._held_adjustment is not None
        if to_adjustment:
            # held: printed only if it doesn't go straight back to Wait
            self._held_adjustment = state_change
        elif back_from_adjustment:
            self._held_adjustment = None
            self._folded_adjustments += 1
        else:
            # an ANY STATE arrow out of HV Duty Adjustment: its entry is printed first
            if is_mode and self._held_adjustment is not None:
                self._print_state_change(self._held_adjustment)
                self._held_adjustment = None

            if is_mode and self._folded_adjustments > 0:
                print("  info  %d more duty adjustments in Wait" % self._folded_adjustments)
                self._folded_adjustments = 0

            if is_mode and state_name == "HVDutyAdjustment":
                self._adjustment_logged = True

            self._print_state_change(state_change)

        # the last real mode state, printed or not
        if is_mode:
            self._prev_logged_mode_state = state_name

    def _print_state_change(self, state_change):
        """The S line the PC reads: firmware time, machine, the state entered."""
        print("S %8d  %-6s %s" % state_change)

    # ==================================================================== pausing
    def pause(self):
        """Stop the firmware's time and the kicker's PIO (the pin low)."""
        self.clock.freeze()
        halted, halted_high = halt_kicker_when_low(self.board.kicker)
        self._kicker_halted = halted

        # at real speed the pin is low most of the time, so high here is a fault
        if halted:
            self.check("kick pin low at the pause", not halted_high, "never went low: halted high")

    def resume(self):
        """The kicker's PIO goes on from where it stopped, then the firmware's time."""
        if self._kicker_halted:
            self.board.kicker._sm.active(1)
            self._kicker_halted = False

        self.clock.thaw()

    # ==================================================================== steps
    def prompt(self, action):
        """Ask for a sensor and wait (paused, except the shell) until the firmware reads it, 30 s at most."""
        if not self.test_failed:
            app = self.app
            shell_prompt = action in SHELL_PROMPTS
            if shell_prompt:
                print("DO: %s  (running: the shell filter must see it)" % action)
            else:
                self.pause()
                print("DO: %s  (paused in %s)" % (action, app.mode.state_name()))

            # a pause that halted the pin high already failed this test
            if not self.test_failed:
                self._wait_for_prompt(action, shell_prompt)

            if not shell_prompt:
                self.resume()

    def _wait_for_prompt(self, action, shell_prompt):
        """Wait until the firmware reads the action, PASS with the time it took, FAIL after 30 s."""
        app = self.app

        # real time: the firmware's clock is stopped
        start_ms = utime.ticks_ms()
        done = False
        timed_out = False

        # a tap must be seen closed before it counts as open again
        seen_back = False
        while not done and not timed_out:
            if shell_prompt:
                self.run_one_pass()
            else:
                # the pin interrupts still run, so Assign Kick and Assign Catch latch as on the robot
                utime.sleep_ms(FROZEN_POLL_MS)

            seen_back = seen_back or app.plunger_back
            done = self._prompt_done(action, seen_back)
            timed_out = utime.ticks_diff(utime.ticks_ms(), start_ms) >= PROMPT_TIMEOUT_MS

        waited_ms = utime.ticks_diff(utime.ticks_ms(), start_ms)
        if done:
            detail = "after %d ms" % waited_ms
        else:
            detail = "no action in %d s" % (PROMPT_TIMEOUT_MS // 1000)

        self.check("DO: " + action, done, detail)

    def _prompt_done(self, action, seen_back):
        """switch (action): True once the firmware's own reading shows it."""
        app = self.app
        shell_reading = app.shell.reading
        if action == BLOCK_BKBM1:
            done = app.beam_on
        elif action == CLEAR_BKBM1:
            done = not app.beam_on
        elif action == CLOSE_BREAK2:
            done = app.plunger_back
        elif action == OPEN_BREAK2:
            done = not app.plunger_back
        elif action == TAP_BREAK2:
            done = seen_back and not app.plunger_back
        elif action == SHELL_OFF:
            done = shell_reading == sensors.SHELL_IS_OFF
        elif action == SHELL_ON or action == PLUG_REED:
            done = shell_reading == sensors.SHELL_IS_ON
        elif action == UNPLUG_REED:
            done = shell_reading == sensors.SHELL_IS_DISCONNECTED
        else:
            # a prompt this switch doesn't know can never be done
            print("  unknown prompt: " + action)
            done = False

        return done

    def do_nothing(self, reason):
        """A step where you leave everything as it is; it runs on without pausing."""
        if not self.test_failed:
            print("DO NOTHING: " + reason)

    def send(self, command_name):
        """switch (command): a frame from the fake Pi, through the same decoder as CAN."""
        constants = self.constants
        if not self.test_failed:
            if command_name == "kick":
                print("SEND: kick %d" % constants.TEST_KICK_PW_US)
                self.send_kick()
            elif command_name == "damp":
                print("SEND: damp %d %g %d" % (constants.TEST_DAMP_FREQ_HZ, constants.TEST_DAMP_DUTY_PERCENT,
                                               constants.TEST_DAMP_TIMEOUT_MS))
                self.send_damp()
            else:
                self.check("send " + command_name, False, "no such command in guided.py")

    def start_in_idle(self):
        """Fresh board: battery, shell and heartbeat good, Idle Mode."""
        if not self.test_failed:
            self.wait_until_ready()

        self._start_path()

    def start_charged(self):
        """Fresh board, Idle Mode, then Charge Mode with the bank charged (Assuming Charged)."""
        if not self.test_failed:
            self.wait_until_ready()

        if not self.test_failed:
            self.charge_until_full()

        self._start_path()

    # ==================================================================== expects
    def _start_path(self):
        """The next expect checks the mode's states from here."""
        self._update_mode_path()
        self.mode_path = []

    def _update_mode_path(self):
        """The mode's new states onto the path, without the duty adjustments (Wait -> HV Duty Adjustment -> Wait)."""
        new_changes = self.state_changes[self._path_scanned:]
        self._path_scanned = len(self.state_changes)
        for state_change in new_changes:
            machine_name = state_change[1]
            state_name = state_change[2]
            if machine_name != "mode":
                # the charge machine's states are only checked against the chart
                pass
            elif state_name == "HVDutyAdjustment":
                pass
            elif state_name == "Wait" and self._prev_path_state == "HVDutyAdjustment":
                pass
            else:
                self.mode_path.append(state_name)

            if machine_name == "mode":
                self._prev_path_state = state_name

    def expect_states(self, state_names, timeout_ms):
        """Run until the mode has entered state_names, in this order, with no other state between."""
        if not self.test_failed:
            start_ms = self.clock.ticks_ms()
            timed_out = False
            self._update_mode_path()

            # one arrow per pass, so the path grows one state at a time
            while len(self.mode_path) < len(state_names) and not timed_out:
                self.run_one_pass()
                self._update_mode_path()
                timed_out = utime.ticks_diff(self.clock.ticks_ms(), start_ms) >= timeout_ms

            wanted_path = " -> ".join(state_names)
            taken_path = " -> ".join(self.mode_path)
            if timed_out:
                detail = "took %s, then nothing for %d ms" % (taken_path, timeout_ms)
            else:
                detail = "took " + taken_path

            self.check("mode: " + wanted_path, self.mode_path == state_names, detail)

        self._start_path()

    def expect_ready_again(self):
        """Run until Idle Mode; the shell filter may pass through "off" (Not Ready) on its way."""
        if not self.test_failed:
            changes_before = len(self.state_changes)
            self.wait_for_state("mode", "IdleMode", READY_TIMEOUT_MS)

            # info only: whether the average crossed the "off" band
            went_not_ready = False
            for state_change in self.state_changes[changes_before:]:
                if state_change[1] == "mode" and state_change[2] == "NotReady":
                    went_not_ready = True

            print("  info  Not Ready on the way: %s" % went_not_ready)

        self._start_path()

    def expect_value(self, description, value, wanted_value):
        """A firmware variable has this value now."""
        if not self.test_failed:
            self.check(description, value == wanted_value, "reads %s" % value)

    def expect_event(self, description, event_code, value_name, wanted_value):
        """This test sent the event, with value_name (a, b or c) as wanted. None = any value."""
        if not self.test_failed:
            # EV_KICK_FIRED goes PW + 25 ms after the fire, so give it a few passes
            start_ms = self.clock.ticks_ms()
            timed_out = False
            while not self._event_sent(event_code) and not timed_out:
                self.run_one_pass()
                timed_out = utime.ticks_diff(self.clock.ticks_ms(), start_ms) >= SHORT_WAIT_MS

            self.check_event(description, event_code, value_name, wanted_value, 0)

    def expect_no_event(self, description, event_code):
        """This test never sent the event."""
        if not self.test_failed:
            self.check_no_event(description, event_code, 0)

    def expect_gap(self, description, from_state_name, to_state_name, expected_ms):
        """A timed arrow between the latest entries of two mode states: never early, at most two passes late."""
        if not self.test_failed:
            from_ms = self._latest_entry_ms(from_state_name)
            to_ms = self._latest_entry_ms(to_state_name)
            self.check_gap(description, from_ms, to_ms, expected_ms)

    def _event_sent(self, event_code):
        """True once this test has sent an event with this code."""
        sent = False
        for event in self.events:
            if event[1] == event_code:
                sent = True

        return sent

    def _latest_entry_ms(self, state_name):
        """When the mode last entered this state (firmware time), or None."""
        entered_ms = None
        for state_change in self.state_changes:
            if state_change[1] == "mode" and state_change[2] == state_name:
                entered_ms = state_change[0]

        return entered_ms

    def finish(self):
        """Never leave the clock or the PIO stopped, then every pin safe."""
        if self.clock.frozen:
            self.resume()

        Bench.finish(self)


# ---------------------------------------------------------------------------------------- shared steps
def start_good_damp(bench):
    """G5 steps 1-3: plunger back at rest, DAMP, plunger out in the settle, Wait with break2_ok = 1."""
    constants = bench.constants
    settle_ms = constants.DAMP_SETTLE_PW_MULTIPLE * constants.DAMP_INITIAL_KICK_US // 1000
    bench.start_charged()

    # 1. Initial Kick must read the plunger back
    bench.prompt(CLOSE_BREAK2)

    # 2.
    bench.send("damp")
    bench.expect_states(["DeArmDamp", "DampReady", "WaitForSpacingAndHV", "DampChargeHold", "InitialKick",
                         "WaitForSettle"], constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    bench.expect_value("Initial Kick read Break2 back", bench.app.mode.plunger_back_start, 1)

    # 3. the Initial Kick threw the plunger out; Start Damping PWM must read it clear
    bench.prompt(OPEN_BREAK2)
    bench.expect_states(["StartDampingPWM", "Wait"], SHORT_WAIT_MS)
    bench.expect_gap("Start Damping PWM 5 x PW after the Initial Kick", "InitialKick", "StartDampingPWM", settle_ms)
    bench.expect_value("break2_ok", bench.app.mode.break2_ok, 1)


def damp_catch(bench, catch_prompt):
    """G5 and G6: a good damp, then the plunger comes home: Ball Caught."""
    start_good_damp(bench)

    # 4.
    bench.prompt(catch_prompt)
    bench.expect_states(["BallCaught", "DeArmDamp", "DampReady"], SHORT_WAIT_MS)
    bench.expect_event("EV_BALL_CAUGHT", P.EV_BALL_CAUGHT, "a", None)


def damp_break2_wrong(bench, rest_prompt, plunger_back_start, settle_prompt, reason):
    """G7-G9: Break2 read wrong at one check or both: Break2 Stuck, no catch, the damp times out."""
    constants = bench.constants
    bench.start_charged()

    # 1.
    bench.prompt(rest_prompt)

    # 2.
    bench.send("damp")
    bench.expect_states(["DeArmDamp", "DampReady", "WaitForSpacingAndHV", "DampChargeHold", "InitialKick",
                         "WaitForSettle"], constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    bench.expect_value("Initial Kick's Break2 reading", bench.app.mode.plunger_back_start, plunger_back_start)

    # 3.
    if settle_prompt is None:
        bench.do_nothing("leave Break2 as it is")
    else:
        bench.prompt(settle_prompt)

    bench.expect_states(["StartDampingPWM", "Break2Stuck", "Wait"], SHORT_WAIT_MS)
    bench.expect_event("EV_BREAK2_FAILURE reason", P.EV_BREAK2_FAILURE, "a", reason)

    # 4. break2_ok = 0, so the plunger back is no catch
    bench.prompt(CLOSE_BREAK2)
    bench.expect_value("break2_ok", bench.app.mode.break2_ok, 0)

    # 5.
    bench.do_nothing("the damp runs to its timeout")
    bench.expect_states(["DampTimeout"], constants.TEST_DAMP_TIMEOUT_MS + WAIT_MARGIN_MS)
    bench.expect_gap("Damp Timeout after Start Damping PWM", "StartDampingPWM", "DampTimeout",
                     constants.TEST_DAMP_TIMEOUT_MS)
    bench.expect_event("EV_DAMP_TIMEOUT, the timeout", P.EV_DAMP_TIMEOUT, "a", P.DAMP_TIMEOUT_TIMEOUT)
    bench.expect_no_event("no catch", P.EV_BALL_CAUGHT)


# ---------------------------------------------------------------------------------------- the tests
def test_sensors(bench):
    """G1: every real sensor, read by the firmware."""
    bench.start_in_idle()
    board_ready = not bench.test_failed

    # the beam reads clear with nothing in it, or BEAM_ACTIVE_LOW is the wrong way round
    bench.expect_value("BKBM1 reads clear before it is blocked", bench.app.beam_on, False)
    if board_ready and bench.test_failed:
        bench.stop_suite = True
        print("STOP: BKBM1 reads blocked with nothing in it. Clear it and run again; "
              "if it was clear, BEAM_ACTIVE_LOW is the wrong way round")

    # 1-8.
    bench.prompt(BLOCK_BKBM1)
    bench.prompt(CLEAR_BKBM1)
    bench.prompt(CLOSE_BREAK2)
    bench.prompt(OPEN_BREAK2)
    bench.prompt(SHELL_OFF)
    bench.prompt(SHELL_ON)
    bench.prompt(UNPLUG_REED)
    bench.prompt(PLUG_REED)


def test_kick_from_beam(bench):
    """G2: AUTOKICK, the real beam fires it."""
    constants = bench.constants
    bench.start_charged()

    # 1.
    bench.send("kick")
    bench.expect_states(["DeArmKick", "KickReady", "WaitForSpacing", "ArmKick", "WaitForKick"],
                        constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    bench.expect_value("armed", bench.app.mode.armed, 1)

    # 2.
    bench.prompt(BLOCK_BKBM1)
    bench.expect_states(["KickChargeHold", "KickWithPWAssigned", "DeArmKick"], SHORT_WAIT_MS)
    bench.expect_event("EV_KICK_FIRED with the PW", P.EV_KICK_FIRED, "a", constants.TEST_KICK_PW_US)

    # 3.
    bench.prompt(CLEAR_BKBM1)


def test_arm_timeout(bench):
    """G3: AUTOKICK and no ball: Timeout 2 s after the kick."""
    constants = bench.constants
    bench.start_charged()

    # 1.
    bench.send("kick")
    bench.expect_states(["DeArmKick", "KickReady", "WaitForSpacing", "ArmKick", "WaitForKick"],
                        constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)

    # 2. kick_timer counts from the pass the AUTOKICK arrived, De-arm Kick's
    bench.do_nothing("no ball")
    bench.expect_states(["Timeout"], constants.KICK_ARM_TIMEOUT_MS + WAIT_MARGIN_MS)

    # before the next De-arm Kick, so the gap is from the first
    bench.expect_gap("Timeout 2 s after the kick", "DeArmKick", "Timeout", constants.KICK_ARM_TIMEOUT_MS)
    bench.expect_states(["DeArmKick"], SHORT_WAIT_MS)
    bench.expect_event("EV_ARM_EXPIRED with the PW", P.EV_ARM_EXPIRED, "a", constants.TEST_KICK_PW_US)


def test_ball_already_in_beam(bench):
    """G4: the ball is in the beam before the kick arms: no edge, the once-per-pass check assigns it."""
    constants = bench.constants
    bench.start_charged()

    # 1.
    bench.prompt(BLOCK_BKBM1)

    # 2.
    bench.send("kick")
    bench.expect_states(["DeArmKick", "KickReady", "WaitForSpacing", "ArmKick", "WaitForKick", "KickChargeHold",
                         "KickWithPWAssigned", "DeArmKick"], constants.KICK_MIN_INTERVAL_MS + WAIT_MARGIN_MS)
    bench.expect_event("EV_KICK_FIRED with the PW", P.EV_KICK_FIRED, "a", constants.TEST_KICK_PW_US)

    # 3.
    bench.prompt(CLEAR_BKBM1)


def test_damp_catch(bench):
    """G5: a good damp, the plunger comes home and stays: Ball Caught."""
    damp_catch(bench, CLOSE_BREAK2)


def test_damp_bounce(bench):
    """G6: as G5, but the plunger bounces back out: the catch latch still sees it."""
    damp_catch(bench, TAP_BREAK2)


def test_break2_stuck_clear(bench):
    """G7: Break2 clear at rest and with the plunger out."""
    damp_break2_wrong(bench, OPEN_BREAK2, 0, None, P.BREAK2_STUCK_CLEAR)


def test_break2_stuck_back(bench):
    """G8: Break2 back at rest and with the plunger out."""
    damp_break2_wrong(bench, CLOSE_BREAK2, 1, None, P.BREAK2_STUCK_BACK)


def test_break2_both_wrong(bench):
    """G9: Break2 clear at rest, back with the plunger out."""
    damp_break2_wrong(bench, OPEN_BREAK2, 0, CLOSE_BREAK2, P.BREAK2_BOTH_WRONG)


def test_kick_during_damp(bench):
    """G10: AUTOKICK during a good damp: Damp Done, Coil Off Wait, the real beam fires it."""
    constants = bench.constants

    # 1-3.
    start_good_damp(bench)

    # 4. damp_active, so the damp's Wait takes the AUTOKICK
    bench.send("kick")
    bench.expect_states(["DampDone", "CoilOffWait", "WaitForKick"], constants.DAMP_COIL_OFF_WAIT_MS + WAIT_MARGIN_MS)
    bench.expect_gap("Wait for Kick 50 ms after Damp Done", "DampDone", "WaitForKick", constants.DAMP_COIL_OFF_WAIT_MS)
    bench.expect_value("armed", bench.app.mode.armed, 1)
    bench.expect_event("EV_DAMP_DONE", P.EV_DAMP_DONE, "a", None)

    # 5.
    bench.prompt(BLOCK_BKBM1)
    bench.expect_states(["KickChargeHold", "KickWithPWAssigned", "DeArmKick"], SHORT_WAIT_MS)
    bench.expect_event("EV_KICK_FIRED with the PW", P.EV_KICK_FIRED, "a", constants.TEST_KICK_PW_US)

    # 6.
    bench.prompt(CLEAR_BKBM1)


def test_shell(bench):
    """G11: the real reed: off is Not Ready, unplugged is EV_SHELL_FAILURE and still ready."""
    bench.start_in_idle()

    # 1. shell_monitor_on at boot, so off drops ready
    bench.prompt(SHELL_OFF)
    bench.expect_states(["NotReady"], READY_TIMEOUT_MS)

    # 2.
    bench.prompt(SHELL_ON)
    bench.expect_states(["IdleMode"], READY_TIMEOUT_MS)

    # 3. unplugged is reported, not a fault
    bench.prompt(UNPLUG_REED)
    bench.expect_ready_again()
    bench.expect_event("EV_SHELL_FAILURE, disconnected", P.EV_SHELL_FAILURE, "a", sensors.SHELL_IS_DISCONNECTED)

    # 4.
    bench.prompt(PLUG_REED)
    bench.expect_ready_again()


TESTS = (test_sensors, test_kick_from_beam, test_arm_timeout, test_ball_already_in_beam, test_damp_catch,
         test_damp_bounce, test_break2_stuck_clear, test_break2_stuck_back, test_break2_both_wrong,
         test_kick_during_damp, test_shell)


# ---------------------------------------------------------------------------------------- run
def run_all():
    """Every guided test on a fresh board, then the PASS / FAIL count."""
    test_constants = make_test_constants(False)
    clock = SteppedClock()
    results = []

    # before the first board, so the kicker's pulse times are on this clock; the Bench's waits stop with it too
    set_firmware_clock(clock)
    scenarios.utime = clock
    print("\nGUIDED START")
    print("Before you start: shell on (reed closed and plugged in), BKBM1 clear, Break2 open")
    try:
        suite_stopped = False
        for index, test in enumerate(TESTS):
            # BKBM1 the wrong way round fails every test after G1
            if not suite_stopped:
                # MicroPython drops docstrings, so only the name
                print("\n== G%d %s" % (index + 1, test.__name__))
                bench = GuidedBench(test_constants, results, clock)
                try:
                    test(bench)
                except Exception as error:      # noqa - one broken test must not stop the rest
                    bench.check("ran to the end", False, repr(error))
                    sys.print_exception(error)
                finally:
                    # pins safe even after a crash, the next test starts on a fresh board
                    bench.finish()

                suite_stopped = bench.stop_suite
    finally:
        # scenarios run after this in the same session need the real clock
        set_firmware_clock(utime)
        scenarios.utime = utime

    # the summary at the end
    failures = 0
    for result in results:
        if result[0] == "FAIL":
            failures += 1

    print("\nGUIDED END: %d checks, %d failed" % (len(results), failures))
    for result in results:
        if result[0] == "FAIL":
            print("  FAIL  " + result[1])
