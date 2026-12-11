# ADC conversions and the battery verdict. Pure apart from the raw reads done in app.py.


def raw_to_volts(constants, raw_u16, divider, gain=1.0, offset=0.0):
    """ADC reading to the voltage before its divider."""
    return raw_u16 * constants.ADC_VREF / constants.ADC_FULL_SCALE * divider * gain + offset


def hv_volts(constants, raw_u16):
    """Capacitor bank voltage."""
    return raw_to_volts(constants, raw_u16, constants.HV_DIVIDER, constants.HV_GAIN_TRIM, constants.HV_OFFSET_TRIM_V)


def batt_volts(constants, raw_u16):
    """Battery voltage."""
    return raw_to_volts(constants, raw_u16, constants.BATT_DIVIDER, constants.BATT_GAIN_TRIM)


def v5_volts(constants, raw_u16):
    """5 V rail, telemetry only."""
    return raw_to_volts(constants, raw_u16, constants.V5_DIVIDER)


class BatteryMonitor:
    """Charging allowed inside the battery window, with hysteresis and debounce.

    Old firmware flipped charge_ok on a single sample at 14.7 V; charging itself sags the pack by a
    few hundred mV, so it could chatter. Here it turns on above BATT_ON_MIN_V, stays on down to
    BATT_OFF_MIN_V, and needs BATT_DEBOUNCE_SAMPLES agreeing samples to change its mind.
    """

    def __init__(self, constants):
        self.constants = constants
        self.ok = False
        self.voltage = 0.0
        self._samples_disagreeing = 0

    def update(self, battery_voltage):
        """One battery reading. Returns True while charging is allowed."""
        constants = self.constants
        self.voltage = battery_voltage
        min_voltage = constants.BATT_OFF_MIN_V if self.ok else constants.BATT_ON_MIN_V
        battery_ok = min_voltage < battery_voltage <= constants.BATT_MAX_V
        if battery_ok != self.ok:
            self._samples_disagreeing += 1
            if self._samples_disagreeing >= constants.BATT_DEBOUNCE_SAMPLES:
                self.ok = battery_ok
                self._samples_disagreeing = 0
        else:
            self._samples_disagreeing = 0
        return self.ok
