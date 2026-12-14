# Staged for hardware/kicker.py (after damp_duty), see README.md. Not in the firmware yet.
# The PC check at the bottom stays here, it is not copied to the board.


# /* NEW ========================== */
def kick_PW_for_HV(constants, kick_PW, HV_voltage):
    """kick_PW scaled from KICK_COMP_TABLE, for the HV read at the fire."""
    table = constants.KICK_COMP_TABLE

    # below the first point or above the last, the end gain holds
    if HV_voltage <= table[0][0]:
        gain = table[0][1]
    elif HV_voltage >= table[-1][0]:
        gain = table[-1][1]
    else:
        # find the two points either side, then a straight line between them
        point = 1
        while HV_voltage > table[point][0]:
            point += 1

        low_HV, low_gain = table[point - 1]
        high_HV, high_gain = table[point]
        gain = low_gain + (high_gain - low_gain) * (HV_voltage - low_HV) / (high_HV - low_HV)

    # the GUARD's 5000 us cap still holds after scaling
    return min(int(kick_PW * gain), constants.KICK_MAX_US)
# /* END ========================== */


if __name__ == "__main__":
    # PC check: python kick_pw_for_hv.py
    class Constants:
        KICK_COMP_TABLE = ((100.0, 1.30), (130.0, 1.27), (160.0, 1.15), (190.0, 1.05), (210.0, 1.00))
        KICK_MAX_US = 5000

    constants = Constants()
    checks = [
        (500, 210.0, 500),     # full bank, unchanged
        (500, 215.0, 500),     # above the table, end gain
        (500, 100.0, 650),     # bottom of the table
        (500, 80.0, 650),      # below the table, end gain
        (500, 175.0, 550),     # halfway 160-190: 1.10
        (4500, 100.0, 5000),   # capped at KICK_MAX_US
    ]
    failed = 0
    for kick_PW, HV_voltage, expected in checks:
        fired_PW = kick_PW_for_HV(constants, kick_PW, HV_voltage)
        status = "ok" if fired_PW == expected else "FAIL"
        failed += status == "FAIL"
        print("%-4s PW %4d us at %5.1f V -> %4d us (expected %d)" % (status, kick_PW, HV_voltage, fired_PW, expected))

    print("%d failed" % failed)
