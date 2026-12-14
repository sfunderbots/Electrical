# /* CHANGED: rewritten 2026-12-14 in the firmware's style; stages 4-7 wait for the charge ceiling decision */
"""Staged hardware bring-up of the chicker board, one typed "y" per stage. Battery connected, bank empty.

    python -m bench.bring_up --port COM5     # pip install pyserial, close Thonny first (it holds the port)
    python -m bench.bring_up --sim           # rehearse on the simulator (out of date, see sim/)

Stages:
  1  identify    firmware version, kicker PIO and CAN loopback self-tests, Idle Mode, bank empty
  2  sensors     battery against your multimeter, HV ~ 0, DONE low, break-beam block / unblock
  3  dry fire    no energy behind it: one kick pulse, then PWM bursts each cut by an abort, pin low every time
  end            Idle, bank below 10 V, logs in bench/logs/<date-time>/

Stages 4-7 (charging, the voltage ladder, hold power, full voltage) come back once the bench charge ceiling /
safe_chg is decided (docs/reviews/CHARGE-STATE-MACHINE-REVIEW.md element 9).

Every telemetry line is checked while a stage runs. CHARGE and the dump on together, HV above 15 V (nothing
charges in stages 1-3), a fault, or no telemetry for 0.5 s -> abort, Idle, and wait for the bank.
"""

import argparse
import json
import os
import random
import sys
import time

# the firmware's own numbers, so the two never disagree
FIRMWARE_FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "rp2040firmware")
sys.path.insert(0, FIRMWARE_FOLDER)
import constants
from comms import protocol as P

# ---- the link
TELEMETRY_PERIOD_MS = 50
TELEMETRY_SILENT_S = 0.5
PUMP_WAIT_S = 0.05
# well inside HEARTBEAT_TIMEOUT_MS, so the board stays ready
HEARTBEAT_PERIOD_S = 1.0

# ---- limits while stages 1-3 run
# nothing charges in stages 1-3
HV_ABORT_V = 15.0
BANK_EMPTY_V = 5.0
BANK_SAFE_TO_TOUCH_V = 10.0
# a full bank dumps in ~7 s
BANK_DUMP_TIMEOUT_S = 40.0
BATTERY_METER_TOLERANCE = 0.03

# ---- dry fire
DRY_KICK_PW_US = 500
DRY_ABORT_COUNT = 20
DRY_PWM_FREQUENCIES_HZ = (20000, 30000)
DRY_PWM_DUTY_MIN_PERCENT = 2.0
DRY_PWM_DUTY_MAX_PERCENT = 20.0
DRY_PWM_DURATION_MS = 300
DRY_ABORT_DELAY_MIN_S = 0.02
DRY_ABORT_DELAY_MAX_S = 0.2
# the abort has reached the telemetry by then
AFTER_ABORT_S = 0.06
# same random bursts every run
RANDOM_SEED = 1

# ---- waits
READY_TIMEOUT_S = 10.0
INFO_TIMEOUT_S = 2.0
TELEMETRY_TIMEOUT_S = 3.0
BEAM_TIMEOUT_S = 15.0
DRY_FIRE_TIMEOUT_S = 2.0


class BenchAbort(Exception):
    """Something unexpected: stop, Idle, wait for the bank."""


# ---------------------------------------------------------------------------------------- operators
class ConsoleOperator:
    """Henry at the keyboard."""
    def confirm(self, question):
        """True only for a typed y."""
        answer = input("\n>>> %s\n    type y to continue: " % question).strip().lower()
        return answer == "y"

    def ask_number(self, question):
        """A number, or None if Enter was pressed."""
        answer = input("\n>>> %s (Enter to skip): " % question).strip()
        number = None
        if answer:
            number = float(answer)

        return number

    def do(self, instruction):
        """Wait until the instruction is done."""
        input("\n>>> %s, then press Enter " % instruction)


class SimOperator:
    """Answers for a rehearsal on the simulator."""
    def __init__(self, link):
        self.link = link

    def confirm(self, question):
        """Always yes."""
        return True

    def ask_number(self, question):
        """The simulated battery, as a multimeter would read it."""
        number = None
        if "battery" in question.lower():
            number = round(self.link.sim.w.phys.vin(), 2)

        return number

    def do(self, instruction):
        """Moves the simulated ball for the break-beam steps."""
        lower_instruction = instruction.lower()
        if "unblock" in lower_instruction:
            self.link.sim.remove_ball()
        elif "block" in lower_instruction:
            self.link.sim.place_ball(0.005)


# ---------------------------------------------------------------------------------------- the procedure
class BringUp:
    """
    The stages, with every telemetry line checked on the way.

    Functions:
      1. run: every stage, then the safe end and the logs
      2. stage_identify / stage_sensors / stage_dry_fire: the stages
      3. wait_for_*: pump the link until something is true, or abort
      4. record: one PASS / FAIL line, a FAIL aborts
    """
    def __init__(self, link, operator, log_folder):
        self.link = link
        self.operator = operator
        self.log_folder = log_folder
        self.results = []
        self._prev_time_heartbeat = None

    # ==================================================================== plumbing
    def say(self, message):
        """One line on the PC's screen."""
        print(message, flush=True)

    def record(self, stage, check_name, passed, **measured):
        """One PASS / FAIL line. A FAIL stops the bring-up."""
        # kept for summary.json
        result = {"stage": stage, "check": check_name, "passed": bool(passed)}
        result.update(measured)
        self.results.append(result)

        # the measured values, e.g. " hv=3.2"
        measured_text = ""
        for name in measured:
            measured_text += " %s=%s" % (name, format_value(measured[name]))

        if passed:
            verdict = "PASS"
        else:
            verdict = "FAIL"

        self.say("  [%s] %s%s" % (verdict, check_name, measured_text))

        # a failed check stops here, run() makes the board safe
        if not passed:
            raise BenchAbort("%s: %s failed" % (stage, check_name))

    def send(self, line):
        """One console line, then read what came back."""
        self.link.send(line)

        # the reply arrives in this read
        self.pump()

    def pump(self):
        """Read the board, keep the heartbeat going, and check the latest telemetry."""
        # waits at most 50 ms, so the checks stay quick
        self.link.pump(PUMP_WAIT_S)

        # the board leaves ready 5 s after the Pi's last frame
        now_s = self.link.clock()
        heartbeat_due = self._prev_time_heartbeat is None or \
            now_s - self._prev_time_heartbeat >= HEARTBEAT_PERIOD_S
        if heartbeat_due:
            self._prev_time_heartbeat = now_s
            self.link.send("hb")

        # every read is checked, so a problem aborts within one line
        self.check_telemetry()

    def check_telemetry(self):
        """Abort on anything that must never happen while a stage runs."""
        telemetry = self.link.telemetry
        if telemetry is not None:
            # a line every 50 ms, a gap means the board hung or reset
            time_since_telemetry_s = self.link.clock() - self.link.telemetry_history[-1][0]

            # ch = CHARGE pin, nd = ~DISCHARGE pin (0 = dumping)
            charging_while_dumping = telemetry.get("ch") == 1 and telemetry.get("nd") == 0

            # the first problem found aborts
            if time_since_telemetry_s > TELEMETRY_SILENT_S:
                raise BenchAbort("telemetry silent for %.1f s" % time_since_telemetry_s)
            elif charging_while_dumping:
                raise BenchAbort("CHARGE and the dump on together")
            elif telemetry.get("hv", 0) > HV_ABORT_V:
                raise BenchAbort("HV %.1f V, nothing should charge" % telemetry["hv"])
            elif telemetry.get("fault", 0):
                # STATUS byte 3, any fault stops the bring-up
                raise BenchAbort("board reported fault %d" % telemetry["fault"])

    def telemetry_value(self, key):
        """One value from the latest telemetry line, None before the first."""
        value = None
        if self.link.telemetry is not None:
            value = self.link.telemetry.get(key)

        return value

    def gate(self, question):
        """The operator's go-ahead for a stage."""
        # anything but y stops the bring-up
        if not self.operator.confirm(question):
            raise BenchAbort("operator stopped at: " + question)

    # ==================================================================== waits
    def wait_for_telemetry_value(self, key, wanted_value, timeout_s, what):
        """Pump until telemetry key == wanted_value, or abort after timeout_s."""
        deadline_s = self.link.clock() + timeout_s
        found = False

        # pump checks each line too, so a fault aborts the wait
        while not found and self.link.clock() < deadline_s:
            self.pump()
            found = self.telemetry_value(key) == wanted_value

        if not found:
            raise BenchAbort("timed out waiting for " + what)

    def wait_for_bank_below(self, volts, timeout_s):
        """Pump until the bank reads below volts, or abort after timeout_s."""
        deadline_s = self.link.clock() + timeout_s
        bank_below = False
        while not bank_below and self.link.clock() < deadline_s:
            self.pump()

            # no telemetry yet counts as not below
            HV_voltage = self.telemetry_value("hv")
            bank_below = HV_voltage is not None and HV_voltage < volts

        if not bank_below:
            raise BenchAbort("bank not below %g V after %g s: check the dump path" % (volts, timeout_s))

    def wait_for_line(self, text, lines_before, timeout_s):
        """Pump until a line after lines_before holds text. Returns the line."""
        deadline_s = self.link.clock() + timeout_s
        found_line = None
        while found_line is None and self.link.clock() < deadline_s:
            # the line may already be in, so look before reading more
            for line in self.link.lines[lines_before:]:
                if text in line:
                    found_line = line

            if found_line is None:
                self.pump()

        if found_line is None:
            raise BenchAbort("no '%s' line from the board" % text)

        return found_line

    def wait_for_counter(self, key, wanted_count, timeout_s, what):
        """Pump until a telemetry counter reaches wanted_count, or abort after timeout_s."""
        deadline_s = self.link.clock() + timeout_s
        reached = False
        while not reached and self.link.clock() < deadline_s:
            self.pump()
            count = self.telemetry_value(key)

            # >= in case a telemetry line was skipped
            reached = count is not None and count >= wanted_count

        if not reached:
            raise BenchAbort("timed out waiting for " + what)

    def pause(self, seconds):
        """Keep reading and checking for this long."""
        deadline_s = self.link.clock() + seconds
        while self.link.clock() < deadline_s:
            # keeps the checks and the heartbeat going
            self.pump()

    # ==================================================================== stages
    def stage_identify(self):
        """Firmware, self-tests, ready, bank empty."""
        self.say("\n== 1 identify")

        # telemetry every 50 ms, check_telemetry reads each line
        self.send("tlm %d" % TELEMETRY_PERIOD_MS)

        # t is the board's ms clock, any value means telemetry is coming
        self.wait_for_counter("t", 0, TELEMETRY_TIMEOUT_S, "telemetry")

        # counted first, send() already reads the reply
        lines_before = len(self.link.lines)
        self.send("info")
        info_line = self.wait_for_line("fw=", lines_before, INFO_TIMEOUT_S)
        self.say("  " + info_line)

        # info line: "fw=... kicker=True (ok) can=True (ok) ..."
        self.record("identify", "kicker PIO self-test", "kicker=True" in info_line)

        # what follows "can=", e.g. "True (ok)"
        can_result = info_line.split("can=")[1]
        self.record("identify", "CAN loopback self-test", can_result.startswith("True"), result=can_result)

        # the shell monitor blocks ready unless the reed is closed
        if not self.operator.confirm("Is the shell fitted with its reed switch closed? (n turns the monitor off "
                                     "until the board restarts)"):
            self.send("shell 0")

        # ready needs the battery, the heartbeat and the shell
        self.wait_for_telemetry_value("mode", "IdleMode", READY_TIMEOUT_S, "Idle Mode (battery, heartbeat, shell)")
        self.record("identify", "board in Idle Mode", True, mode=self.telemetry_value("mode"))

        # it may hold charge from an earlier session
        self.wait_for_bank_below(BANK_EMPTY_V, BANK_DUMP_TIMEOUT_S)
        self.record("identify", "bank empty", True, hv=self.telemetry_value("hv"))

    def stage_sensors(self):
        """Battery, HV, DONE and the break-beam read what they should."""
        self.say("\n== 2 sensors")

        # the divider is only trusted once it matches a meter
        meter_voltage = self.operator.ask_number("Battery voltage on your multimeter")
        battery_voltage = self.telemetry_value("vb")

        # Enter skips the meter check
        if meter_voltage is not None:
            battery_difference = abs(battery_voltage - meter_voltage)
            self.record("sensors", "battery reading within 3 % of the multimeter",
                        battery_difference <= BATTERY_METER_TOLERANCE * meter_voltage,
                        board=battery_voltage, meter=meter_voltage)

        # outside it the charge machine stays in Wait for Bat
        self.record("sensors", "battery inside the charge window",
                    constants.BATT_ON_MIN_V < battery_voltage <= constants.BATT_MAX_V, vb=battery_voltage)

        # nothing charges yet, so the bank is empty and DONE low
        self.record("sensors", "HV ~ 0", self.telemetry_value("hv") < BANK_EMPTY_V, hv=self.telemetry_value("hv"))
        self.record("sensors", "DONE low while idle", self.telemetry_value("done") == 0)

        # beam=1 while the ball breaks it
        self.operator.do("Block the break-beam (ball or finger in the mouth)")
        self.wait_for_telemetry_value("beam", 1, BEAM_TIMEOUT_S, "the beam to break")
        self.operator.do("Unblock the break-beam")
        self.wait_for_telemetry_value("beam", 0, BEAM_TIMEOUT_S, "the beam to clear")
        self.record("sensors", "break-beam follows the ball", True)

    def stage_dry_fire(self):
        """The kicker on the real KICK pin with an empty bank: one pulse, then PWM bursts cut by aborts."""
        self.say("\n== 3 dry fire (bank empty, no energy behind the pulses)")
        self.gate("Dry fire: the bank is empty, but the solenoid may click. Kicker area clear?")

        # one pulse first, on the real KICK pin
        pulses_before = self.telemetry_value("kicks")
        self.send("dry kick %d" % DRY_KICK_PW_US)
        self.wait_for_counter("kicks", pulses_before + 1, DRY_FIRE_TIMEOUT_S, "the dry kick")

        # the PIO ends the pulse by itself
        self.wait_for_telemetry_value("kp", 0, DRY_FIRE_TIMEOUT_S, "the kick pin low after the pulse")
        self.record("dry fire", "one %d us pulse, pin low after" % DRY_KICK_PW_US, True)

        # bursts cut at random points: the pin must always end low
        aborts_before = self.telemetry_value("ab")

        # same seed, same bursts, so runs can be compared
        random_numbers = random.Random(RANDOM_SEED)
        for abort_number in range(DRY_ABORT_COUNT):
            pwm_frequency = random_numbers.choice(DRY_PWM_FREQUENCIES_HZ)
            pwm_duty = random_numbers.uniform(DRY_PWM_DUTY_MIN_PERCENT, DRY_PWM_DUTY_MAX_PERCENT)
            self.send("dry pwm %d %g %d" % (pwm_frequency, pwm_duty, DRY_PWM_DURATION_MS))

            # cut the burst at a random point
            self.pause(random_numbers.uniform(DRY_ABORT_DELAY_MIN_S, DRY_ABORT_DELAY_MAX_S))
            self.send("dry abort")

            # telemetry counts every abort
            self.wait_for_counter("ab", aborts_before + abort_number + 1, DRY_FIRE_TIMEOUT_S,
                                  "abort %d" % abort_number)
            self.pause(AFTER_ABORT_S)

            # a pin left high would hold the IGBT on
            kick_pin = self.telemetry_value("kp")
            if kick_pin != 0:
                self.record("dry fire", "pin low after abort %d" % abort_number, False, kp=kick_pin)

        self.record("dry fire", "%d random aborts, pin low every time" % DRY_ABORT_COUNT, True)

        # an underrun means the main loop fell behind the PIO
        self.record("dry fire", "no PWM underruns", self.telemetry_value("ur") == 0, ur=self.telemetry_value("ur"))

    # ==================================================================== run
    def run(self):
        """Every stage in order. Any abort or Ctrl-C ends in Idle with the bank checked."""
        passed = False
        stop_reason = ""
        try:
            # stops at the first failed stage
            self.stage_identify()
            self.stage_sensors()
            self.stage_dry_fire()
            passed = True
        except BenchAbort as error:
            stop_reason = str(error)
            self.say("\n!! ABORT: " + stop_reason)
        except KeyboardInterrupt:
            stop_reason = "operator Ctrl-C"
            self.say("\n!! ABORT: " + stop_reason)

        # always, even after an abort: board safe, logs written
        finally:
            self.safe_end()
            self.write_logs(passed, stop_reason)

        if passed:
            self.say("\nRESULT: ALL STAGES PASSED")
        else:
            self.say("\nRESULT: STOPPED - " + stop_reason)

        return passed

    def safe_end(self):
        """Idle, then wait for the bank to be safe to touch."""
        self.say("\n== end: Idle, waiting for the bank to fall below %g V" % BANK_SAFE_TO_TOUCH_V)
        try:
            # Idle Mode dumps the bank
            self.send("idle")
            self.wait_for_bank_below(BANK_SAFE_TO_TOUCH_V, BANK_DUMP_TIMEOUT_S)
            self.say("  bank at %.1f V" % self.telemetry_value("hv"))
        except Exception as error:      # noqa - whatever went wrong, say the bank may be live
            self.say("!! could not confirm the bank is empty (%r): DO NOT TOUCH the board" % (error,))

    def write_logs(self, passed, stop_reason):
        """summary.json and every line the board printed."""
        # no folder when a test runs it
        if self.log_folder:
            os.makedirs(self.log_folder, exist_ok=True)
            summary = {"passed": passed, "stop_reason": stop_reason, "results": self.results}

            # every check, for comparing runs
            with open(os.path.join(self.log_folder, "summary.json"), "w") as summary_file:
                json.dump(summary, summary_file, indent=1, default=str)

            # the board's own lines, for anything the checks missed
            with open(os.path.join(self.log_folder, "board_output.txt"), "w") as output_file:
                output_file.write("\n".join(self.link.lines))

            self.say("  logs: " + self.log_folder)


def format_value(value):
    """Floats to 3 significant figures for the PASS / FAIL lines."""
    formatted_value = value
    if isinstance(value, float):
        formatted_value = "%.3g" % value

    return formatted_value


def main(arguments=None):
    """Pick the link from the command line, run the bring-up, return 0 if every stage passed."""
    parser = argparse.ArgumentParser(description="Staged hardware bring-up of the chicker board.")
    parser.add_argument("--port", help="serial port of the board (e.g. COM5)")
    parser.add_argument("--sim", action="store_true", help="rehearse on the simulator")
    options = parser.parse_args(arguments)
    from bench.link import SerialLink, SimLink

    # the simulator answers the operator's questions itself
    if options.sim:
        link = SimLink()
        operator = SimOperator(link)
        log_prefix = "sim-"
    elif options.port:
        link = SerialLink(options.port)
        operator = ConsoleOperator()
        log_prefix = ""
    else:
        parser.error("give --port COMx or --sim")

    # one log folder per run, named by its start time
    start_time = time.strftime("%Y%m%d-%H%M%S")
    log_folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", log_prefix + start_time)
    passed = BringUp(link, operator, log_folder).run()
    link.close()
    exit_code = 0 if passed else 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
# /* END ========================== */
