"""
PC check: the fake pair runs the whole schedule, then the fit must find the fake's truth.

    python test_kick_calibration.py
"""

import os
import tempfile

import numpy as np

import kick_calibration_fit as fit_module
from pass_loop import FakeAI, run_passes


# how close the fit must get
PW_TOLERANCE = 0.04             # 4 % of the true PW for a speed
DECEL_TOLERANCE = 0.10          # 10 % on each slow-down
CLOCK_TOLERANCE_S = 0.002
HV_EXPONENT_TOLERANCE = 0.15
CHECK_SPEEDS_M_S = (2.0, 3.0, 4.0, 5.0)


def check(results, name, measured, expected, tolerance):
    """One line per check, kept for the summary."""
    passed = abs(measured - expected) <= tolerance
    results.append(passed)
    print("%s  %-32s %8.4f  (truth %.4f, +-%.4f)" % ("PASS" if passed else "FAIL", name, measured, expected, tolerance))


def main():
    fake = FakeAI()
    log_path = os.path.join(tempfile.mkdtemp(), "passes.csv")
    run_passes(fake, ("A", "B"), log_path)
    model, values = fit_module.fit(fit_module.read_passes(log_path))

    results = []
    check(results, "sliding slow-down", values["slide_decel"], fake.TRUE_SLIDE_DECEL,
          DECEL_TOLERANCE * fake.TRUE_SLIDE_DECEL)
    check(results, "rolling slow-down", values["roll_decel"], fake.TRUE_ROLL_DECEL,
          DECEL_TOLERANCE * fake.TRUE_ROLL_DECEL)
    check(results, "clock offset B", values["clock_offset"]["B"], fake.TRUE_CLOCK_OFFSET_S["B"], CLOCK_TOLERANCE_S)

    for robot in ("A", "B"):
        check(results, "HV exponent %s" % robot, values["HV_exponent"][robot], fake.TRUE_HV_EXPONENT,
              HV_EXPONENT_TOLERANCE)
        for speed in CHECK_SPEEDS_M_S:
            # the true PW for this speed, from the fake's curve
            true_PW = float(np.interp(speed / fake.TRUE_STRENGTH[robot], fake.SHEET_SPEED_M_S, fake.SHEET_PW_US))
            fitted_PW = fit_module.PW_for_speed(model, values, robot, speed)
            check(results, "PW for %.1f m/s, robot %s" % (speed, robot), fitted_PW if fitted_PW else 0.0, true_PW,
                  PW_TOLERANCE * true_PW)

    print("\n%d checks, %d failed" % (len(results), results.count(False)))


if __name__ == "__main__":
    main()
