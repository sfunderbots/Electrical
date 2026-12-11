# Chicker CAN protocol v2 (+ legacy 0x2AA). Pure functions, no hardware access.
# Imported by the firmware, the simulator and the bench tools so both ends always agree.
#
# All multi-byte fields are little-endian. IDs live in constants.py.
#
# robot -> board (each frame is one of the four modes on Henry's mode chart)
#   MODE       [mode]                                  0 = MODE_IDLE (dump), 1 = MODE_CHG (charge and hold)
#   KICK       [trigger, width_us u16, arm_ms u16]     MODE_AUTOKICK: kick when the ball breaks the beam.
#                                                      trigger must be 0 (break-beam); arm_ms is ignored:
#                                                      an armed kick with no ball expires after a fixed 2 s
#                                                      (KICK_ARM_TIMEOUT_MS, EVENT ARM_EXPIRED)
#   DAMP       [freq_hz u16, duty u16, hold_ms u16, init_kick_us u16]
#                                                      MODE_DAMP. duty in 0.01 % units; hold_ms = the damp
#                                                      timeout; freq / hold_ms / init_kick_us 0 = default
#   SHELL      [enabled]                               0 = ignore the shell switch, 1 = check it. Back to
#                                                      SHELL_CHECK_ENABLED on a reboot or a lost heartbeat.
#                                                      The board answers with EVENT SHELL
#   HEARTBEAT  [seq]                                   5 Hz keep-alive from the Pi
#   LEGACY     [mode, value u16, duty]                 old frame, mapped onto the commands above
#
# decode() only returns GOOD commands (mode element 7): known ID, right length, every value in range.
# Anything else comes back with a reject reason and must not change what the board is doing.
# board -> robot
#   STATUS     [mode_state, charge_state, flags, hv_dV u16, batt_dV, fault, seq]
#   EVENT      [code, a u16, b u16, c u16, seq]

# The chart's modes. MODE frames carry MODE_IDLE / MODE_CHG; KICK and DAMP frames are the other two.
MODE_IDLE = 0
MODE_CHG = 1
MODE_AUTOKICK = 2
MODE_DAMP = 3
MODE_CHARGE = MODE_CHG      # old name, kept for the bench tools

TRIGGER_BEAM = 0
TRIGGER_NOW = 1

# The old 0x2AA frame numbers its modes differently
LEGACY_MODE_IDLE = 0
LEGACY_MODE_AUTOKICK = 1
LEGACY_MODE_DAMP = 2
LEGACY_MODE_CHARGE = 3

# Shortest valid frames (bytes)
MODE_FRAME_LENGTH = 1
SHELL_CHECK_FRAME_LENGTH = 1
KICK_FRAME_LENGTH = 5
DAMP_FRAME_LENGTH = 8
LEGACY_FRAME_LENGTH = 4

# Largest values that fit in one and two bytes
BYTE_MAX = 0xFF
TWO_BYTES_MAX = 0xFFFF

# DAMP duty is sent in 0.01 % steps
DUTY_STEPS_PER_PERCENT = 100

# Command kinds produced by decode()
CMD_MODE = 1
CMD_KICK = 2
CMD_DAMP = 3
CMD_HEARTBEAT = 4
CMD_SHELL_CHECK = 5

# Rejection reasons (EVENT CMD_REJECTED, field b)
REJ_BAD_LENGTH = 1
REJ_BAD_VALUE = 2
REJ_OUT_OF_RANGE = 3
REJ_NOT_CHARGING = 4
REJ_FAULTED = 5
REJ_UNKNOWN_ID = 6
REJ_HV_NOT_READY = 7
REJ_KICKER_UNAVAILABLE = 8
REJ_NOT_READY = 9         # command before the board is ready (Wait for Bat / Start BKBM interrupt)

# Fault codes (STATUS fault byte, EVENT FAULT)
# Charge faults are the "Charging Disabled" reasons on the charge chart. 2, 3, 4 and 7 were faults of the
# old HV-based charge logic (dropped in the review) and stay unused so old logs still decode.
F_NONE = 0
F_CHG_UVLO_THERMAL = 1    # no DONE rising edge after a toggle: LT3750 UVLO / thermal shutdown (element 8)
F_CHG_TOO_SLOW = 5        # DONE still high 4500 ms after the toggle (element 10)
F_OVERVOLT = 6            # HV >= 220 V, 3 readings in a row (X-1). EVENT b = the reading, dV
F_SAFE_CHARGE_TEST = 8    # safe_chg test finished (element 9): bench mode, needs a power cycle
F_KICKER_SELFTEST = 10
F_KICKER_READBACK = 11    # kick pin not low after an abort
F_POWER_READBACK = 12     # CHARGE / ~DISCHARGE readback mismatch
F_CAN_INIT = 13
F_INTERNAL = 14

# Events
EV_BOOT = 1               # a = reset cause, b = FW major*100 + minor
EV_KICK_FIRED = 2         # a = width_us, b = hv_before dV, c = hv_after dV
EV_DAMP_DONE = 3          # a = hold_ms actual, b = hv_start dV, c = hv_end dV
EV_ARM_EXPIRED = 4        # a = kick width: no ball within KICK_ARM_TIMEOUT_MS of the AUTOKICK command
EV_FAULT = 5              # a = fault code, b = HV at the time dV
EV_CMD_REJECTED = 6       # a = CAN id, b = reason
EV_COMMS_LOST = 7
EV_DAMP_ABORTED = 8       # a = reason (REJ_*)
EV_SHELL = 9              # a = 0 on, 1 off, 2 reed disconnected, 3 not read yet, b = mV, c = 1 if checked

# STATUS flags
FL_BEAM = 0x01            # ball present / beam broken
FL_KICK_READY = 0x02      # HV >= KICK_MIN_HV: an armed kick would fire without waiting for charge
FL_DAMP_READY = 0x04      # HV >= DAMP_START_V
FL_ARMED = 0x08
FL_CHARGING = 0x10        # CHARGE pin high
FL_DISCHARGING = 0x20     # ~DISCHARGE low (bank dumping)
FL_HEARTBEAT_OK = 0x40    # a frame from the Pi within HEARTBEAT_LATE_MS (early warning, note HB-1)
FL_SHELL = 0x80           # shell not on: off or reed disconnected (averaged), EVENT SHELL says which


class Command:
    """One good command from the Pi, already checked and decoded."""
    __slots__ = ("kind", "mode", "trigger", "width_us", "arm_ms", "freq_hz",
                 "duty", "hold_ms", "init_kick_us", "seq", "shell_check_enabled", "can_id")

    def __init__(self, kind, can_id):
        self.kind = kind
        self.can_id = can_id
        self.mode = 0
        self.trigger = 0
        self.width_us = 0
        self.arm_ms = 0
        self.freq_hz = 0
        self.duty = 0.0          # percent
        self.hold_ms = 0
        self.init_kick_us = 0
        self.seq = 0
        self.shell_check_enabled = True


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
        elif data[0] not in (MODE_IDLE, MODE_CHG):
            reject_reason = REJ_BAD_VALUE
        else:
            commands = [_mode(can_id, data[0])]
            reject_reason = 0

    elif can_id == constants.CAN_ID_KICK:
        if data_length < KICK_FRAME_LENGTH:
            reject_reason = REJ_BAD_LENGTH
        elif data[0] != TRIGGER_BEAM:
            # "kick now" is not on the chart, AUTOKICK only
            reject_reason = REJ_BAD_VALUE
        else:
            command = Command(CMD_KICK, can_id)
            command.mode = MODE_AUTOKICK
            command.trigger = data[0]
            command.width_us = _u16(data, 1)
            command.arm_ms = _u16(data, 3)
            if constants.KICK_MIN_US <= command.width_us <= constants.KICK_MAX_US:
                commands = [command]
                reject_reason = 0
            else:
                reject_reason = REJ_OUT_OF_RANGE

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
            if (constants.DAMP_FREQ_MIN <= command.freq_hz <= constants.DAMP_FREQ_MAX
                    and constants.DAMP_DUTY_MIN <= command.duty <= constants.DAMP_DUTY_MAX
                    and command.hold_ms <= constants.DAMP_HOLD_MS_MAX
                    and constants.KICK_MIN_US <= command.init_kick_us <= constants.KICK_MAX_US):
                commands = [command]
                reject_reason = 0
            else:
                reject_reason = REJ_OUT_OF_RANGE

    elif can_id == constants.CAN_ID_SHELL_CHECK:
        if data_length < SHELL_CHECK_FRAME_LENGTH:
            reject_reason = REJ_BAD_LENGTH
        elif data[0] not in (0, 1):
            reject_reason = REJ_BAD_VALUE
        else:
            command = Command(CMD_SHELL_CHECK, can_id)
            command.shell_check_enabled = data[0] == 1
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
            commands = [_mode(can_id, MODE_CHG)]
        elif mode == LEGACY_MODE_AUTOKICK:
            command = Command(CMD_KICK, can_id)
            command.mode = MODE_AUTOKICK
            command.trigger = TRIGGER_BEAM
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
    """MODE frame: IDLE or CHG."""
    return bytes((mode,))


def encode_kick(width_us, trigger=TRIGGER_BEAM, arm_ms=0):
    """KICK frame: AUTOKICK with this pulse width."""
    return bytes((trigger,) + _le16(width_us) + _le16(arm_ms))


def encode_damp(freq_hz, duty_pct, hold_ms=0, init_kick_us=0):
    """DAMP frame. A 0 means use the default."""
    duty_steps = int(duty_pct * DUTY_STEPS_PER_PERCENT + 0.5)
    return bytes(_le16(freq_hz) + _le16(duty_steps) + _le16(hold_ms) + _le16(init_kick_us))


def encode_shell_check(enabled):
    """SHELL frame: check the shell switch, or ignore it."""
    return bytes((1 if enabled else 0,))


def encode_heartbeat(seq):
    """HEARTBEAT frame."""
    return bytes((seq & BYTE_MAX,))


def encode_legacy(mode, value, duty):
    """Old 0x2AA frame."""
    return bytes((mode,) + _le16(value) + (duty & BYTE_MAX,))


# ---------------------------------------------------------------------------
# Board -> robot
# ---------------------------------------------------------------------------
def encode_status(mode_state, charge_state, flags, HV_voltage, battery_voltage, fault, seq):
    """The STATUS frame. Voltages are sent in tenths of a volt."""
    HV_tenths = int(HV_voltage * 10 + 0.5)
    HV_tenths = min(max(HV_tenths, 0), TWO_BYTES_MAX)
    battery_tenths = int(battery_voltage * 10 + 0.5)
    battery_tenths = min(max(battery_tenths, 0), BYTE_MAX)
    HV_low_byte, HV_high_byte = _le16(HV_tenths)
    return bytes((mode_state, charge_state, flags, HV_low_byte, HV_high_byte, battery_tenths, fault, seq))


def decode_status(data):
    """STATUS frame back to names, for the bench tools."""
    return {"mode_state": data[0], "charge_state": data[1], "flags": data[2],
            "hv": _u16(data, 3) / 10.0, "batt": data[5] / 10.0, "fault": data[6], "seq": data[7]}


def encode_event(event_code, value_a=0, value_b=0, value_c=0, seq=0):
    """EVENT frame. What the three values mean depends on the event code."""
    return bytes((event_code,) + _le16(value_a) + _le16(value_b) + _le16(value_c) + (seq,))


def decode_event(data):
    """EVENT frame back to names, for the bench tools."""
    return {"code": data[0], "a": _u16(data, 1), "b": _u16(data, 3), "c": _u16(data, 5), "seq": data[7]}
