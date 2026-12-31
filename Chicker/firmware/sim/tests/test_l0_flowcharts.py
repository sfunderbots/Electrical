"""Level 0: every state in the code has a box with the same name on Henry's updated charts (flowcharts/*-v2.drawio).

The charts are drawn by hand, so this only checks names, not arrows: if a state is renamed or added in the code but
not on the chart (or the other way round), this test says which one. The arrows themselves are checked against the
review documents by the other test levels.
"""

import html
import os
import re
from sim.harness import make_constants

make_constants()
from state_machines import charge_sm   # noqa: E402
from state_machines.mode_sm import mode_states     # noqa: E402

FLOW_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "flowcharts",
                        "fw-flowcharts", "drawio")

# Code state -> the box text on the chart, where they differ (the chart reuses a box name on several paths).
MODE_BOX = {
    "StartBKBM": "Start BKBM interrupt",
    "WaitForKick": "wait for kick",
    "Locked": "Locked",
    "AutokickEnableCharging": "Enable Charging",
    "DampEnableCharging": "Enable Charging",
    "DampChargeHold": "Charge Hold",
    "DampWait": "Wait",
    "DampStopPWM": "Stop PWM",
    "SetChargeMode": "de-arm kick stop PWM",
    "SetAutokickMode": "message handling according to #7",
    "SetDampMode": "message handling according to #7",
    "RenewKick": "Renew kick timeout with new PW",
    "KickTimedOut": "De-arm kick",
    "RechargeForKick": "Enable Charging",
    "RenewDamp": "Renew Damp start variable",
    "ArmKickInDamp": "Arm Kick",
    "DampDone": "de-arm kick stop PWM",
    "HeartbeatLost": "Disable Charging, discharge",
}
CHARGE_BOX = {
    "Startup": "Startup (reset vars)",
    "ChargedTo50V": "Charged to ~50V",
    "Disabled": "Disabled",
    "FaultOvervoltage": "Disabled",
    "FaultUVLOThermal": "Charging Disabled, UVLO/thermal",
    "FaultTooSlow": "Charging Disabled. Too slow to charge",
    "SafeChargeTestDone": "Charging Disabled. Too slow to charge",
}


def _norm(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _box_texts(fname):
    xml = open(os.path.join(FLOW_DIR, fname), encoding="utf-8").read()
    texts = []
    for m in re.finditer(r'<mxCell ([^>]*?)/?>', xml):
        attrs = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
        # the text on an arrow is not a box
        is_arrow_label = attrs.get("style", "").startswith("edgeLabel")
        if attrs.get("vertex") == "1" and attrs.get("value") and not is_arrow_label:
            raw = html.unescape(html.unescape(attrs["value"]))
            texts.append(_norm(re.sub(r"<[^>]+>", " ", raw)))
    return texts


def _check(fname, names, box_for):
    texts = _box_texts(fname)
    missing = []
    for name in names:
        want = _norm(box_for.get(name, name))
        if not any(t == want or t.startswith(want) for t in texts):
            missing.append("%s (chart box '%s')" % (name, box_for.get(name, name)))
    assert not missing, "%s has no box for: %s" % (fname, ", ".join(missing))


def test_every_charge_state_is_on_the_charge_chart():
    _check("chicker-charge-state-machine-v2.drawio", charge_sm.NAMES, CHARGE_BOX)


def test_every_mode_state_is_on_the_mode_chart():
    _check("chicker-mode-control-state-machine-v2.drawio", mode_states.NAMES, MODE_BOX)


# Every box on the charts -> the states that do it, one per box with that name.
# A box that is not listed, or listed with a state that does not exist, fails the test.
MODE_CHART = {
    "Wait for Bat": ["WaitForBat"],
    "Start BKBM interrupt": ["StartBKBM"],
    "Locked. stops PWM / de-arm kick and Message pi4 to substitute": ["Locked"],
    "Shell Off": ["ShellOff"],
    "Set Idle Mode (chg inhibited, discharging)": ["SetIdleMode"],
    "Wait for Message": ["WaitForMessage"],
    "Enable Charging": ["EnableCharging", "AutokickEnableCharging", "DampEnableCharging", "RechargeForKick"],
    "Disable Charging, discharge": ["HeartbeatLost"],
    "De-arm kick and stop PWM": ["HeartbeatLost"],
    "de-arm kick stop PWM": ["SetChargeMode", "SetIdleMode"],
    "Arm Kick": ["ArmKick", "ArmKickInDamp"],
    "wait for kick": ["WaitForKick"],
    "De-arm kick": ["KickTimedOut"],
    "Renew kick timeout with new PW": ["RenewKick"],
    "Charge Hold": ["ChargeHold", "DampChargeHold", "ChargeHold"],
    "Kick with PW Assigned": ["KickWithPWAssigned", "KickWithPWAssigned"],
    "Initial Kick": ["InitialKick"],
    "Start Damping PWM": ["StartDampingPWM"],
    "Wait": ["DampWait"],
    "HV Adjustment": ["HVAdjustment"],
    "Set Duty": ["SetDuty"],
    "Stop PWM": ["DampStopPWM"],
    "Renew Damp start variable": ["RenewDamp"],
    "set mode back to MODE_DAMP, (for renew)": ["ArmKickInDamp"],
}
CHARGE_CHART = {
    "Wait for Bat": ["WaitForBat"],
    "Startup (reset vars)": ["Startup"],
    "New Charge from Bat": ["NewChargeFromBat"],
    "Charge Toggle Reset from Bat": ["ChargeToggleResetFromBat"],
    "Inhibited": ["Inhibited"],
    "Not Charging": ["NotCharging"],
    "New Charge": ["NewCharge"],
    "Charge Toggle Reset": ["ChargeToggleReset"],
    "Charge Toggle Wait": ["ChargeToggleWait"],
    "Charge Started": ["ChargeStarted"],
    "Charged to ~50V": ["ChargedTo50V"],
    "Assuming Charged": ["AssumingCharged"],
    "Charge Toggle": ["ChargeToggle"],
    "Charging Disabled, UVLO/thermal": ["FaultUVLOThermal"],
    "Charging Disabled. Too slow to charge": ["FaultTooSlow"],
    "Disabled, set chg_disable_chip_level = 1": ["Disabled"],
}
# Not states: conditions, titles, and the break-beam boxes (loop.py's interrupt does those)
NOT_A_STATE = ("ANY STATE", "GUARD", "time since last chg", "PW >=", "PW <=", "chg_ok", "chg_stop_mode_ctrl -",
               "Chicker", "Command Received", "message handling", "Breakbeam", "Interrupt", "LED", "Assign Kick")


def _check_every_box_is_in_the_code(fname, names, chart):
    states_for_box = {_norm(box): states for box, states in chart.items()}
    not_a_state = tuple(_norm(text) for text in NOT_A_STATE)
    box_count = {}
    for text in _box_texts(fname):
        if text and not text.startswith(not_a_state):
            box_count[text] = box_count.get(text, 0) + 1

    problems = []
    for text, count in box_count.items():
        states = states_for_box.get(text, [])
        missing = [state for state in states if state not in names]
        if len(states) != count or missing:
            problems.append("%s: %d on the chart, states %s, not in the code %s" % (text, count, states, missing))
    assert not problems, "%s: %s" % (fname, "; ".join(problems))


def test_every_box_on_the_charge_chart_is_in_the_code():
    _check_every_box_is_in_the_code("chicker-charge-state-machine-v2.drawio", charge_sm.NAMES, CHARGE_CHART)


def test_every_box_on_the_mode_chart_is_in_the_code():
    _check_every_box_is_in_the_code("chicker-mode-control-state-machine-v2.drawio", mode_states.NAMES, MODE_CHART)
