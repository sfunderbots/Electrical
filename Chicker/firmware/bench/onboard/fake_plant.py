# /* NEW ========================== */
# Fake capacitor bank and LT3750 for USB-only tests. Answers what the firmware really drives:
# CHARGE rising edge -> DONE high and the bank charges, DONE low at the target; dump on -> the bank
# decays; each kick pulse and the damp PWM drain it. Rough numbers, the state machines only need
# the right order of events. Faults are switched on by the tests.
#
# Demo (the whole firmware, typed commands, a ball arrives by itself once armed), from Chicker/firmware:
#   normal speed   mpremote mount . run bench/onboard/fake_plant.py
#   slow motion    mpremote mount . exec "import sys; sys.path.insert(0, '/remote/bench/onboard');
#                                         import fake_plant; fake_plant.run_demo(True)"
# See docs/plans/BOARD-TEST-PLAN.md, Session 1.

import math
import utime

# ---- the bank and charger, [BENCH] all of them
TARGET_HV_V = 210.0             # LT3750 stop point (Steven measured 203-216 V)
FULL_CHARGE_MS = 2500.0         # empty to full, the real time is measured on the bench
DUMP_TAU_MS = 2000.0            # 1k dump resistors x 2 mF
LEAK_TAU_MS = 300000.0          # slow self-discharge, so the 5 s top-off has something to do
KICK_DROP_V = 6.5               # one 500 us kick at full voltage (RoboCup table)
HOLD_DRAIN_V_PER_S = 20.0       # damp PWM, a guess until the bench hold-power sweep
# a "DONE stuck high" charger still charges, this many times slower
SLOW_CHARGER_FACTOR = 10.0

# ---- the demo's ball
BALL_ARRIVES_MS = 300           # after the kick is armed
BALL_IN_BEAM_MS = 200
SLOW_BALL_ARRIVES_MS = 1500
SLOW_BALL_IN_BEAM_MS = 1000
DEMO_TELEMETRY_PERIOD_MS = 500
HEARTBEAT_PERIOD_MS = 200       # the Pi's 5 Hz


class FakePlant:
    """
    The bank and the LT3750, moved one step before every main loop pass.

    Functions:
      1. update: read the real CHARGE / ~DISCHARGE pins and the kicker, move HV and DONE
    """
    def __init__(self, board, now_ms):
        self.board = board
        self.HV_voltage = 0.0

        # the LT3750 is mid-cycle: DONE high
        self.charging = False
        self.battery_voltage = board.adc_batt.voltage

        # ---- faults the tests switch on
        # no DONE edge: UVLO / thermal shutdown
        self.charger_dead = False

        # DONE never drops: too slow to charge
        self.done_stuck_high = False

        # set above OVERVOLT_V for the overvoltage test
        self.target_HV = TARGET_HV_V
        self.hold_drain_V_per_s = HOLD_DRAIN_V_PER_S

        self._prev_charge_pin = 0
        self._prev_kick_pulses = board.kicker.pulses
        self._prev_time_ms = now_ms

    def update(self, now_ms):
        """One step: what the pins and the kicker did since the last step."""
        board = self.board
        kicker = board.kicker
        elapsed_ms = utime.ticks_diff(now_ms, self._prev_time_ms)
        self._prev_time_ms = now_ms
        charge_pin = board.charge.value()
        dumping = board.not_discharge.value() == 0
        charge_rising_edge = charge_pin == 1 and self._prev_charge_pin == 0
        self._prev_charge_pin = charge_pin

        # ---- the charger
        # only a CHARGE rising edge starts a cycle
        if charge_rising_edge and not self.charger_dead:
            self.charging = True

        # CHARGE low stops it at once
        if charge_pin == 0:
            self.charging = False

        if self.charging:
            # constant power: V squared grows evenly with time
            charge_step = self.target_HV * self.target_HV * elapsed_ms / FULL_CHARGE_MS
            if self.done_stuck_high:
                charge_step = charge_step / SLOW_CHARGER_FACTOR

            HV_squared = self.HV_voltage * self.HV_voltage + charge_step
            self.HV_voltage = min(math.sqrt(HV_squared), self.target_HV)

            # the LT3750 stops at its target, a stuck one never does
            if self.HV_voltage >= self.target_HV and not self.done_stuck_high:
                self.charging = False

        # ---- what drains the bank
        if dumping:
            self.HV_voltage = self.HV_voltage * math.exp(-elapsed_ms / DUMP_TAU_MS)
        else:
            self.HV_voltage = self.HV_voltage * math.exp(-elapsed_ms / LEAK_TAU_MS)

        if kicker.pwm_running:
            self.HV_voltage = self.HV_voltage - self.hold_drain_V_per_s * elapsed_ms / 1000.0

        new_kick_pulses = kicker.pulses - self._prev_kick_pulses
        self._prev_kick_pulses = kicker.pulses
        self.HV_voltage = self.HV_voltage - KICK_DROP_V * new_kick_pulses
        self.HV_voltage = max(self.HV_voltage, 0.0)

        # ---- to the fake inputs
        # set high then low in one step on a full bank: the pulse only the DONE latch catches
        if charge_rising_edge and not self.charger_dead:
            board.done.set_level(1)

        done_level = 1 if self.charging else 0
        board.done.set_level(done_level)
        board.fake_HV.voltage = self.HV_voltage
        board.adc_batt.voltage = self.battery_voltage


# ---------------------------------------------------------------------------------------- demo
def run_demo(slow_motion):
    """The whole firmware on the fake plant: type commands, watch the LED and the telemetry."""
    import sys

    # mpremote mount puts the PC's firmware folder at /remote
    sys.path.insert(0, "/remote/rp2040firmware")
    sys.path.insert(0, "/remote/bench/onboard")
    from comms import protocol as P
    from fake_board import FakeBoard, make_test_constants
    # /* CHANGED: app.py is now loop.py, App is MainLoop */
    from loop import MainLoop
    # /* END ========================== */

    test_constants = make_test_constants(slow_motion)

    # typed commands, as on the bench
    test_constants.USB_CONSOLE_ENABLED = True
    test_constants.USB_TELEMETRY_PERIOD_MS = DEMO_TELEMETRY_PERIOD_MS
    if slow_motion:
        ball_arrives_ms = SLOW_BALL_ARRIVES_MS
        ball_in_beam_ms = SLOW_BALL_IN_BEAM_MS
    else:
        ball_arrives_ms = BALL_ARRIVES_MS
        ball_in_beam_ms = BALL_IN_BEAM_MS

    board = FakeBoard(test_constants)
    try:
        app = MainLoop(board, test_constants)
        now_ms = utime.ticks_ms()
        plant = FakePlant(board, now_ms)
        prev_time_heartbeat = now_ms
        heartbeat_seq = 0
        armed_since_ms = None
        ball_in_since_ms = None
        print("demo: type charge, kick %d, damp %d %g, idle. Ctrl-C ends with every pin safe" % (
            test_constants.TEST_KICK_PW_US, test_constants.TEST_DAMP_FREQ_HZ,
            test_constants.TEST_DAMP_DUTY_PERCENT))
        while True:
            now_ms = utime.ticks_ms()
            plant.update(now_ms)

            # the Pi's heartbeat, so the board stays ready
            if utime.ticks_diff(now_ms, prev_time_heartbeat) >= HEARTBEAT_PERIOD_MS:
                prev_time_heartbeat = now_ms
                heartbeat_seq = (heartbeat_seq + 1) & P.BYTE_MAX
                app.inject_frame(test_constants.CAN_ID_HEARTBEAT, P.encode_heartbeat(heartbeat_seq))

            # the ball: arrives a while after arming, leaves again
            # /* CHANGED: was Kick's or Damp's armed */
            armed = app.mode.armed == 1
            # /* END ========================== */
            if armed and armed_since_ms is None:
                armed_since_ms = now_ms
            elif not armed:
                armed_since_ms = None

            ball_due = armed_since_ms is not None and \
                utime.ticks_diff(now_ms, armed_since_ms) >= ball_arrives_ms
            if ball_due and ball_in_since_ms is None:
                ball_in_since_ms = now_ms
                board.set_beam(True)
            elif ball_in_since_ms is not None and \
                    utime.ticks_diff(now_ms, ball_in_since_ms) >= ball_in_beam_ms:
                ball_in_since_ms = None
                armed_since_ms = None
                board.set_beam(False)

            app.run_one_loop()
    finally:
        board.safe_shutdown(test_constants.CHG_DISCHARGE_DEADTIME_MS)
        print("demo stopped, outputs safe")


# "mpremote run" runs this file as __main__, normal speed
if __name__ == "__main__":
    run_demo(False)
# /* END ========================== */
