# USB serial command console - lets the bench / a laptop drive the board with no robot or CAN adapter.
#
# Command shortcuts (kick, damp, idle, ...) are encoded with protocol.py and injected through the
# SAME decoder and mode machine as a real CAN frame. Only the transport differs.
#
#   can <id> <b0> [b1 ...]        raw frame, hex (e.g. "can 2A1 00 E8 03 00 00")
#   idle | charge                 MODE frames (MODE_IDLE / MODE_CHARGE)
#   kick <us>                     KICK frame = MODE_AUTOKICK: kick with this pulse width when the ball breaks the beam
#   damp <hz> <duty%> [timeout_ms] [init_kick_us]     MODE_DAMP
#   shell <0|1>                   0 = ignore the shell switch, 1 = check it
#   hb                            one heartbeat (the board needs one at least every 5 s, like the Pi sends)
#   legacy <mode> <value> <duty>  old 0x2AA frame
#   tlm <ms>                      telemetry period, 0 = off
#   status | info | help
#   dry kick <us> | dry pwm <hz> <duty%> <ms> | dry abort
#                                 bench only: fires the kicker directly, allowed only in Idle with
#                                 the bank dumped below DRY_FIRE_MAX_V (no energy behind it)

import sys
from comms import protocol as P

# ---- non-blocking USB serial I/O (the simulator replaces read_char / write) ----------------------
_poll = None


def read_char():
    """One character from USB if one is waiting, else None. Never blocks."""
    global _poll
    if _poll is None:
        import select
        _poll = select.poll()
        _poll.register(sys.stdin, select.POLLIN)

    character = None
    if _poll.poll(0):
        character = sys.stdin.read(1)

    return character


def write(line):
    """One line to USB (telemetry "T ...", events "E ...", logs "L ...", replies "C ...")."""
    print(line)


class Console:
    """USB console for bench testing: typed commands go in as CAN frames."""
    def __init__(self, constants, app):
        self.constants = constants
        self.app = app
        self._typed_characters = []
        self._heartbeat_seq = 0

    def poll(self):
        """Collect typed characters and run each finished line. Never blocks."""
        chars_read = 0
        character = read_char()
        while character is not None:
            if character == "\n" or character == "\r":
                line = "".join(self._typed_characters).strip()
                self._typed_characters = []
                if line:
                    self.handle(line)
            elif len(self._typed_characters) < self.constants.USB_LINE_MAX:
                self._typed_characters.append(character)

            chars_read += 1
            if chars_read < self.constants.USB_CHARS_PER_LOOP:
                character = read_char()
            else:
                # the rest waits, so a long paste can't hold up the loop
                character = None

    def _out(self, message):
        """Reply to the person typing."""
        write("C " + message)

    def handle(self, line):
        """Run one typed line, a typo must not stop the board."""
        try:
            self._handle(line.split())
        except (ValueError, IndexError) as e:
            self._out("error: %s (%s)" % (line, e))

    def _frame(self, can_id, data):
        """Send the typed command through the same path as a real CAN frame."""
        self.app.inject_frame(can_id, data)

    def _handle(self, words):
        """switch (command word): what each typed command does."""
        constants = self.constants
        command_word = words[0].lower()
        if command_word == "can" and not constants.USB_CAN_INJECT_ENABLED:
            self._out("can injection disabled in constants.py")
        elif command_word == "can":
            can_id = int(words[1], 16)
            data = bytes([int(word, 16) for word in words[2:]])
            self._frame(can_id, data)
        elif command_word == "idle":
            self._frame(constants.CAN_ID_MODE, P.encode_mode(P.MODE_IDLE))
        elif command_word == "charge":
            self._frame(constants.CAN_ID_MODE, P.encode_mode(P.MODE_CHARGE))
        elif command_word == "kick":
            self._frame(constants.CAN_ID_KICK, P.encode_kick(int(words[1]), P.TRIGGER_BEAM))
        elif command_word == "damp":
            damp_timeout_ms = int(words[3]) if len(words) > 3 else 0
            initial_kick_us = int(words[4]) if len(words) > 4 else 0
            damp_freq = int(words[1])
            damp_duty_percent = float(words[2])
            data = P.encode_damp(damp_freq, damp_duty_percent, damp_timeout_ms, initial_kick_us)
            self._frame(constants.CAN_ID_DAMP, data)
        elif command_word == "shell":
            # /* CHANGED: was CAN_ID_SHELL_CHECK, encode_shell_check */
            self._frame(constants.CAN_ID_SHELL_MONITOR, P.encode_shell_monitor(int(words[1])))
            # /* END ========================== */
        elif command_word == "hb":
            self._heartbeat_seq = (self._heartbeat_seq + 1) & P.BYTE_MAX
            self._frame(constants.CAN_ID_HEARTBEAT, P.encode_heartbeat(self._heartbeat_seq))
        elif command_word == "legacy":
            self._frame(constants.CAN_ID_LEGACY, P.encode_legacy(int(words[1]), int(words[2]), int(words[3])))
        elif command_word == "tlm":
            self.app.telemetry_period_ms = int(words[1])
        elif command_word == "status":
            self.app.print_telemetry()
        elif command_word == "info":
            self.app.print_info()
        elif command_word == "dry":
            self.app.dry_fire(words[1], words[2:])
        elif command_word == "help":
            self._out("can idle charge kick damp shell hb legacy tlm status info dry help")
        else:
            self._out("unknown command: " + command_word)
