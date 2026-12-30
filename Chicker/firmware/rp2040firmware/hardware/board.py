# Real hardware binding: pins, ADCs, PIO kicker and the MCP2515. The only firmware file (with
# kicker.py) that touches machine / rp2 / canbus directly; the simulator swaps those modules out.

import machine
import utime
from machine import Pin, ADC
from hardware.kicker import Kicker


# MCP2515 receive filters, all set to our own IDs
CAN_FILTER_COUNT = 6

# Boot self-test: how long to wait for a frame, and an ID the filter must block
SELFTEST_REPLY_MS = 20
SELFTEST_BLOCKED_MS = 10
# a loopback frame is in well within this
SELFTEST_INT_WAIT_MS = 2
SELFTEST_BLOCKED_ID = 0x123

# RP2040 IO_BANK0 raw interrupt registers (datasheet 2.19.6): every pin latches its edges here, interrupt on
# or off, until a 1 is written back
_IO_BANK0_BASE = 0x40014000
_INTR0 = 0x0F0
_GPIOS_PER_REGISTER = 8
_BITS_PER_GPIO = 4
_EDGE_LOW_BIT = 2
_EDGE_HIGH_BIT = 3


class PinEdges:
    """
    The power stage's Board Pin Checks (Proven) for KICK or CHIP, read straight off the RP2040, not the driver.

    Functions:
      1. rise_seen: pulse_rise_seen, the pin went high since the last reset
      2. fall_seen: pulse_fall_seen, the pin went low since the last reset
      3. reset: pulse_rise_reset = 1 and pulse_fall_reset = 1
      4. pin_high: pin_high, the pin reads high now
    """
    def __init__(self, pin_no):
        register_offset = (pin_no // _GPIOS_PER_REGISTER) * 4
        field_shift = (pin_no % _GPIOS_PER_REGISTER) * _BITS_PER_GPIO
        self._raw_edges_address = _IO_BANK0_BASE + _INTR0 + register_offset
        self._rise_mask = 1 << (field_shift + _EDGE_HIGH_BIT)
        self._fall_mask = 1 << (field_shift + _EDGE_LOW_BIT)

        # no mode given, so the PIO keeps the pin; the input still reads the pad
        self._pin = Pin(pin_no)

    def rise_seen(self):
        """pulse_rise_seen: 1 = the pin went high since the last reset."""
        return 1 if machine.mem32[self._raw_edges_address] & self._rise_mask else 0

    def fall_seen(self):
        """pulse_fall_seen: 1 = the pin went low since the last reset."""
        return 1 if machine.mem32[self._raw_edges_address] & self._fall_mask else 0

    def reset(self):
        """pulse_rise_reset and pulse_fall_reset: both latches back to 0 (write 1 to clear)."""
        machine.mem32[self._raw_edges_address] = self._rise_mask | self._fall_mask

    def pin_high(self):
        """pin_high: the pin reads high now."""
        return self._pin.value() == 1


# main.py's crash loop (dark pause), loop.py in Disabled / power_disabled (lit pause), the bench's scenario numbers
def fault_blink_round_ms(code, constants):
    """How long one round of code takes: its blinks, then the pause."""
    tens = code // 10
    units = code % 10
    tens_ms = tens * (constants.FAULT_BLINK_LONG_MS + constants.FAULT_BLINK_GAP_MS)
    units_ms = units * (constants.FAULT_BLINK_SHORT_MS + constants.FAULT_BLINK_GAP_MS)

    # a longer gap tells the tens from the units
    tens_gap_ms = 0
    if tens > 0:
        tens_gap_ms = constants.FAULT_BLINK_TENS_GAP_MS

    return constants.FAULT_BLINK_LEAD_IN_MS + tens_ms + tens_gap_ms + units_ms + constants.FAULT_BLINK_PAUSE_MS


def fault_blink_level(code, time_ms, pause_level, constants):
    """The LED level time_ms into the blink: dark lead-in, long blinks for tens, short for units, then the pause."""
    long_period_ms = constants.FAULT_BLINK_LONG_MS + constants.FAULT_BLINK_GAP_MS
    short_period_ms = constants.FAULT_BLINK_SHORT_MS + constants.FAULT_BLINK_GAP_MS
    tens = code // 10
    units = code % 10

    # where each part of the round starts and ends, after the dark lead-in
    tens_start_ms = constants.FAULT_BLINK_LEAD_IN_MS
    tens_end_ms = tens_start_ms + tens * long_period_ms
    units_start_ms = tens_end_ms
    if tens > 0:
        units_start_ms += constants.FAULT_BLINK_TENS_GAP_MS
    units_end_ms = units_start_ms + units * short_period_ms

    time_in_round_ms = time_ms % fault_blink_round_ms(code, constants)
    if time_in_round_ms < tens_start_ms:
        # a lit pause would swallow the first blink without this
        level = 0
    elif time_in_round_ms < tens_end_ms:
        time_in_tens_ms = time_in_round_ms - tens_start_ms
        level = 1 if time_in_tens_ms % long_period_ms < constants.FAULT_BLINK_LONG_MS else 0
    elif time_in_round_ms < units_start_ms:
        level = 0
    elif time_in_round_ms < units_end_ms:
        time_in_units_ms = time_in_round_ms - units_start_ms
        level = 1 if time_in_units_ms % short_period_ms < constants.FAULT_BLINK_SHORT_MS else 0
    else:
        # the pause marks where the next round starts: dark = crashed, lit = Disabled
        level = pause_level

    return level


class CanPort:
    """MCP2515 at 250 kbps with optional hardware ID filtering and a boot loopback self-test."""

    def __init__(self, constants):
        self.constants = constants

        # stays False until the self-test passes
        self.ok = False
        self.selftest_msg = "not run"
        self.tx_errors = 0

        # MCP2515 INT, low while a frame waits. Trusted only once the boot self-test sees it work
        self._int_pin = Pin(constants.CAN_INT_PIN, Pin.IN, Pin.PULL_UP)
        self.int_pin_works = False

        # None = CAN off, recv and send then do nothing
        self._can = None
        try:
            # imported here, so a missing driver only turns CAN off
            from comms.canbus import Can, CanError, CanMsg
            self._CanMsg = CanMsg
            can = Can()
            if can.begin() != CanError.ERROR_OK:
                self.selftest_msg = "MCP2515 begin() failed"
            else:
                # mask 0 lets every ID through
                mask = constants.CAN_FILTER_MASK if constants.CAN_HW_FILTER else 0
                can.init_mask(0, 0, mask)
                can.init_mask(1, 0, mask)

                # every filter on our own block, 0x2A0-0x2AF
                for filter_number in range(CAN_FILTER_COUNT):
                    can.init_filter(filter_number, 0, constants.CAN_FILTER_ID)

                self._can = can

                # proves the chip and its SPI work before the bus is used
                if constants.CAN_LOOPBACK_SELFTEST:
                    self.ok, self.selftest_msg = self._loopback_test(can)

                    # back on the bus after the test
                    can.can.setNormalMode()
                else:
                    self.ok, self.selftest_msg = True, "skipped"
        except Exception as e:  # noqa - any driver error leaves CAN disabled, USB still works
            self.selftest_msg = "CAN init error: %r" % (e,)
            self.ok = False

    def _loopback_test(self, can):
        """In loopback mode nothing reaches the bus. An in-block frame must come back, an
        out-of-block frame must not (when hardware filtering is on)."""
        mcp2515 = can.can
        test_ok = False
        if mcp2515.setLoopbackMode() != 0:
            test_message = "loopback mode refused"
        else:
            # empty anything left over, so only the test frame comes back
            while can.checkReceive():
                can.recv()

            test_data = b"CHKR"
            # INT high before the frame, low once it is in: then recv can trust it
            int_high_before = self._int_pin.value() == 1
            can.send(self._CanMsg(self.constants.CAN_ID_SELFTEST, test_data))
            utime.sleep_ms(SELFTEST_INT_WAIT_MS)
            self.int_pin_works = int_high_before and self._int_pin.value() == 0
            received_frame = self._wait_frame(can, SELFTEST_REPLY_MS)
            frame_came_back = (received_frame is not None
                               and received_frame.can_id == self.constants.CAN_ID_SELFTEST
                               and bytes(received_frame.data) == test_data)

            # only tried once the first frame came back
            unwanted_frame = None
            if frame_came_back and self.constants.CAN_HW_FILTER:
                can.send(self._CanMsg(SELFTEST_BLOCKED_ID, b"X"))
                unwanted_frame = self._wait_frame(can, SELFTEST_BLOCKED_MS)

            if not frame_came_back:
                test_message = "loopback frame did not come back"
            elif unwanted_frame is not None:
                test_message = "hardware filter let 0x%X through" % SELFTEST_BLOCKED_ID
            else:
                test_ok = True
                test_message = "ok"

        return test_ok, test_message

    @staticmethod
    def _wait_frame(can, timeout_ms):
        """The next frame, or None if nothing came in time."""
        wait_start_time = utime.ticks_ms()
        frame = None
        while frame is None and utime.ticks_diff(utime.ticks_ms(), wait_start_time) < timeout_ms:
            if can.checkReceive():
                frame = can.recv()[1]

        return frame

    def recv(self):
        """Return (can_id, data) or None."""
        frame = None
        # INT high = nothing waiting, so no SPI read this pass
        frame_may_wait = not self.int_pin_works or self._int_pin.value() == 0
        if self._can is not None and frame_may_wait and self._can.checkReceive():
            can_error, can_message = self._can.recv()

            # a driver error gives no message
            if can_message is not None and can_message.data is not None:
                frame = (can_message.can_id, can_message.data)

        return frame

    def send(self, can_id, data):
        """Send one frame. Returns False if it failed."""
        sent = False
        if self._can is not None and self.constants.CAN_TX_ENABLED:
            try:
                sent = self._can.send(self._CanMsg(can_id, data)) == 0
            except Exception:  # noqa - a TX error must never stop the loop
                sent = False

            # counted for the telemetry (txe)
            if not sent:
                self.tx_errors += 1

        return sent


class Board:
    """Sets up every pin and peripheral, safe levels first."""
    def __init__(self, constants):
        # Power-stage pins first, in the same state as the reset pull-downs (main.py did this too).
        self.charge = Pin(constants.CHARGE_PIN, Pin.OUT, value=0)
        self.not_discharge = Pin(constants.NOT_DISCHARGE_PIN, Pin.OUT, value=0)

        # pins safe first, then the clock, before the PIO, SPI and ADC read it
        machine.freq(constants.CPU_FREQ_HZ)

        # held low as a GPIO until the chipper's PIO takes it
        self.chip_gpio = Pin(constants.CHIP_PIN, Pin.OUT, value=0)

        # the real KICK pin is held low as a GPIO until the PIO takes it
        self.kick_gpio = Pin(constants.KICK_PIN, Pin.OUT, value=0)

        # the LED shows the beam, unless the kicker drives it
        self.led = None
        if constants.KICK_OUTPUT_PIN != constants.CAN_LED_PIN:
            self.led = Pin(constants.CAN_LED_PIN, Pin.OUT, value=0)

        # loop.py adds the DONE and beam interrupts
        self.done = Pin(constants.DONE_PIN, Pin.IN)
        self.beam = Pin(constants.BREAKBEAM_PIN, Pin.IN)

        # pull-up: unplugged reads "clear", or it would end every damp
        self.beam2 = Pin(constants.BKBM2_PIN, Pin.IN, Pin.PULL_UP)

        # no pull, it would shift the reed voltage on the same net
        self.shell = Pin(constants.SHELL_OFF_PIN, Pin.IN, None)

        # bank, battery, 5 V rail and shell reed
        self.adc_hv = ADC(Pin(constants.ADC_HV_PIN))
        self.adc_batt = ADC(Pin(constants.ADC_BATT_PIN))
        self.adc_5v = ADC(Pin(constants.ADC_5V_PIN))
        self.adc_shell = ADC(Pin(constants.ADC_SHELL_PIN))

        # the PIO owns KICK_OUTPUT_PIN from here on (KICK_PIN, or the LED on a dry run)
        self.kicker = Kicker(constants, constants.KICK_OUTPUT_PIN, constants.KICK_PIO_SM)

        # nothing asks it for a pulse yet; the power stage already checks it like the kicker
        self.chipper = Kicker(constants, constants.CHIP_PIN, constants.CHIP_PIO_SM)

        # the power stage's own pin checks, not the drivers' word
        self.kick_edges = PinEdges(constants.KICK_OUTPUT_PIN)
        self.chip_edges = PinEdges(constants.CHIP_PIN)
        self.can = CanPort(constants)

        # sent in EV_BOOT, shows a watchdog reset
        self.reset_cause = machine.reset_cause()
        self._hv_n = constants.HV_OVERSAMPLE

    def hv_raw(self):
        """Average a few ADC readings, the HV signal is noisy."""
        reading_sum = 0
        for _ in range(self._hv_n):
            reading_sum += self.adc_hv.read_u16()

        return reading_sum // self._hv_n

    def watchdog(self, timeout_ms):
        """Start the RP2040 watchdog, it can not be stopped again."""
        return machine.WDT(timeout=timeout_ms)

    def safe_shutdown(self, deadtime_ms=50):
        """Emergency path: CHARGE low and kick pin low now, dump the bank after the dead time."""
        try:
            # CHARGE first, so the dump never fights the charger
            self.charge.value(0)
            self.kicker.shutdown()
            self.chipper.shutdown()
        finally:
            self.charge.value(0)

            # the dead time before the dump, as the power stage keeps
            utime.sleep_ms(deadtime_ms + 10)
            self.not_discharge.value(0)
