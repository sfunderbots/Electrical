# Bench capture with the real firmware: the board runs exactly as in a match (supervisor, mode, damp and charge
# machines), this script only stands in for the Pi. It records the bank voltage fast during a real damp while a ball
# is rolled into the plunger, then dumps the bank and prints the recording for host_analyse.py. Offline only: nothing
# here decides anything on the board.
#
# !! HIGH VOLTAGE. Bench only, solenoid clamped, hands and face clear of the kicker. The firmware only damps a full
#    bank (>= 180 V, charges to ~210 V). For first hits at a low voltage use bench_impact_capture.py. !!
#
# Copy the firmware (rp2040firmware/ contents + canbus/), hv_dma_capture.py and this file to the board. Stop main.py
# within 3 s of boot (Ctrl-C / Thonny Stop) or rename it. Needs MicroPython 1.22+ (rp2.DMA). Then:
#     mpremote exec "import damp_impact_capture as d; d.run()" > damp_ball1.txt
#     python host_analyse.py damp_ball1.txt --plot

from machine import Pin
import constants

# /* CHANGED: pin names end in _PIN, like KICK_PIN */
# Power pins safe before anything else, as main.py
Pin(constants.CHARGE_PIN, Pin.OUT, value=0)
Pin(constants.NOT_DISCHARGE_PIN, Pin.OUT, value=0)
Pin(constants.KICK_PIN, Pin.OUT, value=0)
Pin(constants.CHIP_PIN, Pin.OUT, value=0)
# /* END ========================== */

import gc
import utime
from comms import protocol as P
from hardware.kicker import ACT_NONE, ACT_FIRE_PW, ACT_START_PWM, ACT_RENEW_PWM, ACT_SET_DUTY, ACT_STOP_PWM
# /* CHANGED: Damp is a sheet of the mode machine now */
from state_machines.mode_sm.mode_sm import DAMP_CHARGE_HOLD
# /* END ========================== */
from hv_dma_capture import HvCapture

# The Pi sends one every 200 ms
HEARTBEAT_PERIOD_MS = 200
# battery debounce (1.5 s) + the 2 s wait after the battery + a full charge (~1.6 s), with margin
CHARGE_TIMEOUT_MS = 15000
# the damp's 500 ms spacing, HV and the charger finishing, before its Charge Hold
DAMP_START_TIMEOUT_MS = 10000
DUMP_DONE_V = 5.0
DUMP_TIMEOUT_MS = 30000
# the DMA may not have written the very newest samples yet
DMA_LAG_SAMPLES = 2

KICKER_ACTION_NAMES = {ACT_FIRE_PW: "fire", ACT_START_PWM: "start_pwm", ACT_RENEW_PWM: "renew_pwm",
                       ACT_SET_DUTY: "set_duty", ACT_STOP_PWM: "stop_pwm"}


def run(hold_ms=3000, rate_hz=12500, capture_s=3.0, countdown_s=3, comp_mode=None, ignore_shell=True,
        freq_hz=constants.DAMP_FREQ_DEFAULT, duty_pct=constants.DAMP_DUTY_DEFAULT,
        initial_kick_us=constants.DAMP_INITIAL_KICK_US):
    """
    One damp with the real firmware, recorded from its Charge Hold for capture_s.

    hold_ms        the DAMP's timeout (match default 3 s); keep it about as long as capture_s
    rate_hz        ADC samples per second. rate_hz x capture_s x 2 bytes must fit in RAM (~80 KB)
    comp_mode      None = as in constants.py; 0 = constant duty (no HV adjustment), for comparing
    ignore_shell   the shell monitor is turned off, as the Pi can (0x2A3): no shell on the bench
    """
    saved_constants = (constants.WATCHDOG_MS, constants.DAMP_COMP_MODE)
    # /* CHANGED: pin names end in _PIN, like KICK_PIN */
    # the big buffer first, while RAM is free
    gc.collect()
    capture = HvCapture(constants.ADC_HV_PIN, rate_hz, int(rate_hz * capture_s))
    # /* END ========================== */
    if not capture.has_dma():
        raise RuntimeError("needs MicroPython 1.22+ (rp2.DMA): the firmware must keep running while it records")

    # printing the recording takes seconds without feeding it
    constants.WATCHDOG_MS = 0
    if comp_mode is not None:
        constants.DAMP_COMP_MODE = comp_mode

    from hardware.board import Board
    # /* CHANGED: app.py is now loop.py, App is MainLoop */
    from loop import MainLoop
    # /* END ========================== */
    board = None
    bench = None
    try:
        board = Board(constants)
        app = MainLoop(board, constants)
        # telemetry lines would bury the bench messages
        app.telemetry_period_ms = 0
        bench = DampCapture(app, capture)
        bench.meta.update({"mode": "firmware_damp", "target_v": "full", "hold_ms": hold_ms,
                           "comp_mode": constants.DAMP_COMP_MODE})
        bench.run_damp(hold_ms, countdown_s, ignore_shell, freq_hz, duty_pct, initial_kick_us)
        bench.print_capture()
    except BaseException:
        _make_safe(board, bench)
        raise
    finally:
        constants.WATCHDOG_MS, constants.DAMP_COMP_MODE = saved_constants


class HeldReading:
    """Stands in for an ADC channel while the DMA owns the ADC: keeps its last reading."""
    def __init__(self, adc):
        self.reading = adc.read_u16()

    def read_u16(self):
        return self.reading


class DampCapture:
    """
    Stands in for the Pi, records the bank voltage during the real damp, and logs what the firmware did.

    Functions:
      1. run_damp: heartbeats, CHARGE, wait for the bank, countdown, DAMP, record, IDLE, wait for the dump
      2. run_pass: one firmware loop pass, plus a heartbeat when due and the recording's bookkeeping
      3. print_capture: the recording, its META and EVENT lines, for host_analyse.py
    """
    def __init__(self, app, capture):
        self.app = app
        self.capture = capture
        # (sample, HV, text) for every damp state, kicker action and charge state while recording
        self.events = []
        self.meta = {}
        self.recording = False
        self.recording_done = False
        self._capture_start_us = 0
        self._heartbeat_seq = 0
        self._prev_heartbeat_ms = utime.ticks_ms()
        self._prev_damp_state = app.mode.state
        self._prev_charge_state = app.charge.state
        # the firmware's own readers, put back when the recording ends
        self._board_hv_raw = None
        self._board_adcs = None
        self._held_HV_raw = 0

    # ==================================================================== the run
    def run_damp(self, hold_ms, countdown_s, ignore_shell, freq_hz, duty_pct, initial_kick_us):
        app = self.app
        if ignore_shell:
            _say("shell monitor off for this bench run")
            self.send(constants.CAN_ID_SHELL_MONITOR, P.encode_shell_monitor(0))

        _say("waiting for the battery and the first heartbeat")
        self.run_until(lambda: app.supervisor.ready, CHARGE_TIMEOUT_MS, "ready")

        _say("charging to %.0f V (CHARGE command)" % constants.DAMP_MIN_HV)
        self.send(constants.CAN_ID_MODE, P.encode_mode(P.MODE_CHARGE))
        self.run_until(lambda: app.HV_voltage >= constants.DAMP_MIN_HV, CHARGE_TIMEOUT_MS, "charging")
        self.meta["hv_before"] = round(app.HV_voltage, 2)

        for seconds_left in range(countdown_s, 0, -1):
            _say("roll the ball in after GO ... %d" % seconds_left)
            self.run_for(1000)
        _say("GO")
        self.send(constants.CAN_ID_DAMP, P.encode_damp(freq_hz, duty_pct, hold_ms, initial_kick_us))

        # the recording starts at the damp's Charge Hold and stops itself when the buffer is full
        recording_ms = int(1000 * self.capture.n / self.capture.rate_hz)
        self.run_until(lambda: self.recording_done, DAMP_START_TIMEOUT_MS + recording_ms, "recording")

        _say("dumping (IDLE command)")
        self.send(constants.CAN_ID_MODE, P.encode_mode(P.MODE_IDLE))
        is_dumped = lambda: app.power.discharging and app.HV_voltage < DUMP_DONE_V
        self.run_until(is_dumped, DUMP_TIMEOUT_MS, "dumping")
        _say("bank dumped: %.1f V" % app.HV_voltage)

    def send(self, can_id, data):
        """A frame from the 'Pi': the same path as CAN."""
        self.app.inject_frame(can_id, data)

    def run_until(self, is_done, timeout_ms, what):
        """Loop passes until is_done(), or raise after timeout_ms."""
        start_ms = utime.ticks_ms()
        done = is_done()
        timed_out = False
        while not done and not timed_out:
            self.run_pass()
            done = is_done()
            timed_out = utime.ticks_diff(utime.ticks_ms(), start_ms) > timeout_ms
        if not done:
            raise RuntimeError("%s: not done after %d ms (HV %.1f V)" % (what, timeout_ms, self.app.HV_voltage))

    def run_for(self, duration_ms):
        """Loop passes for duration_ms: the firmware never stops running."""
        start_ms = utime.ticks_ms()
        while utime.ticks_diff(utime.ticks_ms(), start_ms) < duration_ms:
            self.run_pass()

    def run_pass(self):
        now_ms = utime.ticks_ms()
        if utime.ticks_diff(now_ms, self._prev_heartbeat_ms) >= HEARTBEAT_PERIOD_MS:
            self._prev_heartbeat_ms = now_ms
            self._heartbeat_seq = (self._heartbeat_seq + 1) & P.BYTE_MAX
            self.send(constants.CAN_ID_HEARTBEAT, P.encode_heartbeat(self._heartbeat_seq))
        self.app.run_one_loop()
        self._after_pass()

    # ==================================================================== recording
    def _after_pass(self):
        """Start the recording at Charge Hold, log what the firmware did, stop when the buffer is full."""
        app = self.app
        damp = app.mode
        damp_state_changed = damp.state != self._prev_damp_state
        charge_state_changed = app.charge.state != self._prev_charge_state
        self._prev_damp_state = damp.state
        self._prev_charge_state = app.charge.state

        if not self.recording and not self.recording_done and damp.state == DAMP_CHARGE_HOLD:
            self._start_recording()
            self._log("damp=" + damp.state_name())

        elif self.recording:
            if damp_state_changed:
                self._log("damp=" + damp.state_name())
            # each action sits in a one-pass state, so it is seen once
            if damp.kicker_action[0] != ACT_NONE:
                self._log_kicker_action(damp.kicker_action)
            if charge_state_changed:
                self._log("charge=" + app.charge.state_name())
            if not self.capture.running():
                self._stop_recording()

    def _start_recording(self):
        board = self.app.board
        # the firmware's ADC reads would switch the ADC away from HV mid-recording
        self._board_hv_raw = board.hv_raw
        self._board_adcs = (board.adc_shell, board.adc_batt, board.adc_5v)
        self._held_HV_raw = board.hv_raw()
        board.adc_shell = HeldReading(board.adc_shell)
        board.adc_batt = HeldReading(board.adc_batt)
        board.adc_5v = HeldReading(board.adc_5v)
        board.hv_raw = self._hv_raw_from_capture
        self.capture.start()
        self._capture_start_us = utime.ticks_us()
        self.recording = True
        _say("recording %d samples at %d Hz" % (self.capture.n, self.capture.rate_hz))

    def _stop_recording(self):
        capture = self.capture
        capture.wait()
        self.meta["used_dma"] = capture.used_dma
        # ADC back to machine.ADC before the firmware reads it again
        capture.release()
        self._restore_readers()
        self.recording = False
        self.recording_done = True
        damp = self.app.mode
        self.meta.update({"hv_after": round(self.app.HV_voltage, 2), "rate_hz": capture.rate_hz, "n": capture.n,
                          "adc_vref": constants.ADC_VREF, "hv_divider": constants.HV_DIVIDER,
                          "freq_hz": damp.damp_freq, "duty_pct": damp.damp_duty_percent,
                          "initial_kick_us": damp.damp_initial_kick_PW})

    def _restore_readers(self):
        board = self.app.board
        if self._board_hv_raw is not None:
            board.hv_raw = self._board_hv_raw
            board.adc_shell, board.adc_batt, board.adc_5v = self._board_adcs
            self._board_hv_raw = None

    def _sample_now(self):
        """The sample the ADC is taking now: it runs on its own exact clock from the start."""
        elapsed_us = utime.ticks_diff(utime.ticks_us(), self._capture_start_us)
        return elapsed_us * self.capture.rate_hz // 1_000_000

    def _hv_raw_from_capture(self):
        """The firmware's HV reading while recording: the newest samples, averaged as board.hv_raw does."""
        capture = self.capture
        newest = min(self._sample_now() - DMA_LAG_SAMPLES, capture.n - 1)
        if newest < 0:
            # nothing written yet: the last reading before the recording
            HV_raw = self._held_HV_raw
        else:
            oldest = max(newest - constants.HV_OVERSAMPLE + 1, 0)
            reading_sum = 0
            for sample in range(oldest, newest + 1):
                reading_sum += capture.count(sample)
            # 12-bit counts to read_u16's 16-bit scale
            HV_raw = (reading_sum // (newest - oldest + 1)) << 4
        return HV_raw

    def _log(self, text):
        sample = min(self._sample_now(), self.capture.n - 1)
        self.events.append((sample, self.app.HV_voltage, text))

    def _log_kicker_action(self, kicker_action):
        name = KICKER_ACTION_NAMES.get(kicker_action[0], str(kicker_action[0]))
        self._log("action=" + " ".join([name] + [str(value) for value in kicker_action[1:]]))
        # host_analyse.py skips the kick and PWM start with these
        sample = self.events[-1][0]
        first_sample_keys = {ACT_FIRE_PW: "kick_at_sample", ACT_START_PWM: "pwm_at_sample",
                             ACT_STOP_PWM: "pwm_stopped_at_sample"}
        key = first_sample_keys.get(kicker_action[0])
        if key is not None and key not in self.meta:
            self.meta[key] = sample

    # ==================================================================== output
    def print_capture(self):
        print("BEGIN_CAPTURE")
        print("META " + " ".join("%s=%s" % (key, value) for key, value in self.meta.items()))
        for sample, HV_voltage, text in self.events:
            print("EVENT %d %.2f %s" % (sample, HV_voltage, text))
        for line in self.capture.lines():
            print(line)
        print("END_CAPTURE errors=%d" % self.capture.errors)


def _make_safe(board, bench):
    """Anything went wrong: kick pin low, CHARGE low, dump on, as main.py."""
    try:
        if bench is not None:
            bench.capture.release()
            bench._restore_readers()
        if board is not None:
            board.safe_shutdown(constants.CHG_DISCHARGE_DEADTIME_MS)
    finally:
        # /* CHANGED: pin names end in _PIN, like KICK_PIN */
        Pin(constants.CHARGE_PIN, Pin.OUT, value=0)
        Pin(constants.NOT_DISCHARGE_PIN, Pin.OUT, value=0)
        Pin(constants.KICK_PIN, Pin.OUT, value=0)
        # /* END ========================== */
        _say("!! stopped: outputs safe, bank dumping (~7 s for a full bank). Check HV before touching")


def _say(message):
    print("# " + message)
