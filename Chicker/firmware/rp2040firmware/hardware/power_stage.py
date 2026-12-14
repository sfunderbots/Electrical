# Power stage interlock - the only code allowed to write CHARGE and ~DISCHARGE.
#
# Rules (each one has a simulator test):
#   1. CHARGE can only go high once ~DISCHARGE has been high (dump off) for >= dead time.
#   2. ~DISCHARGE can only go low (dump on) once CHARGE has been low for >= dead time.
#   3. Going safe writes CHARGE low first; going live releases ~DISCHARGE first.
#   4. Every write is read back; a mismatch forces both pins safe and raises PowerStageError.
# Boot state = CHARGE low, ~DISCHARGE low (dumping): the same as the RP2040's reset pull-downs.

import utime


class PowerStageError(Exception):
    """A pin did not go where it was told: broken hardware."""


class PowerStage:
    """Drives CHARGE and ~DISCHARGE so they are never on together."""
    def __init__(self, constants, charge_pin, not_discharge_pin, now_ms):
        self.constants = constants
        self._charge_pin = charge_pin
        self._not_discharge_pin = not_discharge_pin
        self._charge_pin.value(0)
        self._not_discharge_pin.value(0)
        self.charge_on = False
        self.discharging = True
        self._charge_low_time = now_ms
        self._dump_off_time = now_ms
        self.readback_ok = True
        self._verify()

    # Dead-time checks are strict (>): ticks_ms has 1 ms resolution, so ">= 50" could pass after only
    # 49.x ms of real time (found by the simulator). "> 50" guarantees at least 50 ms.
    def charge_permitted(self, now_ms):
        """True once the dump has been off for the dead time."""
        return (not self.discharging and
                utime.ticks_diff(now_ms, self._dump_off_time) > self.constants.CHG_DISCHARGE_DEADTIME_MS)

    # /* CHANGED: same names as the charge machine's requests */
    def apply(self, charge_req, discharge_req, now_ms):
        """Drive CHARGE and ~DISCHARGE as wanted, waiting out the dead time between them."""
        dead_time_ms = self.constants.CHG_DISCHARGE_DEADTIME_MS
        if discharge_req:
            charge_req = False

        # The dead-time clocks are read at the moment each pin is written, not taken from now_ms (the start of the
        # loop pass): a pin can change later in the pass, after a millisecond tick, and the dead time must be
        # measured from the real edge (found by the simulator's soak test: 49.99 ms instead of 50).
        if not charge_req and self.charge_on:
            self._charge_pin.value(0)
            self.charge_on = False
            self._charge_low_time = utime.ticks_ms()

        if discharge_req:
            if not self.discharging and not self.charge_on and \
                    utime.ticks_diff(now_ms, self._charge_low_time) > dead_time_ms:
                self._not_discharge_pin.value(0)
                self.discharging = True
        elif self.discharging:
            self._not_discharge_pin.value(1)
            self.discharging = False
            self._dump_off_time = utime.ticks_ms()

        if charge_req and not self.charge_on and self.charge_permitted(now_ms):
            self._charge_pin.value(1)
            self.charge_on = True

        self._verify()
    # /* END ========================== */

    def _verify(self):
        """Read both pins back, a mismatch means broken hardware."""
        if self._charge_pin.value() != (1 if self.charge_on else 0) or \
                self._not_discharge_pin.value() != (0 if self.discharging else 1):
            self.readback_ok = False
            self.force_safe()
            raise PowerStageError("CHARGE/~DISCHARGE readback mismatch")

    def force_safe(self):
        """Emergency: CHARGE low, then dump. No dead time - only used when something is already wrong."""
        self._charge_pin.value(0)
        self._not_discharge_pin.value(0)
        self.charge_on = False
        self.discharging = True
