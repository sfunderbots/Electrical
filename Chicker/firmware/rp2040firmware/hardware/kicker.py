# Kick / damping gate driver: one PIO state machine owns the KICK pin from boot to shutdown.
#
# Why: switching the pin between PWM, PIO and GPIO is what caused the high-power glitches.
# Stopping a PWM slice or a PIO state machine freezes the pin at its current level (possibly
# HIGH), and PWM duty writes only latch at the next counter wrap. Here the pin is handed to the
# PIO once and never reassigned. Every instruction drives it via side-set, so it is LOW everywhere
# except the on-phase, including while stalled waiting for the next command.
#
# Commands are "segments" (see py): a kick is one segment with one period, a damping hold
# is a stream of DAMP_SEGMENT_MS segments, so duty changes land on period boundaries. If the main
# loop stalls, the FIFO runs dry and the pin stays LOW (fail-safe). abort() forces the pin LOW
# within one PIO cycle with an exec'd jump, then re-initialises the state machine.

import machine
import rp2
import utime
from machine import Pin


# ======================================================================================
# Pure maths (no hardware): PIO command words, PWM timing, damping duty law, hold-power limit.
# Every limit in here is unit-tested in the simulator (sim/tests/test_l2_kicker_maths.py).
#
# The PIO program below runs "segments" pulled from the FIFO as three words:
#   [n_periods - 1, high_cycles - 2, low_cycles - 3]
# High time is exactly high_cycles, low time exactly low_cycles (the constants are the instructions
# spent setting up each phase). One cycle = 1 / sys clock = 8 ns at 125 MHz.
# ======================================================================================

HIGH_OVERHEAD = 2
LOW_OVERHEAD = 3
WORDS_PER_SEGMENT = 3

HZ_PER_MHZ = 1000000

# DAMP_COMP_MODE in constants.py
COMP_HOLD_FORCE = 1
COMP_ROBOCUP = 2

# kicker_action: what the mode machine asks the driver for (chart page 7)
# Each one is a tuple, the action first, then what it needs
ACT_NONE = 0          # (ACT_NONE,)
ACT_FIRE_PW = 1       # (ACT_FIRE_PW, width_us)
ACT_START_PWM = 2     # (ACT_START_PWM, freq_hz, duty_pct, duration_us)
ACT_RENEW_PWM = 3     # (ACT_RENEW_PWM, duration_us)
ACT_SET_DUTY = 4      # (ACT_SET_DUTY, duty_pct)
ACT_STOP_PWM = 5      # (ACT_STOP_PWM,)   ends a hold, a single kick pulse finishes
NO_KICKER_ACTION = (ACT_NONE,)


def cycles_per_us(sys_hz):
    """PIO cycles in one microsecond."""
    if sys_hz % HZ_PER_MHZ:
        raise ValueError("sys clock must be a whole number of MHz")

    return sys_hz // HZ_PER_MHZ


def pulse_words(constants, cyc_per_us, width_us):
    """Single kick pulse of exactly width_us. Raises ValueError outside the hard limits."""
    if not (constants.KICK_MIN_US <= width_us <= constants.KICK_MAX_US):
        raise ValueError("kick width out of range")

    high = int(width_us) * cyc_per_us
    low = max(constants.KICK_TAIL_LOW_US * cyc_per_us, LOW_OVERHEAD)
    return (0, high - HIGH_OVERHEAD, low - LOW_OVERHEAD)


def pwm_cycles(constants, cyc_per_us, freq_hz, duty_pct):
    """(high, low) cycles for one PWM period. Duty and on-time are clamped to the hard limits."""
    if not (constants.DAMP_FREQ_MIN <= freq_hz <= constants.DAMP_FREQ_MAX):
        raise ValueError("damp frequency out of range")

    period = (cyc_per_us * HZ_PER_MHZ + freq_hz // 2) // freq_hz

    # only ever clamps down, the power cap may go below DAMP_DUTY_MIN
    duty = min(max(duty_pct, 0.0), constants.DAMP_DUTY_MAX)
    high = int(period * duty / 100.0 + 0.5)
    high = min(high, constants.DAMP_MAX_ON_US * cyc_per_us, period - LOW_OVERHEAD)
    high = max(high, HIGH_OVERHEAD)
    return high, period - high


def periods_in(cyc_per_us, high, low, duration_us):
    """How many whole PWM periods fit in duration_us, at least one."""
    period = high + low
    return max(1, (duration_us * cyc_per_us + period // 2) // period)


def segment_words(n_periods, high, low):
    """The three PIO words for one segment, minus the setup instructions."""
    return (n_periods - 1, high - HIGH_OVERHEAD, low - LOW_OVERHEAD)


def hold_power_w(constants, duty_pct, HV_voltage):
    """Predicted bank power during a PWM hold: coil current I = D*V/R, bank current D*I."""
    coil_voltage = duty_pct / 100.0 * HV_voltage
    return coil_voltage * coil_voltage / constants.DAMP_R_EFF_OHM


def max_duty_for_power(constants, HV_voltage):
    """Largest duty that keeps a hold under DAMP_MAX_HOLD_POWER_W."""
    if HV_voltage <= 0:
        # empty bank, avoids dividing by 0
        max_duty = constants.DAMP_DUTY_MAX
    else:
        max_duty = 100.0 * (constants.DAMP_MAX_HOLD_POWER_W * constants.DAMP_R_EFF_OHM) ** 0.5 / HV_voltage

    return max_duty


def damp_duty(constants, damp_duty_percent, start_HV_voltage, HV_voltage, held_time_ms):
    """Duty for the next PWM segment. Returns (duty_pct, limited).

    Mode 1 (hold force): D = D0 * V_start / V. Coil current ~ D*V/R and force ~ I^2, so D*V
    constant keeps the force at the tuned value as the bank drains, and never above it.
    Mode 2 reproduces the RoboCup 2026 formula (including its whole-% truncation).
    Mode 0 holds D0. limited = a cap (gain, duty or power) cut the result.
    """
    comp_mode = constants.DAMP_COMP_MODE
    limited = False
    if comp_mode == COMP_HOLD_FORCE:
        gain = start_HV_voltage / max(HV_voltage, 1.0)
        if gain > constants.DAMP_COMP_MAX_GAIN:
            gain = constants.DAMP_COMP_MAX_GAIN
            limited = True

        adjusted_duty = damp_duty_percent * gain
    elif comp_mode == COMP_ROBOCUP:
        HV_ratio = constants.DAMP_LEGACY_NOMINAL_V / max(HV_voltage, constants.DAMP_MIN_V)
        adjusted_duty = int(damp_duty_percent * HV_ratio ** constants.DAMP_LEGACY_EXP)
        adjusted_duty = max(damp_duty_percent, adjusted_duty)
    else:
        adjusted_duty = damp_duty_percent

    if constants.DAMP_CATCH_MS and held_time_ms < constants.DAMP_CATCH_MS:
        adjusted_duty += constants.DAMP_CATCH_BOOST

    if adjusted_duty > constants.DAMP_DUTY_MAX:
        adjusted_duty = constants.DAMP_DUTY_MAX
        limited = True

    if adjusted_duty < constants.DAMP_DUTY_MIN:
        adjusted_duty = constants.DAMP_DUTY_MIN

    # applied last, the power limit always wins
    max_power_duty = max_duty_for_power(constants, HV_voltage)
    if adjusted_duty > max_power_duty:
        adjusted_duty = max_power_duty
        limited = True

    return adjusted_duty, limited


# ======================================================================================
# The PIO program and the driver (RP2040 hardware)
# ======================================================================================

@rp2.asm_pio(sideset_init=rp2.PIO.OUT_LOW, fifo_join=rp2.PIO.JOIN_TX)
def kick_segments():
    """The PIO program. The pin is only HIGH in the "high" loop."""
    wrap_target()
    pull(block).side(0)            # n_periods - 1      (idle here, pin LOW)
    mov(y, osr).side(0)
    pull(block).side(0)            # high_cycles - 2
    mov(isr, osr).side(0)
    pull(block).side(0)            # low_cycles - 3, stays in OSR
    label("period")
    mov(x, isr).side(1)            # pin HIGH
    label("high")
    jmp(x_dec, "high").side(1)
    mov(x, osr).side(0)            # pin LOW
    label("low")
    jmp(x_dec, "low").side(0)
    jmp(y_dec, "period").side(0)
    wrap()


# RP2040 PIO0 register offsets (datasheet 3.7)
_PIO0_BASE = 0x50200000
_SM0_EXECCTRL = 0x0CC
_SM0_ADDR = 0x0D4
_SM0_PINCTRL = 0x0DC
_SM_STRIDE = 0x18

# RP2040 IO_BANK0 interrupt registers (datasheet 2.19.6): the edge interrupt switches itself off through these
_IO_BANK0_BASE = 0x40014000
_INTR0 = 0x0F0                  # raw edges, write 1 to clear
_PROC0_INTE0 = 0x100            # core 0's interrupt enables
_ATOMIC_SET = 0x2000            # write-to-set alias of any register
_ATOMIC_CLEAR = 0x3000          # write-to-clear alias
_GPIOS_PER_REGISTER = 8
_BITS_PER_GPIO = 4
_EDGE_LOW_BIT = 2
_EDGE_HIGH_BIT = 3

# Fields inside those registers
_PC_MASK = 0x1F
_SIDE_EN_BIT = 1 << 30
_SIDESET_COUNT_SHIFT = 29
_SIDESET_COUNT_MASK = 0x7
_SIDESET_BASE_SHIFT = 10
_SIDESET_BASE_MASK = 0x1F


class Kicker:
    """Drives the kick (or chip) pin from the PIO, so a pulse ends even if the code hangs."""
    def __init__(self, constants, pin_no, sm_id):
        self.constants = constants
        self._pin_no = pin_no
        self._sm_id = sm_id

        # driven LOW as a GPIO before the PIO takes over
        self._pin = Pin(pin_no, Pin.OUT, value=0)
        self.sys_hz = machine.freq()
        self.cyc_per_us = cycles_per_us(self.sys_hz)
        self._register_base = _PIO0_BASE + sm_id * _SM_STRIDE
        self._sm = None
        self._idle_pc = -1
        self._init_sm()
        self.ok, self.selftest_msg = self._selftest()

        # after shutdown() every call does nothing, whoever calls; only a reboot clears it
        self.locked_out = False

        # The power stage's pin checks: 1 = the pin went high / low since the last fire or stop.
        # Only the driver clears them, it alone knows the moment of the fire or stop.
        self.pulse_rise_seen = 0
        self.pulse_fall_seen = 0
        self._setup_edge_interrupt()

        # PWM streaming state
        self.pwm_running = False
        self._pwm_high = 0
        self._pwm_low = 0
        self._pwm_freq = 0
        self._pwm_periods_left = 0              # periods still to queue
        self._seg_periods = 1
        self._pwm_queued = False
        self.underruns = 0
        self.aborts = 0
        self.pulses = 0

        # "last pulse time" (pages 3, 4): any pulse, kick or damp
        # ms for the long waits; ticks_us wraps after ~9 min, so us only for the 4 ms settle
        # Boot counts as a pulse: the pin was LOW until now
        self.last_pulse_time_ms = utime.ticks_ms()
        self.last_pulse_time_us = utime.ticks_us()

    # ------------------------------------------------------------------ setup / checks
    def _init_sm(self):
        """Start the kick PIO program from its first instruction."""
        self._sm = rp2.StateMachine(self._sm_id, kick_segments, freq=self.sys_hz,
                                    sideset_base=Pin(self._pin_no))
        self._sm.active(1)

        # Stalls immediately on the first pull: the PC is now the program's absolute start address.
        self._idle_pc = self._pc()

    def _selftest(self):
        """Check the PIO really owns the kick pin and the pin is LOW. Returns (ok, message)."""
        execctrl = machine.mem32[self._register_base + _SM0_EXECCTRL]
        pinctrl = machine.mem32[self._register_base + _SM0_PINCTRL]
        test_ok = False
        if execctrl & _SIDE_EN_BIT:
            test_message = "side-set is optional (expected mandatory)"
        elif (pinctrl >> _SIDESET_COUNT_SHIFT) & _SIDESET_COUNT_MASK != 1:
            test_message = "side-set count != 1"
        elif (pinctrl >> _SIDESET_BASE_SHIFT) & _SIDESET_BASE_MASK != self._pin_no:
            test_message = "side-set base pin mismatch"
        elif self._sm.tx_fifo() != 0:
            test_message = "TX FIFO not empty at boot"
        elif self._pin.value() != 0:
            test_message = "kick pin not LOW at boot"
        else:
            test_ok = True
            test_message = "ok"

        return test_ok, test_message

    def _pc(self):
        """Which PIO instruction is running now."""
        return machine.mem32[self._register_base + _SM0_ADDR] & _PC_MASK

    # ------------------------------------------------------------------ edge latches (power stage pin checks)
    def _setup_edge_interrupt(self):
        """One hard interrupt on both edges of the pin, left off until the first fire or stop."""
        register_offset = (self._pin_no // _GPIOS_PER_REGISTER) * 4
        field_shift = (self._pin_no % _GPIOS_PER_REGISTER) * _BITS_PER_GPIO

        # Worked out once: the interrupt may not allocate, and these addresses are too big for a small int
        self._edge_mask = (1 << (field_shift + _EDGE_LOW_BIT)) | (1 << (field_shift + _EDGE_HIGH_BIT))
        self._raw_edges_address = _IO_BANK0_BASE + _INTR0 + register_offset
        self._enable_set_address = _IO_BANK0_BASE + _PROC0_INTE0 + register_offset + _ATOMIC_SET
        self._enable_clear_address = _IO_BANK0_BASE + _PROC0_INTE0 + register_offset + _ATOMIC_CLEAR

        # Hard: a soft interrupt could run after the fall and miss a 4 us rise (30 kHz, 12 %)
        self._edge_irq = self._pin.irq(handler=self._edge_handler, trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING,
                                       hard=True)
        machine.mem32[self._enable_clear_address] = self._edge_mask

    def _edge_handler(self, pin):
        """Hard interrupt: latch the edge it saw, switch itself off once both are in (a PWM would flood it)."""
        edge_flags = self._edge_irq.flags()
        if edge_flags & Pin.IRQ_RISING:
            self.pulse_rise_seen = 1

        if edge_flags & Pin.IRQ_FALLING:
            self.pulse_fall_seen = 1

        if self.pulse_rise_seen and self.pulse_fall_seen:
            machine.mem32[self._enable_clear_address] = self._edge_mask

    def arm_edge_check(self):
        """Clear both latches and old edges, then switch the edge interrupt back on."""
        # after a shutdown the interrupt stays off
        if not self.locked_out:
            machine.mem32[self._enable_clear_address] = self._edge_mask
            machine.mem32[self._raw_edges_address] = self._edge_mask
            self.pulse_rise_seen = 0
            self.pulse_fall_seen = 0
            machine.mem32[self._enable_set_address] = self._edge_mask

    # ------------------------------------------------------------------ status
    def idle(self):
        """No command queued or running (stalled on the first pull)."""
        return self._sm.tx_fifo() == 0 and self._pc() == self._idle_pc

    def driver_idle(self):
        """The power stage's kicker_idle / chipper_idle: no hold, nothing queued or running in the PIO."""
        return not self.pwm_running and self.idle()

    def pin_high(self):
        """The power stage's pin_high: the pin reads high now (the PIO drives it, the input still reads it)."""
        return self._pin.value() == 1

    def pin_level(self):
        """The pin right now, for telemetry."""
        return self._pin.value()

    def _remember_pulse_time(self):
        """A pulse went out now: the mode machine times its waits from it."""
        self.last_pulse_time_ms = utime.ticks_ms()
        self.last_pulse_time_us = utime.ticks_us()

    def time_since_last_pulse_ms(self, now_ms):
        """Kick's spacing, Damp's spacing and Coil Off Wait."""
        time_since_pulse_ms = utime.ticks_diff(now_ms, self.last_pulse_time_ms)
        return time_since_pulse_ms

    def time_since_last_pulse_us(self, now_us):
        """Damp's Wait for Settle (4 ms after the Initial Kick)."""
        time_since_pulse_us = utime.ticks_diff(now_us, self.last_pulse_time_us)
        return time_since_pulse_us

    # ------------------------------------------------------------------ single pulses
    def pulse_words(self, width_us):
        """The PIO words for one kick of width_us."""
        return pulse_words(self.constants, self.cyc_per_us, width_us)

    def push(self, words):
        """Queue precomputed words. Safe in a hard IRQ: no allocation, never blocks when idle."""
        pio_sm = self._sm
        pio_sm.put(words[0])
        pio_sm.put(words[1])
        pio_sm.put(words[2])
        self.pulses += 1

    def fire(self, width_us):
        """Send one kick pulse. Returns False if the kicker failed its self-test or is locked out."""
        # no busy check, the 500 ms spacing covers it
        can_fire = self.ok and not self.locked_out

        if can_fire:
            words = self.pulse_words(width_us)

            # cleared before the PIO starts: the pulse begins microseconds later, clearing after would wipe it
            self.arm_edge_check()
            self.push(words)

            self._remember_pulse_time()

        return can_fire

    # ------------------------------------------------------------------ damping PWM
    def start_pwm(self, freq_hz, duty_pct, duration_us):
        """Start a damping hold that stops by itself after duration_us (renew_pwm can extend it)."""
        # no busy check or 6 s budget, Damp's Wait for Settle and Wait's timeout cover them
        can_start = self.ok and not self.locked_out
        if can_start:
            self._pwm_freq = freq_hz
            self._pwm_high, self._pwm_low = pwm_cycles(self.constants, self.cyc_per_us, freq_hz, duty_pct)
            self._pwm_periods_left = periods_in(self.cyc_per_us, self._pwm_high, self._pwm_low, duration_us)
            self._seg_periods = periods_in(self.cyc_per_us, self._pwm_high, self._pwm_low,
                                           self.constants.DAMP_SEGMENT_MS * 1000)
            self.pwm_running = True
            self._pwm_queued = False

            # before the first segment goes in, as for a fire
            self.arm_edge_check()
            self.service()

        return can_start

    def renew_pwm(self, duration_us):
        """Renew a running hold: from now it runs for duration_us more (Damp's Renew Damp).
        Returns False if no hold is running."""
        # no 6 s budget, Damp's Wait ends on its timeout or HV <= 30 V
        if self.pwm_running and not self.locked_out:
            self._pwm_periods_left = periods_in(self.cyc_per_us, self._pwm_high, self._pwm_low, duration_us)

        return self.pwm_running

    def set_duty(self, duty_pct):
        """New duty for a running hold, used from the next segment on."""
        if self.pwm_running and not self.locked_out:
            self._pwm_high, self._pwm_low = pwm_cycles(self.constants, self.cyc_per_us,
                                                       self._pwm_freq, duty_pct)

    def run(self, kicker_action):
        """Do one kicker_action, handed on by the power stage once its checks pass."""
        action_type = kicker_action[0]
        if action_type == ACT_FIRE_PW:
            self.fire(kicker_action[1])
        elif action_type == ACT_START_PWM:
            self.start_pwm(kicker_action[1], kicker_action[2], kicker_action[3])
        elif action_type == ACT_RENEW_PWM:
            self.renew_pwm(kicker_action[1])
        elif action_type == ACT_SET_DUTY:
            self.set_duty(kicker_action[1])
        elif action_type == ACT_STOP_PWM:
            self.stop_pwm()
        else:
            # ACT_NONE: nothing asked this pass
            pass

    def service(self):
        """Keep the FIFO topped up while a hold runs. Call every loop."""
        if self.pwm_running and not self.locked_out:
            # a running hold pulses every period, so its last pulse is now
            self._remember_pulse_time()

            pio_sm = self._sm
            if self._pwm_queued and self._pwm_periods_left > 0 and self.idle():
                # FIFO ran dry mid-hold: the pin was LOW for a while (safe, but a glitch)
                self.underruns += 1

            # At most ONE segment waiting behind the running one: if the main loop hangs, the pin goes
            # LOW within 2 segments (50 ms) on its own.
            while self._pwm_periods_left > 0 and pio_sm.tx_fifo() < WORDS_PER_SEGMENT:
                segment_periods = min(self._seg_periods, self._pwm_periods_left)
                words = segment_words(segment_periods, self._pwm_high, self._pwm_low)
                pio_sm.put(words[0])
                pio_sm.put(words[1])
                pio_sm.put(words[2])
                self._pwm_periods_left -= segment_periods
                self._pwm_queued = True

            if self._pwm_periods_left == 0 and self.idle():
                self.pwm_running = False

    def stop_pwm(self):
        """End a damping hold. Returns True if the pin is LOW. A single kick pulse is left to finish."""
        pin_low = True
        if self.pwm_running and not self.locked_out:
            # the power stage clears the latches, only on the first stop after a start
            pin_low = self.abort()

        return pin_low

    # ------------------------------------------------------------------ abort
    def abort(self):
        """Pin LOW within one PIO cycle, drop anything queued. Returns True if the pin reads LOW."""
        pio_sm = self._sm

        # the PWM's last pulse is when it stopped (Coil Off Wait)
        if self.pwm_running:
            self._remember_pulse_time()

        # 'jmp idle side 0': the encoding is the absolute address with side bit 0
        pio_sm.exec(self._idle_pc)
        pio_sm.active(0)

        # clears the FIFO and goes back to the start, the pin stays PIO / LOW
        self._init_sm()
        self.pwm_running = False
        self._pwm_periods_left = 0
        self.aborts += 1
        return self._pin.value() == 0

    def shutdown(self):
        """Force safe and main.py's crash path: stop the PIO, pin back to GPIO LOW, then refuse everything."""
        # first, so nothing (power stage, loop.py's service(), the console) can start the PIO again
        self.locked_out = True
        self.pwm_running = False
        self._pwm_periods_left = 0
        try:
            machine.mem32[self._enable_clear_address] = self._edge_mask
            self._sm.exec(self._idle_pc)
            self._sm.active(0)
        finally:
            Pin(self._pin_no, Pin.OUT, value=0)
