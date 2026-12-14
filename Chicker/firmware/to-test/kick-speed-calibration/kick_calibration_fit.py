"""
Fits the kick calibration from logged passes (pass_loop.py writes them). Runs on the PC.

    python kick_calibration_fit.py passes.csv

Per robot: launch speed against PW, and against HV when the log covers a range of HV.
Shared by every pass: the ball's slow-down (sliding, then rolling), each Pi's clock offset, the
timing bias (event latencies), and the damp receive delay (only if damp receives are in the log).

Prints, in Rustware's own terms:
  * each robot's speed -> PW quadratic (kick_speed_to_pulse_width_us, crates/robot/main/src/lib.rs)
  * the ball's sliding and rolling accelerations (crates/perception/config/common.toml)
  * the PW table, the HV gains (to-test/kick-hv-compensation), and today's quadratic against the ball
"""

import csv
import math
import sys

import numpy as np
from scipy.optimize import least_squares


# ---- geometry, measure on the robot [MEASURE]
BALL_START_OFFSET_M = 0.08      # robot centre to the ball's centre, ball resting in the kicker
BALL_ARRIVE_OFFSET_M = 0.10     # robot centre to the ball's centre when it breaks the receiver's beam

# ---- ball model, Rustware crates/perception/config/common.toml (master, 2026-11-02)
ROLLING_SPEED_RATIO = 0.685     # sliding_to_rolling_speed_switch_ratio: kept, not fitted (too close to the decels)
AI_SLIDE_DECEL = 2.646          # -sliding_acceleration, the fit's starting guess
AI_ROLL_DECEL = 0.3022          # -rolling_acceleration, the fit's starting guess

# ---- today's speed -> PW on the robot's Pi: kick_speed_to_pulse_width_us, crates/robot/main/src/lib.rs
AI_PW_QUADRATIC = (47.96, 85.596, 583.45)   # PW_us = a*v^2 + b*v + c

# ---- fit
HV_REF_V = 210.0                 # full bank: the PW table is for this HV
HV_SPREAD_TO_FIT_V = 30.0        # the HV effect is only fitted if the log covers this much HV
PW_KNOTS = 6                     # points on each robot's speed-against-PW curve
SHORTFALL_SPEED_M_S = 0.1        # past where the model stops the ball: a steep, smooth error the fit can climb out of
TIMING_SCALE_S = 0.005           # residuals above this count less (soft_l1), a bad timestamp can't drag the fit
FULL_BANK_MIN_V = 200.0          # the quadratic comparison uses full-bank kicks only, HV would blur it
TABLE_SPEEDS_M_S = (1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5)
HV_TABLE_V = (100.0, 130.0, 160.0, 190.0, 210.0)


# ==================================================================== ball model (Rustware world/src/ball.rs)
def ball_arrival_time(distance_m, launch_speed, slide_decel, roll_decel):
    """Seconds for the ball to roll distance_m, or inf if it stops short."""
    # sliding until the ball spins up to rolling speed
    rolling_speed = ROLLING_SPEED_RATIO * launch_speed
    slide_time = (launch_speed - rolling_speed) / slide_decel
    slide_distance = launch_speed * slide_time - 0.5 * slide_decel * slide_time ** 2

    if distance_m <= slide_distance:
        # arrives while still sliding
        arrival_time = (launch_speed - math.sqrt(max(launch_speed ** 2 - 2.0 * slide_decel * distance_m, 0.0))) / slide_decel
    else:
        # then rolling, slowing much less
        rolling_distance = distance_m - slide_distance
        discriminant = rolling_speed ** 2 - 2.0 * roll_decel * rolling_distance
        if discriminant < 0.0:
            arrival_time = math.inf
        else:
            arrival_time = slide_time + (rolling_speed - math.sqrt(discriminant)) / roll_decel

    return arrival_time


def flight_time_for_fit(distance_m, launch_speed, slide_decel, roll_decel):
    """ball_arrival_time, but past the stopping point it keeps growing, so the fit has a slope to follow."""
    arrival_time = ball_arrival_time(distance_m, launch_speed, slide_decel, roll_decel)
    if math.isinf(arrival_time):
        rolling_speed = ROLLING_SPEED_RATIO * launch_speed
        slide_time = (launch_speed - rolling_speed) / slide_decel
        slide_distance = launch_speed * slide_time - 0.5 * slide_decel * slide_time ** 2
        stop_time = slide_time + rolling_speed / roll_decel
        stop_distance = slide_distance + rolling_speed ** 2 / (2.0 * roll_decel)
        arrival_time = stop_time + (distance_m - stop_distance) / SHORTFALL_SPEED_M_S

    return arrival_time


def launch_speed_from_flight(distance_m, flight_time_s, slide_decel, roll_decel):
    """The launch speed that covers distance_m in flight_time_s (bisection, arrival time falls as speed rises)."""
    low_speed, high_speed = 0.05, 20.0
    for _ in range(60):
        middle_speed = 0.5 * (low_speed + high_speed)
        if ball_arrival_time(distance_m, middle_speed, slide_decel, roll_decel) > flight_time_s:
            low_speed = middle_speed
        else:
            high_speed = middle_speed

    return 0.5 * (low_speed + high_speed)


def AI_speed_for_PW(PW_us):
    """Inverse of today's quadratic: the speed the AI thinks a PW gives."""
    a, b, c = AI_PW_QUADRATIC
    speed = 0.0
    if PW_us > c:
        speed = (-b + math.sqrt(b * b - 4.0 * a * (c - PW_us))) / (2.0 * a)

    return speed


# ==================================================================== the log
def pass_distance(row):
    """Ball start in the kicker to the ball breaking the receiver's beam, from the two poses."""
    start_x = row["kicker_x"] + BALL_START_OFFSET_M * math.cos(row["kicker_heading"])
    start_y = row["kicker_y"] + BALL_START_OFFSET_M * math.sin(row["kicker_heading"])
    arrive_x = row["receiver_x"] + BALL_ARRIVE_OFFSET_M * math.cos(row["receiver_heading"])
    arrive_y = row["receiver_y"] + BALL_ARRIVE_OFFSET_M * math.sin(row["receiver_heading"])
    return math.hypot(arrive_x - start_x, arrive_y - start_y)


NUMBER_COLUMNS = ("PW_us", "HV_V", "kicker_x", "kicker_y", "kicker_heading", "receiver_x", "receiver_y",
                  "receiver_heading", "t_kick_s", "t_arrive_s")


def read_passes(path):
    """Every logged pass with an arrival, numbers as floats, plus its distance."""
    passes = []
    with open(path, newline="") as log_file:
        for row in csv.DictReader(log_file):
            # a missed pass has no arrival time, nothing to fit
            if row["t_arrive_s"]:
                for column in NUMBER_COLUMNS:
                    row[column] = float(row[column])

                row["distance_m"] = pass_distance(row)
                passes.append(row)

    return passes


# ==================================================================== the model
class KickModel:
    """Turns the parameter vector into speeds and flight times. Layout in _layout()."""

    def __init__(self, passes):
        self.passes = passes
        self.robots = sorted({row["kicker"] for row in passes} | {row["receiver"] for row in passes})
        self.kicking_robots = sorted({row["kicker"] for row in passes})

        # each robot's curve spans the PWs it fired
        self.PW_knots = {}
        for robot in self.kicking_robots:
            robot_PWs = [row["PW_us"] for row in passes if row["kicker"] == robot]
            self.PW_knots[robot] = np.linspace(min(robot_PWs), max(robot_PWs), PW_KNOTS)

        # HV only fitted if the log covers enough of it, near full it can't be told apart
        all_HVs = [row["HV_V"] for row in passes]
        self.fit_HV = max(all_HVs) - min(all_HVs) >= HV_SPREAD_TO_FIT_V
        self.has_damp = any(row["receive_mode"] == "damp" for row in passes)
        self._layout()

    def _layout(self):
        """Where each value sits in the parameter vector, and its starting guess."""
        names, guesses = [], []
        for robot in self.kicking_robots:
            # start from today's quadratic: speed at the first knot, then positive steps (the curve only rises)
            knot_speeds = [max(AI_speed_for_PW(PW_us), 0.2) for PW_us in self.PW_knots[robot]]
            names.append(("speed_log", robot, 0))
            guesses.append(math.log(knot_speeds[0]))
            for knot in range(1, PW_KNOTS):
                names.append(("speed_log", robot, knot))
                guesses.append(math.log(max(knot_speeds[knot] - knot_speeds[knot - 1], 0.05)))

            if self.fit_HV:
                names.append(("HV_exponent", robot, None))
                guesses.append(1.0)

        names += [("slide_decel_log", None, None), ("roll_decel_log", None, None), ("timing_bias", None, None)]
        guesses += [math.log(AI_SLIDE_DECEL), math.log(AI_ROLL_DECEL), 0.0]

        # the first robot's clock is the reference
        for robot in self.robots[1:]:
            names.append(("clock_offset", robot, None))
            guesses.append(0.0)

        if self.has_damp:
            names.append(("damp_delay", None, None))
            guesses.append(0.0)

        self.names = names
        self.initial_guess = np.array(guesses)

    def unpack(self, parameters):
        """Parameter vector to named values."""
        values = {"knot_speeds": {}, "HV_exponent": {}, "clock_offset": {self.robots[0]: 0.0}, "damp_delay": 0.0}
        for robot in self.kicking_robots:
            values["knot_speeds"][robot] = np.zeros(PW_KNOTS)
            values["HV_exponent"][robot] = 0.0

        for (kind, robot, knot), value in zip(self.names, parameters):
            if kind == "speed_log":
                values["knot_speeds"][robot][knot] = math.exp(value)
            elif kind == "HV_exponent":
                values["HV_exponent"][robot] = value
            elif kind == "clock_offset":
                values["clock_offset"][robot] = value
            elif kind in ("slide_decel_log", "roll_decel_log"):
                values[kind.replace("_log", "")] = math.exp(value)
            else:
                values[kind] = value

        # steps to speeds
        for robot in self.kicking_robots:
            values["knot_speeds"][robot] = np.cumsum(values["knot_speeds"][robot])

        return values

    def launch_speed(self, values, robot, PW_us, HV_V):
        """Launch speed for one kick: the robot's PW curve, scaled for HV."""
        speed_at_full = float(np.interp(PW_us, self.PW_knots[robot], values["knot_speeds"][robot]))
        return speed_at_full * (HV_V / HV_REF_V) ** values["HV_exponent"][robot]

    def residuals(self, parameters):
        """Predicted minus measured time between the two Pi timestamps, every pass."""
        values = self.unpack(parameters)
        errors = np.zeros(len(self.passes))
        for index, row in enumerate(self.passes):
            speed = self.launch_speed(values, row["kicker"], row["PW_us"], row["HV_V"])
            flight_time = flight_time_for_fit(row["distance_m"], speed, values["slide_decel"], values["roll_decel"])

            # each Pi stamps on its own clock, plus the event latencies, plus the damp's delay
            predicted_gap = (flight_time + values["timing_bias"] + values["clock_offset"][row["receiver"]]
                             - values["clock_offset"][row["kicker"]])
            if row["receive_mode"] == "damp":
                predicted_gap += values["damp_delay"]

            errors[index] = predicted_gap - (row["t_arrive_s"] - row["t_kick_s"])

        return errors


def fit(passes):
    """Least squares over every pass. Returns the model and the fitted values."""
    model = KickModel(passes)
    solution = least_squares(model.residuals, model.initial_guess, loss="soft_l1", f_scale=TIMING_SCALE_S)
    values = model.unpack(solution.x)
    values["rms_ms"] = 1000.0 * math.sqrt(np.mean(model.residuals(solution.x) ** 2))
    return model, values


# ==================================================================== results in Rustware's terms
def PW_for_speed(model, values, robot, speed, HV_V=HV_REF_V):
    """Inverse of the PW curve, None outside what was measured."""
    knot_speeds = values["knot_speeds"][robot] * (HV_V / HV_REF_V) ** values["HV_exponent"][robot]
    PW_us = None
    if knot_speeds[0] <= speed <= knot_speeds[-1]:
        PW_us = float(np.interp(speed, knot_speeds, model.PW_knots[robot]))

    return PW_us


def fitted_quadratic(model, values, robot):
    """The robot's curve as Rustware's PW = a*v^2 + b*v + c, over the speeds measured, and its worst error."""
    speeds = np.linspace(values["knot_speeds"][robot][0], values["knot_speeds"][robot][-1], 50)
    PWs = np.array([PW_for_speed(model, values, robot, speed) for speed in speeds])
    coefficients = np.polyfit(speeds, PWs, 2)
    worst_error_us = float(np.max(np.abs(np.polyval(coefficients, speeds) - PWs)))
    return coefficients, speeds[0], speeds[-1], worst_error_us


def measured_launch_speed(values, row):
    """This pass's launch speed, from its own flight time with the fitted timing taken out."""
    flight_time = (row["t_arrive_s"] - row["t_kick_s"] - values["timing_bias"]
                   - values["clock_offset"][row["receiver"]] + values["clock_offset"][row["kicker"]])
    if row["receive_mode"] == "damp":
        flight_time -= values["damp_delay"]

    return launch_speed_from_flight(row["distance_m"], flight_time, values["slide_decel"], values["roll_decel"])


def print_report(model, values):
    """Ball model and timing, then per robot: the quadratic, the PW table, HV gains, today's quadratic."""
    print("%d passes, timing error %.1f ms rms" % (len(model.passes), values["rms_ms"]))
    print("timing bias %.1f ms, damp delay %.1f ms" % (1000 * values["timing_bias"], 1000 * values["damp_delay"]))
    for robot in model.robots:
        print("clock offset %s: %+.1f ms" % (robot, 1000 * values["clock_offset"][robot]))

    print("\ncrates/perception/config/common.toml (was %.3f, %.4f):" % (-AI_SLIDE_DECEL, -AI_ROLL_DECEL))
    print("  sliding_acceleration = %.3f" % -values["slide_decel"])
    print("  rolling_acceleration = %.4f" % -values["roll_decel"])

    for robot in model.kicking_robots:
        coefficients, lowest_speed, highest_speed, worst_error_us = fitted_quadratic(model, values, robot)
        print("\n== %s" % robot)
        print("  kick_speed_to_pulse_width_us, PW = a*v^2 + b*v + c (was %.2f, %.3f, %.2f):" % AI_PW_QUADRATIC)
        print("    %.2f * speed.powf(2.0) + %.3f * speed + %.2f" % tuple(coefficients))
        print("    good from %.1f to %.1f m/s, within %.0f us of the measured curve" % (lowest_speed, highest_speed,
                                                                                      worst_error_us))

        print("  PW for each launch speed at %.0f V:" % HV_REF_V)
        for speed in TABLE_SPEEDS_M_S:
            PW_us = PW_for_speed(model, values, robot, speed)
            print("    %4.1f m/s  %s" % (speed, "%5.0f us" % PW_us if PW_us is not None else "  not measured"))

        if model.fit_HV:
            # how much longer a pulse keeps this robot's median kick at a lower HV (kick-hv-compensation's table)
            robot_PWs = sorted(row["PW_us"] for row in model.passes if row["kicker"] == robot)
            normal_PW = robot_PWs[len(robot_PWs) // 2]
            full_speed = model.launch_speed(values, robot, normal_PW, HV_REF_V)
            print("  HV gain for a %.0f us kick (HV exponent %.2f):" % (normal_PW, values["HV_exponent"][robot]))
            for HV_V in HV_TABLE_V:
                PW_us = PW_for_speed(model, values, robot, full_speed, HV_V)
                print("    %5.0f V  %s" % (HV_V, "x%.2f" % (PW_us / normal_PW) if PW_us else "beyond the longest PW measured"))

        # the AI's view: the speed today's quadratic expects from each PW, and what the ball did (full bank)
        full_bank_rows = [row for row in model.passes if row["kicker"] == robot and row["HV_V"] >= FULL_BANK_MIN_V]
        if full_bank_rows:
            print("  PW: today's quadratic expects -> measured launch speed (full bank):")
            for PW_us in sorted({row["PW_us"] for row in full_bank_rows}):
                measured = [measured_launch_speed(values, row) for row in full_bank_rows if row["PW_us"] == PW_us]
                print("    %5.0f us: %4.2f m/s -> %4.2f m/s (+-%.2f, %d passes)" % (
                    PW_us, AI_speed_for_PW(PW_us), np.mean(measured), np.std(measured), len(measured)))


if __name__ == "__main__":
    fitted_model, fitted_values = fit(read_passes(sys.argv[1]))
    print_report(fitted_model, fitted_values)
