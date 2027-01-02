# Hand walkthrough: the real MainLoop with both break-beams and the shell reed on their real pins. Every state change
# is printed the pass it happens. It pauses where a hand is needed (PAUSE_PROMPTS); Enter goes on, Enter while
# running pauses. The firmware's clock and the kicker's PIO stop while paused (the pin low), so nothing sees it.
# Fake (no power pillar): battery, HV, DONE and 5 V, from fake_plant.py; the Pi's heartbeat.
# The kicker drives the CAN LED, the real KICK pin is held low.
#
# From flash, in the Thonny shell (python bench/upload.py first):
#   walk speed   import sys; sys.path.insert(0, '/onboard'); import walkthrough; walkthrough.run(True)
#   real speed   ... walkthrough.run(False)
# Checklist: docs/plans/WALKTHROUGH-PLAN.md. Ctrl-C ends it with every pin safe.

import sys
import gc
import utime
from machine import ADC, Pin
from comms import protocol as P
from comms import console
from loop import MainLoop
import fake_plant
from fake_plant import FakePlant
from fake_board import FakeBoard, make_test_constants, BATTERY_V

# ---- walk speed: long enough to see on the LED
WALK_INITIAL_KICK_US = 500000   # [Henry] 0.5 s, so the Initial Kick blink is easy to see
# the kicker refuses any pulse above KICK_MAX_US
WALK_KICK_MAX_US = WALK_INITIAL_KICK_US
# past the 0.5 s pulse, or the power stage reads it stuck high
WALK_PULSE_CHECK_MS = 1000
# time to put a hand in BKBM1 after Arm Kick
WALK_ARM_TIMEOUT_MS = 5000
# a command typed right after a pulse still finds Wait for Spacing waiting
WALK_KICK_SPACING_MS = 3000
# Charge Holds last long enough to see; must stay under the 4500 ms too-slow check
WALK_FULL_CHARGE_MS = 4000.0

# fake_plant's own value, put back at real speed
PLANT_FULL_CHARGE_MS = fake_plant.FULL_CHARGE_MS

# ---- the fake Pi and the fake inputs
HEARTBEAT_PERIOD_MS = 200       # the Pi's 5 Hz
NO_BATTERY_V = 0.0
# above OVERVOLT_V, so the next charge cycle trips it
OVERVOLT_TARGET_V = 230.0

# ---- pausing
# every mode state that waits on something, paused on entry with its triggers (the chart's arrows out of it).
# Not the one-pass states, nor Idle / Charge / Kick Ready / Damp Ready: those wait for a command anyway.
PAUSE_PROMPTS = {
    "WaitForSpacing": "spacing since the last pulse. Triggers: kick (renew), damp, or Enter to let it pass",
    "WaitForKick": "ball in BKBM1; kick (renew, restarts the arm timeout); damp; hv <V> (under 100 V holds it); "
                   "or nothing for the timeout",
    "KickChargeHold": "DONE low fires it. Triggers: kick (renew), damp",
    "WaitForSpacingAndHV": "spacing and hv 180 V. Triggers: damp (renew), kick (kick sheet), hv <V>",
    "DampChargeHold": "Break2 closed for a good damp, open for stuck clear (the Initial Kick reads it); "
                      "damp (renew), kick (kick sheet)",
    "WaitForSettle": "Break2 open for a good damp, leave it for a stuck test; kick (the damp lets it go), "
                     "damp (renew)",
    "Wait": "close Break2 (catch), tap it (bounce); kick (Damp Done); damp (renew); hv 25 (HV floor); "
            "or nothing for the timeout",
    "CoilOffWait": "the coil wait. Triggers: kick (renew), damp, or Enter to let it pass",
}
# every state also leaves by ANY STATE 1 and 2
ANY_STATE_TRIGGERS = "Any state: idle, charge, bat off, hb off, shell off. Then Enter"
# Wait comes back after every duty adjustment: only its first entry pauses
PAUSE_ONLY_FROM = {"Wait": ("StartDampingPWM", "Break2Stuck")}
# every firmware module that reads the clock; each gets the pausable one
CLOCK_MODULES = ("loop", "supervisor", "hardware.board", "hardware.kicker", "hardware.power_stage",
                 "state_machines.sm_base", "state_machines.mode_sm.mode_next_state_logic",
                 "state_machines.mode_sm.mode_output_logic", "fake_plant")
# paused, the loop only waits for typing; interrupts still run
FROZEN_POLL_MS = 5
# a pause waits this long at most for the kick pin to be low (the 2 Hz PWM is low 250 ms of every 500)
KICKER_LOW_WAIT_MS = 1000
TYPED_LINE_MAX = 80

WALK_HELP = ("walkthrough: Enter = go on / pause, pause on|off, bat on|off, hb on|off, hv <V>, "
             "fault uvlo|slow|overvolt, note <text>")


def make_walk_constants(walk_speed, safe_charge):
    """The test constants, with the console on and walk speed's timings."""
    test_constants = make_test_constants(walk_speed)

    # typed commands; telemetry only on "status" or "tlm <ms>"
    test_constants.USB_CONSOLE_ENABLED = True

    # the safe_chg branch (Charged to ~50V) only runs with this
    if safe_charge:
        test_constants.SAFE_CHARGE = 1
    else:
        test_constants.SAFE_CHARGE = 0

    if walk_speed:
        test_constants.DAMP_INITIAL_KICK_US = WALK_INITIAL_KICK_US
        test_constants.DAMP_INITIAL_KICK_MAX_US = WALK_INITIAL_KICK_US
        test_constants.KICK_MAX_US = WALK_KICK_MAX_US
        test_constants.PULSE_CHECK_MS = WALK_PULSE_CHECK_MS
        test_constants.KICK_ARM_TIMEOUT_MS = WALK_ARM_TIMEOUT_MS
        test_constants.KICK_MIN_INTERVAL_MS = WALK_KICK_SPACING_MS
        fake_plant.FULL_CHARGE_MS = WALK_FULL_CHARGE_MS
    else:
        fake_plant.FULL_CHARGE_MS = PLANT_FULL_CHARGE_MS

    return test_constants


class SteppedClock:
    """utime for the firmware, stopped while paused. Ticks wrap, so the offsets are kept as ticks."""
    def __init__(self):
        # ticks_add(0, -1) is the largest tick, the period minus one
        self._tick_mask = utime.ticks_add(0, -1)
        self._paused_ms = 0
        self._paused_us = 0
        self._freeze_start_ms = None
        self._freeze_start_us = None

    def ticks_ms(self):
        """Real ms minus the time spent paused."""
        return (utime.ticks_ms() - self._paused_ms) & self._tick_mask

    def ticks_us(self):
        """Real us minus the time spent paused."""
        return (utime.ticks_us() - self._paused_us) & self._tick_mask

    def ticks_diff(self, newer_ticks, older_ticks):
        return utime.ticks_diff(newer_ticks, older_ticks)

    def ticks_add(self, ticks, delta):
        return utime.ticks_add(ticks, delta)

    def sleep_ms(self, duration_ms):
        utime.sleep_ms(duration_ms)

    def sleep_us(self, duration_us):
        utime.sleep_us(duration_us)

    def freeze(self):
        """From now the firmware's time stands still."""
        self._freeze_start_ms = utime.ticks_ms()
        self._freeze_start_us = utime.ticks_us()

    def thaw(self):
        """The paused time is taken out, so every timer goes on where it stopped."""
        # masked, not ticks_diff: a pause longer than half the us period still comes out right
        self._paused_ms = (self._paused_ms + utime.ticks_ms() - self._freeze_start_ms) & self._tick_mask
        self._paused_us = (self._paused_us + utime.ticks_us() - self._freeze_start_us) & self._tick_mask
        self._freeze_start_ms = None
        self._freeze_start_us = None

    @property
    def frozen(self):
        return self._freeze_start_ms is not None


def set_firmware_clock(clock):
    """Every module in CLOCK_MODULES reads time from this clock (utime puts the real one back)."""
    for module_name in CLOCK_MODULES:
        sys.modules[module_name].utime = clock


def halt_kicker_when_low(kicker):
    """A pulse or hold under way: stop the PIO while the pin is low, so the pause is a low gap.
    Returns (halted, halted_high). Shared with guided.py."""
    halted = False
    halted_low = False
    if not kicker.idle():
        pio_sm = kicker._sm
        wait_start_ms = utime.ticks_ms()
        waited_too_long = False
        while not halted_low and not waited_too_long:
            if kicker.pin_level() == 0:
                pio_sm.active(0)

                # the pin may have risen between the read and the halt
                halted_low = kicker.pin_level() == 0
                if not halted_low:
                    pio_sm.active(1)

            waited_too_long = utime.ticks_diff(utime.ticks_ms(), wait_start_ms) >= KICKER_LOW_WAIT_MS

        # never low within the wait: halt anyway, the caller decides what that means
        if not halted_low:
            pio_sm.active(0)

        halted = True

    halted_high = halted and not halted_low
    return halted, halted_high


class WalkBoard(FakeBoard):
    """The stand-in board, with both break-beams and the shell reed back on their real pins."""
    def __init__(self, constants):
        FakeBoard.__init__(self, constants)

        # the same pins as board.py: BKBM1 drives its pin, BKBM2 is a switch to GND, the reed is flywired to GPIO28
        self.beam = Pin(constants.BREAKBEAM_PIN, Pin.IN)
        self.beam2 = Pin(constants.BKBM2_PIN, Pin.IN, Pin.PULL_UP)

        # as board.py: GPIO9's reset pull-down would drag the reed's voltage down
        self.shell = Pin(constants.SHELL_OFF_PIN, Pin.IN, None)
        self.adc_shell = ADC(Pin(constants.ADC_SHELL_PIN))


class Walkthrough:
    """
    The real MainLoop on the walk board, with the fake plant and the fake Pi, paused where a hand is needed.

    Functions:
      1. run_one_pass: plant, heartbeat, one main loop pass, then print what changed
      2. step: pause on entry to a PAUSE_PROMPTS state, Enter goes on
      3. handle_typed_words: the walkthrough's own commands, the rest go to the firmware's console
    """
    def __init__(self, board, test_constants, clock):
        gc.collect()
        self.board = board
        self.constants = test_constants
        self.clock = clock
        self.walk_speed = test_constants.SLOW_MOTION
        self.app = MainLoop(board, test_constants)
        now_ms = clock.ticks_ms()
        self.plant = FakePlant(board, now_ms)
        self.machines = (("mode", self.app.mode), ("charge", self.app.charge))

        # ---- the fake Pi
        self.heartbeat_on = True
        self._heartbeat_seq = 0

        # backdated, so the first heartbeat goes on the first pass
        self._prev_time_heartbeat = clock.ticks_add(now_ms, -HEARTBEAT_PERIOD_MS)

        # ---- what changed: each machine's last state and when it was entered, and the pins
        self._prev_states = {}
        for machine_name, machine in self.machines:
            self._prev_states[machine_name] = (machine.state_name(), machine.state_start_time)

        self._prev_pins = self._read_pins()

        # real speed only: Wait <-> HV Duty Adjustment is counted, not printed
        self._duty_adjustments = 0

        # ---- pausing: "pause off" runs straight through
        self.pauses_on = True
        self._typed_characters = []

        # a terminal may end a line with CR LF: one Enter, not two
        self._prev_character = None

        # True while a pause holds the kicker's PIO
        self._kicker_halted = False

        # the walkthrough reads the typing, paused or not; the firmware's console only runs the lines
        self.console = self.app.console
        self.app.console = None
        self._firmware_handle = self.console._handle
        self.console._handle = self.handle_typed_words

    # ==================================================================== one pass
    def run_one_pass(self):
        """Plant, heartbeat, one main loop pass, then print what changed. Returns the mode's arrow or None."""
        now_ms = self.clock.ticks_ms()

        # the plant answers what the pins did last pass
        self.plant.update(now_ms)

        # the Pi's heartbeat at 5 Hz, unless "hb off"
        time_since_heartbeat = utime.ticks_diff(now_ms, self._prev_time_heartbeat)
        if self.heartbeat_on and time_since_heartbeat >= HEARTBEAT_PERIOD_MS:
            self._prev_time_heartbeat = now_ms
            self._heartbeat_seq = (self._heartbeat_seq + 1) & P.BYTE_MAX
            self.app.inject_frame(self.constants.CAN_ID_HEARTBEAT, P.encode_heartbeat(self._heartbeat_seq))

        self.app.run_one_loop()

        mode_arrow = self._print_changes(now_ms)
        return mode_arrow

    def _read_pins(self):
        """Both break-beams as the firmware reads them, CHARGE, ~DISCHARGE, and the kicker's LED."""
        app = self.app
        board = self.board
        pin_levels = {"BKBM1 ball": 1 if app.beam_on else 0, "BKBM2 back": 1 if app.plunger_back else 0,
                      "CHARGE": board.charge.value(), "~DISCHARGE": board.not_discharge.value()}

        # at real speed the 30 kHz PWM, sampled once a pass, is noise
        if self.walk_speed:
            pin_levels["kick LED"] = board.kicker.pin_level()

        return pin_levels

    def _print_changes(self, pass_start_ms):
        """S line per state change, P line per pin change. Returns the mode's (from, to), or None."""
        app = self.app
        mode = app.mode
        mode_arrow = None
        for machine_name, machine in self.machines:
            prev_state_name, prev_state_start_ms = self._prev_states[machine_name]
            state_name = machine.state_name()
            to_adjustment = prev_state_name == "Wait" and state_name == "HVDutyAdjustment"
            from_adjustment = prev_state_name == "HVDutyAdjustment" and state_name == "Wait"
            duty_step = machine_name == "mode" and (to_adjustment or from_adjustment)
            if state_name == prev_state_name:
                # no arrow this pass
                pass
            elif duty_step and not self.walk_speed:
                # 40 a second at real speed would slow the loop; Wait keeps its first entry time
                if to_adjustment:
                    self._duty_adjustments += 1

                self._prev_states[machine_name] = (state_name, prev_state_start_ms)
            else:
                entered_ms = machine.state_start_time
                time_in_prev_state_ms = utime.ticks_diff(entered_ms, prev_state_start_ms)
                self._prev_states[machine_name] = (state_name, entered_ms)
                if machine_name == "mode":
                    mode_arrow = (prev_state_name, state_name)

                print("S %8d  %-6s %-19s -> %-19s after %6d ms   beam=%d plunger=%d returned=%d armed=%d "
                      "assigned=%d done=%d hv=%.1f" % (
                          entered_ms, machine_name, prev_state_name, state_name, time_in_prev_state_ms,
                          1 if app.beam_on else 0, 1 if app.plunger_back else 0, mode.plunger_returned,
                          mode.armed, mode.kick_assigned, self.board.done.value(), app.HV_voltage))

                # the count since the last printed arrow
                if self._duty_adjustments:
                    print("S           (%d duty adjustments in Wait)" % self._duty_adjustments)
                    self._duty_adjustments = 0

        self._print_pin_changes(pass_start_ms)
        return mode_arrow

    def _print_pin_changes(self, time_ms):
        """P line per pin that changed since the last look."""
        pin_levels = self._read_pins()
        for pin_name in pin_levels:
            if pin_levels[pin_name] != self._prev_pins[pin_name]:
                print("P %8d  %-10s = %d" % (time_ms, pin_name, pin_levels[pin_name]))

        self._prev_pins = pin_levels

    # ==================================================================== pausing
    def freeze(self):
        """Stop the firmware's time and the kicker's PIO, and show where it stopped."""
        app = self.app
        mode = app.mode
        charge = app.charge
        self.clock.freeze()
        self._halt_kicker_when_low()
        now_ms = self.clock.ticks_ms()
        print("-- paused: mode %s (%d ms) | charge %s (%d ms) | beam=%d plunger=%d returned=%d armed=%d "
              "assigned=%d kick_req=%d damp_req=%d break2_ok=%d done=%d hv=%.1f" % (
                  mode.state_name(), mode.time_since_state_start(now_ms),
                  charge.state_name(), charge.time_since_state_start(now_ms),
                  1 if app.beam_on else 0, 1 if app.plunger_back else 0, mode.plunger_returned, mode.armed,
                  mode.kick_assigned, mode.new_kick_request, mode.new_damp_request, mode.break2_ok,
                  self.board.done.value(), app.HV_voltage))

    def step(self):
        """One loop turn: paused, wait for typing; running, one pass, pausing on entry to a PAUSE_PROMPTS state."""
        if self.clock.frozen:
            # the beam interrupts still run, so a hand or the switch shows before the next Enter
            self._print_pin_changes(self.clock.ticks_ms())
            self._read_typing()
            utime.sleep_ms(FROZEN_POLL_MS)
        else:
            mode_arrow = self.run_one_pass()
            if self.pauses_on and self._pauses_here(mode_arrow):
                self.freeze()
                print("-- " + PAUSE_PROMPTS[mode_arrow[1]])
                print("-- " + ANY_STATE_TRIGGERS)

            self._read_typing()

    def _pauses_here(self, mode_arrow):
        """True if the mode just entered a PAUSE_PROMPTS state, from an allowed state if PAUSE_ONLY_FROM lists it."""
        pauses = False
        if mode_arrow is not None and mode_arrow[1] in PAUSE_PROMPTS:
            from_state_name, to_state_name = mode_arrow
            allowed_from = PAUSE_ONLY_FROM.get(to_state_name)
            pauses = allowed_from is None or from_state_name in allowed_from

        return pauses

    def thaw(self):
        """The kicker's PIO goes on from where it stopped, then the firmware's time."""
        if self._kicker_halted:
            self.board.kicker._sm.active(1)
            self._kicker_halted = False

        self.clock.thaw()

    def _halt_kicker_when_low(self):
        """A pulse or hold under way: stop the PIO while the pin is low, so the pause is a low gap."""
        halted, halted_high = halt_kicker_when_low(self.board.kicker)

        # the walkthrough's kicker is the LED, so a high halt is only reported
        if halted_high:
            self._say("kick pin never went low: halted high")

        if halted:
            self._kicker_halted = True

    def _read_typing(self):
        """Typed characters, paused or not. Enter alone goes on or pauses; any other line is a command."""
        chars_read = 0
        character = console.read_char()
        while character is not None:
            second_half_of_crlf = character == "\n" and self._prev_character == "\r"
            if second_half_of_crlf:
                # the CR already ended this line
                pass
            elif character == "\n" or character == "\r":
                line = "".join(self._typed_characters).strip()
                self._typed_characters = []
                self._run_typed_line(line)
            elif len(self._typed_characters) < TYPED_LINE_MAX:
                self._typed_characters.append(character)

            self._prev_character = character
            chars_read += 1
            if chars_read < self.constants.USB_CHARS_PER_LOOP:
                character = console.read_char()
            else:
                # the rest waits, so a long paste can't hold up the loop
                character = None

    def _run_typed_line(self, line):
        """Enter alone: paused -> go on; running -> pause now."""
        if line == "" and self.clock.frozen:
            self.thaw()
        elif line == "":
            self.freeze()
        else:
            # the firmware's console, with the walkthrough's words first
            self.console.handle(line)

    # ==================================================================== typed commands
    def _say(self, message):
        """Reply to a walkthrough command."""
        print("W " + message)

    def handle_typed_words(self, words):
        """switch (command word): the walkthrough's commands, anything else is the firmware's."""
        command_word = words[0].lower()
        plant = self.plant
        if command_word == "pause":
            if words[1] == "on":
                self.pauses_on = True
                self._say("pauses in: " + " ".join(PAUSE_PROMPTS))
            elif words[1] == "off":
                self.pauses_on = False
                self._say("no pauses, Enter still pauses")
            else:
                self._say("pause on|off")

        elif command_word == "bat":
            if words[1] == "off":
                plant.battery_voltage = NO_BATTERY_V
                self._say("battery %.1f V" % plant.battery_voltage)
            elif words[1] == "on":
                plant.battery_voltage = BATTERY_V
                self._say("battery %.1f V" % plant.battery_voltage)
            else:
                self._say("bat on|off")

        elif command_word == "hb":
            # "hb" alone is the firmware's single heartbeat
            if len(words) == 1:
                self._firmware_handle(words)
            elif words[1] == "off":
                self.heartbeat_on = False
                self._say("heartbeat stopped")
            elif words[1] == "on":
                self.heartbeat_on = True
                self._say("heartbeat at 5 Hz")
            else:
                self._say("hb on|off")

        elif command_word == "hv":
            # the plant goes on from here: charges, dumps or drains as the pins say
            plant.HV_voltage = float(words[1])
            self._say("bank set to %.1f V" % plant.HV_voltage)

        elif command_word == "fault":
            # each shows on the next charge cycle; Disabled is one-way, so restart after
            if words[1] == "uvlo":
                plant.charger_dead = True
                self._say("charger dead: next CHARGE edge gets no DONE")
            elif words[1] == "slow":
                plant.done_stuck_high = True
                self._say("DONE stuck high from the next cycle")
            elif words[1] == "overvolt":
                plant.target_HV = OVERVOLT_TARGET_V
                self._say("charger target %.0f V from the next cycle" % plant.target_HV)
            else:
                self._say("fault uvlo|slow|overvolt")

        elif command_word == "note":
            # marks what was just done, between the S lines
            print("N %8d  %s" % (self.clock.ticks_ms(), " ".join(words[1:])))

        elif command_word == "help":
            self._say(WALK_HELP)
            self._firmware_handle(words)

        else:
            self._firmware_handle(words)


def run(walk_speed, safe_charge=False):
    """The walkthrough: type commands, watch the S / P / E lines and the LED, Enter at each pause. Ctrl-C ends it."""
    test_constants = make_walk_constants(walk_speed, safe_charge)
    clock = SteppedClock()

    # before the board, so the kicker's last pulse time is on this clock too
    set_firmware_clock(clock)
    board = WalkBoard(test_constants)
    try:
        walkthrough = Walkthrough(board, test_constants, clock)
        settle_ms = test_constants.DAMP_SETTLE_PW_MULTIPLE * test_constants.DAMP_INITIAL_KICK_US // 1000
        if walk_speed:
            speed_name = "walk speed"
        else:
            speed_name = "real speed"

        print("walkthrough, %s: kick %d us, Initial Kick %d us, settle %d ms, spacing %d ms, arm timeout %d ms, "
              "coil off %d ms" % (
                  speed_name, test_constants.TEST_KICK_PW_US, test_constants.DAMP_INITIAL_KICK_US, settle_ms,
                  test_constants.KICK_MIN_INTERVAL_MS, test_constants.KICK_ARM_TIMEOUT_MS,
                  test_constants.DAMP_COIL_OFF_WAIT_MS))
        print("type: charge, kick %d, damp %d %g %d, idle, help. Enter pauses / goes on" % (
            test_constants.TEST_KICK_PW_US, test_constants.TEST_DAMP_FREQ_HZ,
            test_constants.TEST_DAMP_DUTY_PERCENT, test_constants.TEST_DAMP_TIMEOUT_MS))

        # Ctrl-C is the way out
        while True:
            walkthrough.step()
    finally:
        board.safe_shutdown(test_constants.CHG_DISCHARGE_DEADTIME_MS)

        # scenarios run after this in the same session need the real clock
        set_firmware_clock(utime)
        print("walkthrough stopped, outputs safe")
