# Stand-in board for USB-only tests: the real chip, pins, PIO and CAN, with fake inputs.
# Runs from the PC with "mpremote mount", so nothing is stored on the board.
# Real pins: CHARGE and ~DISCHARGE. The kicker drives the CAN LED, the real KICK pin is held low.
# Fake inputs: HV, battery, 5 V, shell, DONE and both break-beams. fake_plant.py moves them.

import constants as real_constants
from machine import Pin
from hardware.board import Board

# ---- slow motion: long enough to see on the LED
# the KICK and DAMP frames carry the width in 2 bytes, 65 ms at most
SLOW_KICK_MAX_US = 65000
SLOW_KICK_PW_US = 60000
SLOW_DAMP_FREQ_HZ = 2
SLOW_DAMP_DUTY_PERCENT = 50.0
SLOW_DAMP_TIMEOUT_MS = 4000
# one duty update per PWM period, so the LED blinks evenly
SLOW_DAMP_SEGMENT_MS = 500
SLOW_WAIT_MS = 1000
# no on-time or power cap, a 250 ms blink must get through
SLOW_DAMP_MAX_ON_US = 1000000
SLOW_DAMP_MAX_HOLD_POWER_W = 1000000000.0
# the power stage's pin checks wait past the 60 ms kick and the 2 Hz PWM's 250 ms high, or they see it stuck high
SLOW_PULSE_CHECK_MS = 600

# ---- normal speed: what the Pi sends
NORMAL_KICK_PW_US = 500
NORMAL_DAMP_FREQ_HZ = 30000
NORMAL_DAMP_DUTY_PERCENT = 12.0
NORMAL_DAMP_TIMEOUT_MS = 1000

# ---- fake input levels at boot
BATTERY_V = 16.0
RAIL_5V = 5.0
# reed closed
SHELL_ON_V = 0.0


class TestConstants:
    """A copy of constants.py the test can change. constants.py stays as it is."""
    pass


def make_test_constants(slow_motion):
    """constants.py with the kicker on the LED and no watchdog, slowed down if asked."""
    test_constants = TestConstants()
    for name in dir(real_constants):
        if not name.startswith("__"):
            setattr(test_constants, name, getattr(real_constants, name))

    # the LED blinks for the kicker, KICK stays low
    test_constants.KICK_OUTPUT_PIN = test_constants.CAN_LED_PIN

    # the PC pauses the board, the watchdog would reset it
    test_constants.WATCHDOG_MS = 0

    # mpremote mount uses USB, the console must not read it
    test_constants.USB_CONSOLE_ENABLED = False

    # the tests print their own lines
    test_constants.USB_TELEMETRY_PERIOD_MS = 0

    # what the tests send, so the same steps run at both speeds
    if slow_motion:
        test_constants.KICK_MAX_US = SLOW_KICK_MAX_US
        test_constants.DAMP_INITIAL_KICK_US = SLOW_KICK_PW_US
        test_constants.DAMP_FREQ_MIN = 1
        test_constants.DAMP_MAX_ON_US = SLOW_DAMP_MAX_ON_US
        test_constants.DAMP_MAX_HOLD_POWER_W = SLOW_DAMP_MAX_HOLD_POWER_W
        test_constants.PULSE_CHECK_MS = SLOW_PULSE_CHECK_MS
        test_constants.DAMP_ADJUST_PERIOD_MS = SLOW_DAMP_SEGMENT_MS
        test_constants.DAMP_SEGMENT_MS = SLOW_DAMP_SEGMENT_MS
        test_constants.DAMP_COIL_OFF_WAIT_MS = SLOW_WAIT_MS
        test_constants.TEST_KICK_PW_US = SLOW_KICK_PW_US
        test_constants.TEST_DAMP_FREQ_HZ = SLOW_DAMP_FREQ_HZ
        test_constants.TEST_DAMP_DUTY_PERCENT = SLOW_DAMP_DUTY_PERCENT
        test_constants.TEST_DAMP_TIMEOUT_MS = SLOW_DAMP_TIMEOUT_MS
    else:
        test_constants.TEST_KICK_PW_US = NORMAL_KICK_PW_US
        test_constants.TEST_DAMP_FREQ_HZ = NORMAL_DAMP_FREQ_HZ
        test_constants.TEST_DAMP_DUTY_PERCENT = NORMAL_DAMP_DUTY_PERCENT
        test_constants.TEST_DAMP_TIMEOUT_MS = NORMAL_DAMP_TIMEOUT_MS

    test_constants.SLOW_MOTION = slow_motion
    return test_constants


# ---------------------------------------------------------------------------------------- fake inputs
class FakeInputPin:
    """Stands in for DONE or a break-beam: the test sets the level, an edge calls the interrupt."""
    def __init__(self, level):
        self.level = level
        self._trigger = 0
        self._handler = None

    def value(self):
        """The level, as machine.Pin.value() reads it."""
        return self.level

    def irq(self, trigger=0, handler=None):
        """Same call as machine.Pin.irq, loop.py sets its handlers with it."""
        self._trigger = trigger
        self._handler = handler

    def set_level(self, new_level):
        """New level. An edge the interrupt listens for calls its handler, as the hardware would."""
        rising_edge = new_level == 1 and self.level == 0
        falling_edge = new_level == 0 and self.level == 1
        self.level = new_level
        wants_rising = rising_edge and (self._trigger & Pin.IRQ_RISING) != 0
        wants_falling = falling_edge and (self._trigger & Pin.IRQ_FALLING) != 0
        if (wants_rising or wants_falling) and self._handler is not None:
            self._handler(self)


class FakeADC:
    """Stands in for an ADC pin: the test sets the voltage before the divider."""
    def __init__(self, constants, divider, gain, offset_voltage, voltage):
        self.constants = constants
        self.divider = divider
        self.gain = gain
        self.offset_voltage = offset_voltage
        self.voltage = voltage

    def read_u16(self):
        """The raw reading sensors.py turns back into self.voltage."""
        constants = self.constants
        pin_voltage = (self.voltage - self.offset_voltage) / (self.divider * self.gain)
        raw_reading = int(pin_voltage * constants.ADC_FULL_SCALE / constants.ADC_VREF + 0.5)

        # a real ADC can't read past its rails
        raw_reading = min(max(raw_reading, 0), int(constants.ADC_FULL_SCALE))
        return raw_reading


# ---------------------------------------------------------------------------------------- the board
class FakeBoard(Board):
    """The real Board, with the sensor inputs swapped for fakes before MainLoop sets its interrupts."""
    def __init__(self, constants):
        # a stretched pulse must never reach the IGBT
        kicker_on_kick_pin = constants.KICK_OUTPUT_PIN != constants.CAN_LED_PIN
        kick_limit_raised = constants.KICK_MAX_US > real_constants.KICK_MAX_US
        if kicker_on_kick_pin and kick_limit_raised:
            raise ValueError("slow motion needs KICK_OUTPUT_PIN = CAN_LED_PIN")

        Board.__init__(self, constants)

        # Board doesn't keep it, set_beam needs it
        self.constants = constants

        beam_clear_level = 1 if constants.BEAM_ACTIVE_LOW else 0
        self.done = FakeInputPin(0)
        self.beam = FakeInputPin(beam_clear_level)

        # Break2 unplugged reads "clear" (pull-up), like a robot without it
        self.beam2 = FakeInputPin(1)
        self.adc_batt = FakeADC(constants, constants.BATT_DIVIDER, constants.BATT_GAIN_TRIM, 0.0, BATTERY_V)
        self.adc_5v = FakeADC(constants, constants.V5_DIVIDER, 1.0, 0.0, RAIL_5V)
        self.adc_shell = FakeADC(constants, 1.0, 1.0, 0.0, SHELL_ON_V)
        self.fake_HV = FakeADC(constants, constants.HV_DIVIDER, constants.HV_GAIN_TRIM,
                               constants.HV_OFFSET_TRIM_V, 0.0)

    def hv_raw(self):
        """The fake bank voltage in place of the HV ADC."""
        return self.fake_HV.read_u16()

    def set_beam(self, ball_in_beam):
        """Ball in or out of the break-beam, at the pin level the real sensor gives."""
        broken_level = 0 if self.constants.BEAM_ACTIVE_LOW else 1
        if ball_in_beam:
            self.beam.set_level(broken_level)
        else:
            self.beam.set_level(1 - broken_level)

    def set_plunger_back(self, plunger_back):
        """Plunger back or out at Break2: the switch closed to GND is back."""
        if plunger_back:
            self.beam2.set_level(0)
        else:
            self.beam2.set_level(1)
