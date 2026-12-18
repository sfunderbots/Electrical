# ADC conversions, the battery verdict, the shell switch and the DONE latch. Pure apart from the raw reads done in
# loop.py and the DONE interrupt.

from machine import Pin

# What the shell reed switch says (EVENT SHELL, field a). Only SHELL_IS_ON is safe to charge with.
SHELL_IS_ON = 0
SHELL_IS_OFF = 1
SHELL_IS_DISCONNECTED = 2
SHELL_NOT_READ_YET = 3


def raw_to_volts(constants, raw_u16, divider, gain=1.0, offset=0.0):
    """ADC reading to the voltage before its divider."""
    return raw_u16 * constants.ADC_VREF / constants.ADC_FULL_SCALE * divider * gain + offset


def hv_volts(constants, raw_u16):
    """Capacitor bank voltage."""
    # scale worked out once in constants.py, this runs every pass
    return raw_u16 * constants.HV_VOLTS_PER_COUNT + constants.HV_OFFSET_TRIM_V


def batt_volts(constants, raw_u16):
    """Battery voltage."""
    return raw_to_volts(constants, raw_u16, constants.BATT_DIVIDER, constants.BATT_GAIN_TRIM)


def v5_volts(constants, raw_u16):
    """5 V rail, telemetry only."""
    return raw_to_volts(constants, raw_u16, constants.V5_DIVIDER)


def shell_volts(constants, raw_u16):
    """Shell reed switch voltage, at the pin."""
    return raw_to_volts(constants, raw_u16, 1.0)


class BatteryMonitor:
    """Charging allowed inside the battery window, with hysteresis.

    Old firmware flipped charge_ok on a single sample at 14.7 V; charging itself sags the pack by a
    few hundred mV, so it could chatter. Here it turns on above BATT_ON_MIN_V and stays on down to
    BATT_OFF_MIN_V.
    """

    def __init__(self, constants):
        self.constants = constants
        self.ok = False
        self.voltage = 0.0

    def update(self, battery_voltage):
        """One battery reading. Returns True while charging is allowed."""
        constants = self.constants
        self.voltage = battery_voltage

        # hysteresis: a lower limit once on, so the charging sag can't flip it
        min_voltage = constants.BATT_OFF_MIN_V if self.ok else constants.BATT_ON_MIN_V
        battery_ok = min_voltage < battery_voltage <= constants.BATT_MAX_V

        if battery_ok:
            self.ok = True
        else:
            self.ok = False

        return self.ok


class ShellMonitor:
    """Is the shell on, off, or the reed disconnected? Averaged, because a kick shakes the reed."""
    def __init__(self, constants):
        self.constants = constants

        # not on until the first reading, so the board starts safe
        self.reading = SHELL_NOT_READ_YET
        self.average_voltage = 0.0
        self._first_sample = True

        # bounce count, telemetry only
        self.flips = 0
        self._prev_shell_voltage = 0.0

    def update(self, shell_voltage):
        """One voltage reading. Returns on, off or disconnected."""
        self._count_flips(shell_voltage)
        self._filter_voltage(shell_voltage)
        self._update_reading()
        self._first_sample = False
        return self.reading

    def _count_flips(self, shell_voltage):
        """Shows a bouncing reed. Only reported, never acted on."""
        was_on = self._prev_shell_voltage < self.constants.SHELL_ON_MAX_V
        is_on = shell_voltage < self.constants.SHELL_ON_MAX_V
        if was_on != is_on and not self._first_sample:
            self.flips += 1

        self._prev_shell_voltage = shell_voltage

    def _filter_voltage(self, shell_voltage):
        """Average out the bouncing. SHELL_FILTER_MS sets the sensitivity."""
        constants = self.constants
        if self._first_sample:
            # nothing to average with yet
            self.average_voltage = shell_voltage
        else:
            filter_step = constants.SHELL_SAMPLE_MS / constants.SHELL_FILTER_MS
            self.average_voltage += (shell_voltage - self.average_voltage) * filter_step

    def _update_reading(self):
        """Turn the average into on, off or disconnected, every reading."""
        constants = self.constants
        if self.average_voltage >= constants.SHELL_DISCONNECTED_MIN_V:
            self.reading = SHELL_IS_DISCONNECTED
        elif self.average_voltage >= constants.SHELL_ON_MAX_V:
            self.reading = SHELL_IS_OFF
        else:
            self.reading = SHELL_IS_ON


# the charge chart's "done ... latched" input, from hardware sensors
class DoneLatch:
    """DONE went high since CHARGE last went high."""
    def __init__(self, done_pin):
        self.latched = 0

        # On a full bank DONE can pulse for less than one loop pass, so the interrupt catches it
        done_pin.irq(trigger=Pin.IRQ_RISING, handler=self._done_rose)

    def _done_rose(self, pin):
        """DONE went high: the charger started. Runs in an interrupt, kept tiny."""
        self.latched = 1

    def update(self, charge_on):
        """Once a pass. A new cycle starts when CHARGE goes high, so forget the old cycle's DONE while it is low."""
        if not charge_on:
            self.latched = 0
