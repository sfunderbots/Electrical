"""
Automated kick calibration: two robots pass back and forth through the AI, every pass logged.

    python pass_loop.py --fake passes.csv     a simulated pair, no robots: tries the whole pipeline
    python pass_loop.py passes.csv            the real robots, once RealAI is wired to the AI

The receiver does not damp: its plunger stays back, so its beam times the ball's arrival. The ball bounces
off, the receiver fetches it and kicks the next pass back. Each pass fires a PW from the sweep, and logs the PW
really fired (EV_KICK_FIRED a) and the speed the AI's current map expects from it, so the fit can compare them.
Then: python kick_calibration_fit.py passes.csv
"""

import csv
import math
import random
import sys

import numpy as np

from kick_calibration_fit import AI_speed_for_PW, BALL_ARRIVE_OFFSET_M, BALL_START_OFFSET_M, ball_arrival_time


# ---- what to run
# PWs, not speeds: today's map may never ask for some PWs, and the curve needs all of them
PW_SWEEP_US = (600, 800, 1100, 1600, 2200, 2800, 3500)
DISTANCES_M = (0.75, 1.5, 2.25, 3.0)          # different distances separate the ball's slow-down from the kick
REPEATS = 3
SCHEDULE_SEED = 1

# ---- where (field metres), robots on a line through this spot
FIELD_SPOT_X, FIELD_SPOT_Y = 0.0, 0.0

# ---- timeouts
KICK_EVENT_TIMEOUT_S = 2.5     # the AUTOKICK's 2 s arm time, and a margin
ARRIVAL_TIMEOUT_S = 4.0        # a slow ball over 3 m, or a miss
CLOCK_MARGIN_S = 0.05          # the receiver's clock may run a little behind the kicker's

LOG_COLUMNS = ("pass_id", "kicker", "receiver", "receive_mode", "map_speed", "PW_us", "HV_V",
               "kicker_x", "kicker_y", "kicker_heading", "receiver_x", "receiver_y", "receiver_heading",
               "t_kick_s", "t_arrive_s")


# ==================================================================== the AI (to wire up)
class RealAI:
    """
    The team's AI and the robots' Pis. Every Pi logs its chicker's CAN frames with its own timestamp
    (clock synced with chrony), so the methods below look things up in that log rather than racing it.
    """
    def move_to(self, robot, x, y, heading):
        """Drive there and stop. Returns once settled."""
        raise NotImplementedError("wire to the AI")

    def fetch_ball(self, robot, face_x, face_y):
        """Get the ball into the kicker (beam broken), facing the point. Returns once done."""
        raise NotImplementedError("wire to the AI")

    def pose(self, robot):
        """(x, y, heading) from vision, averaged while the robot stands still."""
        raise NotImplementedError("wire to the AI")

    def ball_in_beam(self, robot):
        """The beam flag from this robot's latest STATUS."""
        raise NotImplementedError("wire to the AI")

    def speed_for_PW(self, robot, PW_us):
        """The speed the AI's current map expects from this PW."""
        raise NotImplementedError("wire to the AI")

    def autokick(self, robot, PW_us):
        """Send AUTOKICK with this PW. The ball is already in the beam, so it fires straight away."""
        raise NotImplementedError("wire to the AI")

    def kick_fired_after(self, robot, after_s, timeout_s):
        """(Pi time, PW, HV) of the first EV_KICK_FIRED after after_s, or None."""
        raise NotImplementedError("wire to the AI")

    def beam_broken_after(self, robot, after_s, timeout_s):
        """Pi time of the first STATUS beam flag 0 -> 1 after after_s, or None."""
        raise NotImplementedError("wire to the AI")

    def now(self, robot):
        """This robot's Pi clock."""
        raise NotImplementedError("wire to the AI")


# ==================================================================== a simulated pair, to try the pipeline
class FakeAI:
    """Two robots with known kicks, ball and clocks, so the fit can be checked against the truth."""
    TRUE_SLIDE_DECEL = 2.4                          # a little off the AI's 2.646 / 0.3022, the fit must find it
    TRUE_ROLL_DECEL = 0.33
    TRUE_CLOCK_OFFSET_S = {"A": 0.0, "B": 0.012}
    # PW -> speed from THE-BOTS-LOCAL/TDP Stuff/test kick speed robocup.xlsx (averages), B's kicker 10 % weaker
    SHEET_PW_US = (552, 824, 1096, 1640, 2184, 3272, 3544, 4992)
    SHEET_SPEED_M_S = (0.45, 1.38, 2.30, 3.80, 4.93, 6.87, 7.28, 8.20)
    TRUE_STRENGTH = {"A": 1.0, "B": 0.9}
    TRUE_HV_EXPONENT = 1.6
    POSE_NOISE_M = 0.003
    MISS_CHANCE = 0.05

    def __init__(self, seed=7):
        self.random = random.Random(seed)
        self.clock_s = 100.0
        self.poses = {"A": (-1.0, 0.0, 0.0), "B": (1.0, 0.0, math.pi)}
        self.ball_with = "A"
        self.events = []

    def true_launch_speed(self, robot, PW_us, HV_V):
        """The kick the fit should find: the spreadsheet's curve, scaled per robot and for HV."""
        speed_at_full = self.TRUE_STRENGTH[robot] * float(np.interp(PW_us, self.SHEET_PW_US, self.SHEET_SPEED_M_S))
        return speed_at_full * (HV_V / 210.0) ** self.TRUE_HV_EXPONENT

    def move_to(self, robot, x, y, heading):
        self.poses[robot] = (x, y, heading)
        self.clock_s += 3.0

    def fetch_ball(self, robot, face_x, face_y):
        self.ball_with = robot
        self.clock_s += 4.0

    def pose(self, robot):
        x, y, heading = self.poses[robot]
        return (x + self.random.gauss(0, self.POSE_NOISE_M), y + self.random.gauss(0, self.POSE_NOISE_M), heading)

    def ball_in_beam(self, robot):
        return self.ball_with == robot

    def speed_for_PW(self, robot, PW_us):
        # today's quadratic, inverted
        return AI_speed_for_PW(PW_us)

    def autokick(self, robot, PW_us):
        receiver = "B" if robot == "A" else "A"

        # mostly a full bank, sometimes after a damp drained it
        HV_V = self.random.uniform(206.0, 210.0) if self.random.random() < 0.75 else self.random.uniform(110.0, 200.0)
        fired_PW = min(PW_us, 5000.0)

        # the true distance, from the true poses
        kicker_x, kicker_y, kicker_heading = self.poses[robot]
        receiver_x, receiver_y, receiver_heading = self.poses[receiver]
        distance = math.hypot(receiver_x + BALL_ARRIVE_OFFSET_M * math.cos(receiver_heading)
                              - kicker_x - BALL_START_OFFSET_M * math.cos(kicker_heading),
                              receiver_y + BALL_ARRIVE_OFFSET_M * math.sin(receiver_heading)
                              - kicker_y - BALL_START_OFFSET_M * math.sin(kicker_heading))
        flight_time = ball_arrival_time(distance, self.true_launch_speed(robot, fired_PW, HV_V),
                                        self.TRUE_SLIDE_DECEL, self.TRUE_ROLL_DECEL)

        # each Pi stamps on its own clock: a pass of the loop for the event, up to the 5 ms STATUS gap for the beam
        kick_true_s = self.clock_s
        self.events.append((robot, "kick", kick_true_s + self.random.uniform(0.0005, 0.0025)
                            + self.TRUE_CLOCK_OFFSET_S[robot], fired_PW, HV_V))
        arrived = not math.isinf(flight_time) and self.random.random() > self.MISS_CHANCE
        if arrived:
            self.events.append((receiver, "beam", kick_true_s + flight_time + self.random.uniform(0.0005, 0.006)
                                + self.TRUE_CLOCK_OFFSET_S[receiver], None, None))

        self.ball_with = None
        self.clock_s += 6.0

    def kick_fired_after(self, robot, after_s, timeout_s):
        found = None
        for event_robot, kind, time_s, PW_us, HV_V in self.events:
            if found is None and event_robot == robot and kind == "kick" and after_s < time_s <= after_s + timeout_s:
                found = (time_s, PW_us, HV_V)

        return found

    def beam_broken_after(self, robot, after_s, timeout_s):
        found = None
        for event_robot, kind, time_s, _, _ in self.events:
            if found is None and event_robot == robot and kind == "beam" and after_s < time_s <= after_s + timeout_s:
                found = time_s

        return found

    def now(self, robot):
        return self.clock_s + self.TRUE_CLOCK_OFFSET_S[robot]


# ==================================================================== the loop
def make_schedule():
    """Every PW at every distance, REPEATS times, shuffled so drift doesn't line up with a setting."""
    schedule = [(PW_us, distance) for PW_us in PW_SWEEP_US for distance in DISTANCES_M for _ in range(REPEATS)]
    random.Random(SCHEDULE_SEED).shuffle(schedule)
    return schedule


def place_robots(ai, kicker, receiver, distance, kicker_on_left):
    """Robots face each other on a line through FIELD_SPOT, the ball's path distance long."""
    half_gap = distance / 2.0
    left_x = FIELD_SPOT_X - half_gap - (BALL_START_OFFSET_M if kicker_on_left else BALL_ARRIVE_OFFSET_M)
    right_x = FIELD_SPOT_X + half_gap + (BALL_ARRIVE_OFFSET_M if kicker_on_left else BALL_START_OFFSET_M)
    left_robot, right_robot = (kicker, receiver) if kicker_on_left else (receiver, kicker)

    ai.move_to(left_robot, left_x, FIELD_SPOT_Y, 0.0)
    ai.move_to(right_robot, right_x, FIELD_SPOT_Y, math.pi)


def run_one_pass(ai, pass_id, kicker, receiver, PW_us, distance, kicker_on_left):
    """Place, kick, time the arrival. Returns the log row (no arrival time on a miss), or None if not kicked."""
    place_robots(ai, kicker, receiver, distance, kicker_on_left)
    receiver_x, receiver_y, _ = ai.pose(receiver)
    ai.fetch_ball(kicker, receiver_x, receiver_y)

    # ball in the kicker, receiver's beam clear, or the timing means nothing
    row = None
    if ai.ball_in_beam(kicker) and not ai.ball_in_beam(receiver):
        kicker_pose = ai.pose(kicker)
        receiver_pose = ai.pose(receiver)
        asked_at_s = ai.now(kicker)
        ai.autokick(kicker, PW_us)
        kick = ai.kick_fired_after(kicker, asked_at_s, KICK_EVENT_TIMEOUT_S)
        if kick is not None:
            t_kick_s, fired_PW, HV_V = kick
            t_arrive_s = ai.beam_broken_after(receiver, t_kick_s - CLOCK_MARGIN_S, ARRIVAL_TIMEOUT_S)
            row = {"pass_id": pass_id, "kicker": kicker, "receiver": receiver, "receive_mode": "beam",
                   "map_speed": ai.speed_for_PW(kicker, fired_PW), "PW_us": fired_PW, "HV_V": HV_V,
                   "kicker_x": kicker_pose[0], "kicker_y": kicker_pose[1], "kicker_heading": kicker_pose[2],
                   "receiver_x": receiver_pose[0], "receiver_y": receiver_pose[1],
                   "receiver_heading": receiver_pose[2], "t_kick_s": t_kick_s,
                   "t_arrive_s": t_arrive_s if t_arrive_s is not None else ""}

    return row


def run_passes(ai, robots, log_path):
    """The whole schedule, roles swapping every pass, each row written as soon as it's known."""
    first_robot, second_robot = robots
    kicked, arrived = 0, 0
    with open(log_path, "w", newline="") as log_file:
        log = csv.DictWriter(log_file, fieldnames=LOG_COLUMNS)
        log.writeheader()
        for pass_id, (PW_us, distance) in enumerate(make_schedule()):
            # the receiver of the last pass has the ball now
            kicker_on_left = pass_id % 2 == 0
            kicker, receiver = (first_robot, second_robot) if kicker_on_left else (second_robot, first_robot)
            row = run_one_pass(ai, pass_id, kicker, receiver, PW_us, distance, kicker_on_left)
            if row is not None:
                log.writerow(row)
                log_file.flush()
                kicked += 1
                arrived += row["t_arrive_s"] != ""

    print("%d passes kicked, %d arrived, log in %s" % (kicked, arrived, log_path))


if __name__ == "__main__":
    use_fake = "--fake" in sys.argv
    output_path = [argument for argument in sys.argv[1:] if not argument.startswith("--")][0]
    run_passes(FakeAI() if use_fake else RealAI(), ("A", "B"), output_path)
