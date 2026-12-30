# Chicker CAN protocol v2 (+ legacy 0x2AA). Pure functions, no hardware access.
# Imported by the firmware, the simulator and the bench tools so both ends always agree.
#
# All multi-byte fields are little-endian. IDs live in constants.py.
#
# robot -> board (each frame is one of the four modes on Henry's mode chart)
#   MODE       [mode]                                  0 = MODE_IDLE (dump), 1 = MODE_CHARGE (charge and hold)
#   KICK       [width_us u16, arm_ms u16]              MODE_AUTOKICK: kick when the ball breaks the beam.
#                                                      arm_ms is ignored: an armed kick with no ball
#                                                      expires after a fixed 2 s
#                                                      (KICK_ARM_TIMEOUT_MS, EVENT ARM_EXPIRED)
#   DAMP       [freq_hz u16, duty u16, hold_ms u16, init_kick_us u16]
#                                                      MODE_DAMP. duty in 0.01 % units; hold_ms = the damp
#                                                      timeout; freq / hold_ms / init_kick_us 0 = default
#   SHELL_MONITOR [monitor_on]                         1 = monitor the shell, 0 = ignore it. Lasts until reboot.
#                                                      The board answers with EVENT SHELL_READING when it changes
#   HEARTBEAT  [seq]                                   5 Hz keep-alive from the Pi
#   LEGACY     [mode, value u16, duty]                 old frame, mapped onto the commands above
#
# decode() only returns GOOD commands: known ID, right length, option byte known (numbers are capped later).
# Anything else comes back with a reject reason and must not change what the board is doing.
# board -> robot
#   STATUS     [mode_state, flags, hv_V, fault]        every 50 ms, or within 5 ms of a change
#   EVENT      [code, a u16, b u16, c u16]

# The chart's modes. MODE frames carry MODE_IDLE / MODE_CHARGE; KICK and DAMP frames are the other two.
MODE_IDLE = 0
MODE_CHARGE = 1
MODE_AUTOKICK = 2
MODE_DAMP = 3

# The old 0x2AA frame numbers its modes differently
LEGACY_MODE_IDLE = 0
LEGACY_MODE_AUTOKICK = 1
LEGACY_MODE_DAMP = 2
LEGACY_MODE_CHARGE = 3

# Shortest valid frames (bytes)
MODE_FRAME_LENGTH = 1
SHELL_MONITOR_FRAME_LENGTH = 1
KICK_FRAME_LENGTH = 4
DAMP_FRAME_LENGTH = 8
LEGACY_FRAME_LENGTH = 4

# Largest values that fit in one and two bytes
BYTE_MAX = 0xFF
TWO_BYTES_MAX = 0xFFFF

# DAMP duty is sent in 0.01 % steps
DUTY_STEPS_PER_PERCENT = 100

# Command kinds produced by decode()
CMD_MODE = 1
CMD_AUTOKICK = 2
CMD_DAMP = 3
CMD_HEARTBEAT = 4
CMD_SHELL_MONITOR = 5
# the kinds the mode machine acts on (CAN Receive's "command frame?")
COMMAND_KINDS = (CMD_MODE, CMD_AUTOKICK, CMD_DAMP)

# Rejection reasons (EVENT CMD_REJECTED, field c)
REJ_BAD_LENGTH = 1
REJ_BAD_VALUE = 2
REJ_OUT_OF_RANGE = 3
REJ_NOT_CHARGING = 4
# not sent since 2026-12-18: a command refused while not ready is always NOT_READY (supervisor chart)
REJ_FAULTED = 5
REJ_UNKNOWN_ID = 6        # only for an ID inside the chicker block, 0x2A0-0x2AF
REJ_HV_NOT_READY = 7
REJ_KICKER_UNAVAILABLE = 8
REJ_NOT_READY = 9         # command while ready == 0
REJ_UNHANDLED = 10        # decode passed a frame kind CAN Receive has no branch for (firmware bug)

# Fault codes (STATUS byte 3, EVENT FAULT a), grouped by source. Byte 3 keeps the latest one until reboot.
F_NONE = 0
# ---- one digit, not the power stage: 1-4 the charge machine (Disabled, lit pause), 5-6 the board
F_CHG_UVLO_THERMAL = 1    # no DONE rising edge after a toggle: LT3750 UVLO / thermal shutdown (element 8)
F_CHG_TOO_SLOW = 2        # DONE still high 4500 ms after the toggle (element 10)
F_CHG_OVERVOLT = 3        # HV >= 225 V, 3 readings in a row (X-1). EVENT b = the reading, dV. Was F_OVERVOLT
F_CHG_NOT_GRANTED = 4     # the power stage never let CHARGE go high within 1 s (Charge Toggle Wait)
F_CAN_INIT = 5            # CAN start failed at power-up (Supervisor), was 4
F_CRASH = 6               # an exception reached main.py: the board stays crashed, blinking this code. Was 5
# 7-10 unused
# ---- the power stage, in its chart's order; each latches power_disabled, the board keeps running safe
F_DRIVER_SELFTEST = 11    # a driver's boot self-test failed (Kick/Chip Action), was F_KICKER_SELFTEST = 5
F_NO_PULSE_AFTER_FIRE = 12    # no rising edge within 10 ms of a fire
F_STUCK_HIGH_AFTER_FIRE = 13  # rose but never fell within 10 ms of a fire
F_PULSE_AFTER_STOP = 14       # a rising edge within 10 ms after a stop PWM
F_STUCK_HIGH_AFTER_STOP = 15  # pin still high 10 ms after a stop PWM, was F_KICKER_READBACK = 6
F_STUCK_HIGH_AT_REST = 16     # pin high while the driver is idle
F_FIRE_WHILE_CHARGING = 17    # a fire or PWM start asked while CHARGE is on
F_CHARGE_AND_DISCHARGE = 18   # charge_req and discharge_req both on (Pins)
F_CHG_PIN_READBACK = 19       # CHARGE / ~DISCHARGE don't read back as written (Pins)
# F_KICKER_REFUSED (was 7) removed: the driver refuses only after a failed self-test, which is 11

# Events, grouped as supervisor_tables.png numbers them
# ---- board and link
EV_BOOT = 1               # a = reset cause, c = FW major*100 + minor
EV_FAULT = 2              # a = fault code, b = HV at the time dV
EV_SAFE_CHG_DONE = 3      # b = HV dV: safe_chg bench test finished, Disabled until a power cycle (page 5)
EV_CMD_REJECTED = 4       # a = CAN id, b = command kind, c = reason
EV_HEARTBEAT_LOST = 5     # a = heartbeat gaps so far, b = HV dV
EV_HEARTBEAT_ACQUIRED = 6 # b = HV dV
# ---- kick and damp
EV_KICK_FIRED = 7         # a = width_us, b = HV dV before the kick, c = HV dV after it (PW/1000 + 25 ms later)
EV_ARM_EXPIRED = 8        # a = kick width, b = HV dV: armed, no ball within 2 s
EV_DAMP_DONE = 9          # a = hold_ms actual, b = HV dV before the Initial Kick, c = HV dV at the end: kicked
EV_BALL_CAUGHT = 10       # a = hold_ms actual, b = HV dV before the Initial Kick, c = HV dV at the end: caught
EV_DAMP_TIMEOUT = 11      # a = DAMP_TIMEOUT_* reason, b = HV dV before the Initial Kick, c = HV dV at the end
# ---- sensors
EV_BREAK2_FAILURE = 12    # a = BREAK2_* reason, b = HV dV
EV_SHELL_FAILURE = 13     # a = 2 reed disconnected, b = V_shell_avg (dV), c = shell_monitor_on
EV_SHELL_READING = 14     # a = 0 on, 1 off, 2 reed disconnected, 3 not read yet, b = V_shell_avg (dV), c = shell_monitor_on

# EV_DAMP_TIMEOUT a: why the damp ended
DAMP_TIMEOUT_TIMEOUT = 1  # damp_timer reached the timeout
DAMP_TIMEOUT_HV_FLOOR = 2 # HV fell to 30 V
DAMP_TIMEOUT_BOTH = 3     # else: both in the same pass

# EV_BREAK2_FAILURE a: which reading was wrong
BREAK2_STUCK_CLEAR = 1    # "clear" at rest and with the plunger out: missing, unplugged or frozen "clear"
BREAK2_STUCK_BACK = 2     # "back" at rest and with the plunger out: frozen "back"
BREAK2_BOTH_WRONG = 3     # else: "clear" at rest, "back" out (flickering, wired inverted)

# USB only, so a person can read the E lines without the tables
EVENT_NAMES = ("NONE", "BOOT", "FAULT", "SAFE_CHG_DONE", "CMD_REJECTED", "HEARTBEAT_LOST", "HEARTBEAT_ACQUIRED",
               "KICK_FIRED", "ARM_EXPIRED", "DAMP_DONE", "BALL_CAUGHT", "DAMP_TIMEOUT",
               "BREAK2_FAILURE", "SHELL_FAILURE", "SHELL_READING")
# index = EV_DAMP_TIMEOUT a
DAMP_TIMEOUT_NAMES = ("NONE", "TIMEOUT", "HV_FLOOR", "BOTH")
# index = EV_BREAK2_FAILURE a
BREAK2_FAILURE_NAMES = ("NONE", "STUCK_CLEAR", "STUCK_BACK", "BOTH_WRONG")
# index = F_* code
FAULT_NAMES = ("NONE", "CHG_UVLO_THERMAL", "CHG_TOO_SLOW", "CHG_OVERVOLT", "CHG_NOT_GRANTED", "CAN_INIT", "CRASH",
               "UNUSED_7", "UNUSED_8", "UNUSED_9", "UNUSED_10",
               "DRIVER_SELFTEST", "NO_PULSE_AFTER_FIRE", "STUCK_HIGH_AFTER_FIRE", "PULSE_AFTER_STOP",
               "STUCK_HIGH_AFTER_STOP", "STUCK_HIGH_AT_REST", "FIRE_WHILE_CHARGING", "CHARGE_AND_DISCHARGE",
               "CHG_PIN_READBACK")

# EV_FAULT c, index = the c value
FAULT_DRIVER_NAMES = ("KICK", "CHIP")
FAULT_PIN_NAMES = ("CHARGE", "~DISCHARGE", "both")
# index = REJ_* code
REJECT_NAMES = ("NONE", "BAD_LENGTH", "BAD_VALUE", "OUT_OF_RANGE", "NOT_CHARGING", "FAULTED", "UNKNOWN_ID",
                "HV_NOT_READY", "KICKER_UNAVAILABLE", "NOT_READY", "UNHANDLED")
# index = EV_SHELL_READING a
SHELL_READING_NAMES = ("ON", "OFF", "REED_DISCONNECTED", "NOT_READ_YET")


def _name(names, code):
    """The code's name, or its number if the table has none."""
    name = str(code)
    if 0 <= code < len(names):
        name = names[code]

    return name


def _decivolts(tenths):
    """A dV value as volts text, whole-number maths only."""
    return "%d.%dV" % (tenths // 10, tenths % 10)


def describe_event(event_code, value_a, value_b, value_c):
    """An event in words for the USB E line. The Pi gets only the numbers."""
    if event_code == EV_BOOT:
        details = "reset_cause=%d fw=v%d.%02d" % (value_a, value_c // 100, value_c % 100)
    elif event_code == EV_KICK_FIRED:
        details = "width=%dus hv_before=%s hv_after=%s" % (value_a, _decivolts(value_b), _decivolts(value_c))
    elif event_code == EV_DAMP_DONE:
        # names match the Damp sheet
        details = "held=%dms hv_before=%s hv_after=%s" % (value_a, _decivolts(value_b), _decivolts(value_c))
    elif event_code == EV_BALL_CAUGHT:
        details = "held=%dms hv_before=%s hv_after=%s" % (value_a, _decivolts(value_b), _decivolts(value_c))
    elif event_code == EV_DAMP_TIMEOUT:
        details = "reason=%s hv_before=%s hv_after=%s" % (_name(DAMP_TIMEOUT_NAMES, value_a), _decivolts(value_b),
                                                          _decivolts(value_c))
    elif event_code == EV_BREAK2_FAILURE:
        details = "reason=%s hv=%s" % (_name(BREAK2_FAILURE_NAMES, value_a), _decivolts(value_b))
    elif event_code == EV_ARM_EXPIRED:
        details = "width=%dus hv=%s" % (value_a, _decivolts(value_b))
    elif event_code == EV_FAULT:
        details = "fault=%s hv=%s" % (_name(FAULT_NAMES, value_a), _decivolts(value_b))

        # c: which pin for the readback, which driver for the other power-stage codes
        if value_a == F_CHG_PIN_READBACK:
            details += " pin=%s" % _name(FAULT_PIN_NAMES, value_c)
        elif value_a >= F_DRIVER_SELFTEST and value_a != F_CHARGE_AND_DISCHARGE:
            details += " driver=%s" % _name(FAULT_DRIVER_NAMES, value_c)
    elif event_code == EV_CMD_REJECTED:
        details = "can_id=0x%X kind=%d reason=%s" % (value_a, value_b, _name(REJECT_NAMES, value_c))
    elif event_code == EV_HEARTBEAT_LOST:
        details = "hb_gaps=%d hv=%s" % (value_a, _decivolts(value_b))
    elif event_code == EV_HEARTBEAT_ACQUIRED:
        details = "hv=%s" % _decivolts(value_b)
    elif event_code == EV_SHELL_READING:
        details = "shell=%s voltage=%s monitor=%s" % (_name(SHELL_READING_NAMES, value_a), _decivolts(value_b),
                                                        "on" if value_c == 1 else "off")
    elif event_code == EV_SHELL_FAILURE:
        details = "shell=%s voltage=%s monitor=%s" % (_name(SHELL_READING_NAMES, value_a), _decivolts(value_b),
                                                        "on" if value_c == 1 else "off")
    elif event_code == EV_SAFE_CHG_DONE:
        details = "hv=%s" % _decivolts(value_b)
    else:
        # an unknown code, no values to decode
        details = ""

    return _name(EVENT_NAMES, event_code) + " " + details

# STATUS flags (byte 1)
FL_HEARTBEAT_OK = 0x01    # heartbeat_ok: a recognised frame from the Pi within 5 s
FL_SHELL_FAULT = 0x02     # shell_fault: shell off or not read yet while the monitor is on (a disconnected reed isn't)
FL_CHARGING = 0x04        # CHARGE pin high
FL_DISCHARGING = 0x08     # ~DISCHARGE low (bank dumping)
FL_HV_ABOVE_KICK_MIN = 0x10   # HV >= KICK_MIN_HV
FL_ARMED = 0x20           # a kick is armed (AUTOKICK, or a kick during a damp)
FL_PLUNGER_BACK = 0x40    # Break2: the plunger is back at rest
FL_BALL_IN_BEAM = 0x80    # the ball is in the break-beam


class Command:
    """One good command from the Pi, already checked and decoded."""
    __slots__ = ("kind", "mode", "width_us", "arm_ms", "freq_hz",
                 "duty", "hold_ms", "init_kick_us", "seq", "shell_monitor_on", "can_id")

    def __init__(self, kind, can_id):
        self.kind = kind
        self.can_id = can_id
        self.mode = 0
        self.width_us = 0
        self.arm_ms = 0
        self.freq_hz = 0
        self.duty = 0.0          # percent
        self.hold_ms = 0
        self.init_kick_us = 0
        self.seq = 0

        self.shell_monitor_on = True


def _u16(data, start):
    """Read a two-byte number, low byte first."""
    return data[start] | (data[start + 1] << 8)


def _mode(can_id, mode):
    """A plain MODE command (IDLE or CHG)."""
    command = Command(CMD_MODE, can_id)
    command.mode = mode
    return command


def decode(can_id, data, constants):
    """Return (commands, reject_reason). commands is a list (empty on reject)."""
    data_length = len(data)
    commands = []

    # stays this if no ID below matches
    reject_reason = REJ_UNKNOWN_ID

    if can_id == constants.CAN_ID_MODE:
        if data_length < MODE_FRAME_LENGTH:
            reject_reason = REJ_BAD_LENGTH
        elif data[0] not in (MODE_IDLE, MODE_CHARGE):
            reject_reason = REJ_BAD_VALUE
        else:
            commands = [_mode(can_id, data[0])]
            reject_reason = 0

    elif can_id == constants.CAN_ID_KICK:
        if data_length < KICK_FRAME_LENGTH:
            reject_reason = REJ_BAD_LENGTH
        else:
            command = Command(CMD_AUTOKICK, can_id)

            command.mode = MODE_AUTOKICK
            command.width_us = _u16(data, 0)
            command.arm_ms = _u16(data, 2)

            # no PW reject, Kick caps it so it still fires
            commands = [command]
            reject_reason = 0

    elif can_id == constants.CAN_ID_DAMP:
        if data_length < DAMP_FRAME_LENGTH:
            reject_reason = REJ_BAD_LENGTH
        else:
            command = Command(CMD_DAMP, can_id)
            command.mode = MODE_DAMP
            command.freq_hz = _u16(data, 0) or constants.DAMP_FREQ_DEFAULT
            command.duty = _u16(data, 2) / DUTY_STEPS_PER_PERCENT
            command.hold_ms = _u16(data, 4) or constants.DAMP_HOLD_MS_DEFAULT
            command.init_kick_us = _u16(data, 6) or constants.DAMP_INITIAL_KICK_US

            # no settings reject, Damp caps them so it still runs
            commands = [command]
            reject_reason = 0

    elif can_id == constants.CAN_ID_SHELL_MONITOR:
        if data_length < SHELL_MONITOR_FRAME_LENGTH:
            reject_reason = REJ_BAD_LENGTH
        elif data[0] not in (0, 1):
            reject_reason = REJ_BAD_VALUE
        else:
            command = Command(CMD_SHELL_MONITOR, can_id)
            command.shell_monitor_on = data[0] == 1
            commands = [command]
            reject_reason = 0

    elif can_id == constants.CAN_ID_HEARTBEAT:
        command = Command(CMD_HEARTBEAT, can_id)
        command.seq = data[0] if data_length else 0
        commands = [command]
        reject_reason = 0

    elif can_id == constants.CAN_ID_LEGACY and constants.LEGACY_PROTOCOL_ENABLED:
        commands, reject_reason = _decode_legacy(can_id, data, constants)

    return commands, reject_reason


def _decode_legacy(can_id, data, constants):
    """Turn an old 0x2AA frame into one of the commands above. Clamps instead of rejecting, as it used to."""
    # Old frame: [mode, value u16, duty]. The value is a width (us) for a kick and a frequency (Hz) for a damp.
    commands = []
    reject_reason = 0
    if len(data) < LEGACY_FRAME_LENGTH:
        reject_reason = REJ_BAD_LENGTH
    else:
        mode = data[0]
        value = _u16(data, 1)
        if mode == LEGACY_MODE_IDLE:
            commands = [_mode(can_id, MODE_IDLE)]
        elif mode == LEGACY_MODE_CHARGE or (mode == LEGACY_MODE_AUTOKICK and value == 0):
            # an old kick with no width just keeps the caps charged
            commands = [_mode(can_id, MODE_CHARGE)]
        elif mode == LEGACY_MODE_AUTOKICK:
            command = Command(CMD_AUTOKICK, can_id)

            command.mode = MODE_AUTOKICK
            command.width_us = min(max(value, constants.KICK_MIN_US), constants.KICK_MAX_US)
            commands = [command]
        elif mode == LEGACY_MODE_DAMP:
            command = Command(CMD_DAMP, can_id)
            command.mode = MODE_DAMP
            command.freq_hz = min(max(value, constants.DAMP_FREQ_MIN), constants.DAMP_FREQ_MAX)
            command.duty = min(max(float(data[3]), constants.DAMP_DUTY_MIN), constants.DAMP_DUTY_MAX)
            command.hold_ms = constants.DAMP_HOLD_MS_DEFAULT
            command.init_kick_us = constants.DAMP_INITIAL_KICK_US
            commands = [command]
        else:
            reject_reason = REJ_BAD_VALUE

    return commands, reject_reason


# ---------------------------------------------------------------------------
# Encoders (robot / bench side)
# ---------------------------------------------------------------------------
def _le16(value):
    """Split a number into its low byte and high byte."""
    value = int(value) & TWO_BYTES_MAX
    return (value & BYTE_MAX, value >> 8)


def encode_mode(mode):
    """MODE frame: IDLE or CHARGE."""
    return bytes((mode,))


def encode_kick(width_us, arm_ms=0):
    """KICK frame: AUTOKICK with this pulse width."""
    return bytes(_le16(width_us) + _le16(arm_ms))


def encode_damp(freq_hz, duty_pct, hold_ms=0, init_kick_us=0):
    """DAMP frame. A 0 means use the default."""
    duty_steps = int(duty_pct * DUTY_STEPS_PER_PERCENT + 0.5)
    return bytes(_le16(freq_hz) + _le16(duty_steps) + _le16(hold_ms) + _le16(init_kick_us))


def encode_shell_monitor(monitor_on):
    """SHELL_MONITOR frame: monitor the shell switch, or ignore it."""
    return bytes((1 if monitor_on else 0,))


def encode_heartbeat(seq):
    """HEARTBEAT frame."""
    return bytes((seq & BYTE_MAX,))


def encode_legacy(mode, value, duty):
    """Old 0x2AA frame."""
    return bytes((mode,) + _le16(value) + (duty & BYTE_MAX,))


# ---------------------------------------------------------------------------
# Board -> robot
# ---------------------------------------------------------------------------
def encode_status(mode_state, flags, HV_voltage, fault):
    """The 4-byte STATUS frame. HV in whole volts, rounded down."""
    HV_whole_volts = int(HV_voltage)
    HV_whole_volts = min(max(HV_whole_volts, 0), BYTE_MAX)
    return bytes((mode_state, flags, HV_whole_volts, fault))


def decode_status(data):
    """STATUS frame back to names, for the bench tools."""
    return {"mode_state": data[0], "flags": data[1], "hv": data[2], "fault": data[3]}


def encode_event(event_code, value_a=0, value_b=0, value_c=0):
    """EVENT frame. What the three values mean depends on the event code."""
    return bytes((event_code,) + _le16(value_a) + _le16(value_b) + _le16(value_c))


def decode_event(data):
    """EVENT frame back to names, for the bench tools."""
    return {"code": data[0], "a": _u16(data, 1), "b": _u16(data, 3), "c": _u16(data, 5)}
