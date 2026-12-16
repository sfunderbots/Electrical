# Chicker firmware v2 entry point.
#
# Boot: every power-stage pin is driven to its reset-safe level before anything else is imported
# (CHARGE low, ~DISCHARGE low = dumping, KICK/CHIP low). The mode machine then waits for the battery and the
# first heartbeat from the Pi, and idles until a command arrives. Any exception - including Ctrl-C / Thonny "Stop" - lands in
# the safe state: kick pin low, CHARGE low, bank dumping. Any exception but Ctrl-C then blinks a fault code on the
# CAN LED until a power cycle: a power-stage crash its own (its EV_FAULT went out last pass), any other F_CRASH,
# after sending EV_FAULT (F_CRASH) (docs/plans/POWER-STAGE-PLAN.md).
#
# Files on the board: every .py file in this folder, plus canbus/. Old firmware (RoboCup 2026) is in legacy/.

from machine import Pin
import constants

Pin(constants.CHARGE_PIN, Pin.OUT, value=0)
Pin(constants.NOT_DISCHARGE_PIN, Pin.OUT, value=0)
Pin(constants.KICK_PIN, Pin.OUT, value=0)
Pin(constants.CHIP_PIN, Pin.OUT, value=0)

import sys
import utime
from comms import protocol as P
from hardware.board import Board, fault_blink_level
from hardware.power_stage import PowerStageError
from loop import MainLoop


# the crash path, after the pins are safe
def _send_crash_event(constants, board, main_loop):
    """One best-effort EV_FAULT (F_CRASH), so the Pi knows why before STATUS stops."""
    if board is not None:
        # b = the last HV reading, as every EV_FAULT carries
        HV_tenths = 0
        if main_loop is not None:
            HV_tenths = int(main_loop.HV_voltage * 10)

        # a dead CAN bus must not stop the blink
        try:
            event_frame = P.encode_event(P.EV_FAULT, P.F_CRASH, HV_tenths, 0)
            board.can.send(constants.CAN_ID_EVENT, event_frame)
        except Exception:      # noqa - best effort only
            pass


def _no_watchdog():
    """The watchdog never started (crash in the first 3 s, or switched off), nothing to feed."""
    pass


def _stay_crashed(constants, main_loop, fault_code):
    """Blink the fault code until a power cycle. Feeds the watchdog so the board never restarts and charges again."""
    led = Pin(constants.CAN_LED_PIN, Pin.OUT, value=0)
    feed_watchdog = _no_watchdog
    if main_loop is not None and main_loop.wdt is not None:
        feed_watchdog = main_loop.wdt.feed

    # Ctrl-C still ends it, so Thonny gets the REPL
    crash_time_ms = utime.ticks_ms()
    while True:
        feed_watchdog()
        time_crashed_ms = utime.ticks_diff(utime.ticks_ms(), crash_time_ms)

        # dark pause = crashed; Disabled's is lit
        led.value(fault_blink_level(fault_code, time_crashed_ms, 0, constants))
        utime.sleep_ms(constants.FAULT_BLINK_STEP_MS)


def run(constants=constants):
    """Boot the board and loop forever. Any exception ends with every output safe, blinking until a power cycle."""
    board = None
    main_loop = None
    try:
        board = Board(constants)
        main_loop = MainLoop(board, constants)
        while True:
            main_loop.run_one_loop()
    except BaseException as e:      # noqa - includes KeyboardInterrupt on purpose
        try:
            if board is not None:
                board.safe_shutdown(constants.CHG_DISCHARGE_DEADTIME_MS)
        finally:
            Pin(constants.CHARGE_PIN, Pin.OUT, value=0)
            Pin(constants.NOT_DISCHARGE_PIN, Pin.OUT, value=0)
            Pin(constants.KICK_PIN, Pin.OUT, value=0)
            # once the chipper is on a PIO, only this stops a runaway CHIP pin
            Pin(constants.CHIP_PIN, Pin.OUT, value=0)

        print("chicker stopped, outputs safe:", repr(e))
        if not isinstance(e, KeyboardInterrupt):
            sys.print_exception(e)

            # tell the Pi, then stay crashed; a restart would charge the faulted hardware again
            if isinstance(e, PowerStageError):
                # its EV_FAULT went out last pass
                fault_code = e.fault_code
            else:
                fault_code = P.F_CRASH
                _send_crash_event(constants, board, main_loop)

            _stay_crashed(constants, main_loop, fault_code)


if __name__ == "__main__":
    run()
