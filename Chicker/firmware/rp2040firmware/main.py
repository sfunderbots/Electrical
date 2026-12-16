# Chicker firmware v2 entry point.
#
# Boot: every power-stage pin is driven to its reset-safe level before anything else is imported
# (CHARGE low, ~DISCHARGE low = dumping, KICK/CHIP low). The mode machine then waits for the battery and the
# first heartbeat from the Pi, and idles until a command arrives. Any exception - including Ctrl-C / Thonny "Stop" - lands in
# the safe state: kick pin low, CHARGE low, bank dumping.
#
# Files on the board: every .py file in this folder, plus canbus/. Old firmware (RoboCup 2026) is in legacy/.

from machine import Pin
import constants

# /* CHANGED: pin names end in _PIN, like KICK_PIN */
Pin(constants.CHARGE_PIN, Pin.OUT, value=0)
Pin(constants.NOT_DISCHARGE_PIN, Pin.OUT, value=0)
Pin(constants.KICK_PIN, Pin.OUT, value=0)
Pin(constants.CHIP_PIN, Pin.OUT, value=0)
# /* END ========================== */

import sys
from hardware.board import Board
# /* CHANGED: app.py is now loop.py, App is MainLoop */
from loop import MainLoop
# /* END ========================== */


def run(constants=constants):
    """Boot the board and loop forever. Any exception ends with every output safe."""
    board = None
    try:
        board = Board(constants)
        # /* CHANGED: app.py is now loop.py, App is MainLoop */
        main_loop = MainLoop(board, constants)
        while True:
            main_loop.run_one_loop()
        # /* END ========================== */
    except BaseException as e:      # noqa - includes KeyboardInterrupt on purpose
        try:
            if board is not None:
                board.safe_shutdown(constants.CHG_DISCHARGE_DEADTIME_MS)
        finally:
            # /* CHANGED: pin names end in _PIN, like KICK_PIN */
            Pin(constants.CHARGE_PIN, Pin.OUT, value=0)
            Pin(constants.NOT_DISCHARGE_PIN, Pin.OUT, value=0)
            Pin(constants.KICK_PIN, Pin.OUT, value=0)
            # /* END ========================== */

        print("chicker stopped, outputs safe:", repr(e))
        if not isinstance(e, KeyboardInterrupt):
            sys.print_exception(e)


if __name__ == "__main__":
    run()
