# /* CHANGED: rewritten 2026-12-14 in the firmware's style, same three classes */
"""Talk to the chicker board over USB serial, or to the simulator through the same functions.

The board prints one line per message (console.write in the firmware):
    T key=value ...      telemetry, every "tlm <ms>"
    E NAME words | code=.. a=.. ...   events (kick fired, damp done, fault, ...), numbers after the |
    L ...                log lines
    C ...                console replies
Commands are the console's typed lines (comms/console.py): "hb", "idle", "charge", "dry kick 500", ...

    link = SerialLink("COM5")     # pip install pyserial, close Thonny first (it holds the port)
    link = SimLink()              # runs the firmware on the simulator
"""

import time

SERIAL_BAUD = 115200
SERIAL_READ_TIMEOUT_S = 0.02
SERIAL_READ_BYTES = 4096
# the simulator runs this long per read
SIM_STEP_MS = 20
NANOSECONDS_PER_SECOND = 1e9


def parse_key_values(line):
    """A "T ..." or "E ..." line to a dict. Numbers become floats, anything else stays text."""
    key_values = {}

    # the first word is the line's kind
    words = line.split()[1:]

    # each key=value word, anything else is skipped
    for word in words:
        if "=" in word:
            key, text_value = word.split("=", 1)

            # numbers first, the checks compare them
            try:
                key_values[key] = float(text_value)
            except ValueError:
                # a state name, e.g. mode=IdleMode
                key_values[key] = text_value

    return key_values


class Link:
    """
    What both links share: splitting the board's lines and keeping what they said.

    Functions:
      1. send: one console line to the board
      2. pump: read what the board printed, sort it by kind
      3. clock: seconds, for the waits in bring_up.py
    """
    def __init__(self):
        # the latest telemetry line, None until the first one
        self.telemetry = None

        # (clock seconds, telemetry dict), for the dump curve
        self.telemetry_history = []

        # every E line, in order
        self.events = []

        # every line, written to the log at the end
        self.lines = []

    def send(self, line):
        """One console line to the board."""
        self._write(line)

    def pump(self, max_wait_s):
        """Read the lines the board printed, waiting at most max_wait_s for the first."""
        for raw_line in self._read_lines(max_wait_s):
            # without the \r the board adds
            line = raw_line.strip()
            if line:
                self.lines.append(line)

                # T = telemetry, E = event, L and C are only logged
                if line.startswith("T "):
                    self.telemetry = parse_key_values(line)
                    self.telemetry_history.append((self.clock(), self.telemetry))
                elif line.startswith("E "):
                    self.events.append(parse_key_values(line))

    def clock(self):
        """Seconds, only differences matter."""
        return time.monotonic()

    def close(self):
        """Nothing to close by default."""
        pass


class SerialLink(Link):
    """The real board on a USB serial port."""
    def __init__(self, port):
        Link.__init__(self)

        # pip install pyserial
        import serial
        self.serial_port = serial.Serial(port, SERIAL_BAUD, timeout=SERIAL_READ_TIMEOUT_S)

        # bytes after the last newline, the rest of the line comes in the next read
        self._unfinished_line = b""

        # ends anything half typed on the board
        self.serial_port.write(b"\r\n")

    def _write(self, line):
        """One line, with the newline the console waits for."""
        self.serial_port.write((line + "\r\n").encode())

    def _read_lines(self, max_wait_s):
        """Every whole line that arrives before max_wait_s, or the first ones that do."""
        deadline = time.monotonic() + max_wait_s
        lines = []
        reading = True

        # a line can come in pieces, so read until one is whole
        while reading:
            chunk = self.serial_port.read(SERIAL_READ_BYTES)
            if chunk:
                # the last piece is the start of a line still coming
                pieces = (self._unfinished_line + chunk).split(b"\n")
                self._unfinished_line = pieces[-1]
                for piece in pieces[:-1]:
                    # a garbled byte must not stop the bring-up
                    lines.append(piece.decode(errors="replace"))

            # stop once a line is in, or the wait is over
            reading = not lines and time.monotonic() < deadline

        return lines

    def close(self):
        """Free the port for Thonny."""
        self.serial_port.close()


class SimLink(Link):
    """The firmware on the simulator, through the same functions (the simulator is out of date)."""
    def __init__(self, sim=None, **sim_settings):
        Link.__init__(self)

        # a test can hand in its own simulator
        if sim is None:
            from sim.harness import Sim
            sim = Sim(**sim_settings)

        self.sim = sim
        self._lines_read = 0

    def clock(self):
        """The simulator's own clock, in seconds."""
        return self.sim.w.now / NANOSECONDS_PER_SECOND

    def _write(self, line):
        """Typed on the simulated USB."""
        self.sim.usb(line)

    def _read_lines(self, max_wait_s):
        """Run the simulator one step, then take what it printed."""
        self.sim.run(SIM_STEP_MS)
        usb_output = self.sim.w.usb_out
        lines = []

        # only the lines printed since the last read
        for output_time, line in usb_output[self._lines_read:]:
            lines.append(line)

        self._lines_read = len(usb_output)
        return lines
# /* END ========================== */
