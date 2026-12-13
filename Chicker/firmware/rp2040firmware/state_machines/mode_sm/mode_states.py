# The mode machine's states, its inputs, and what it can ask the kicker to do. Only names and numbers.
#
# /* ===== NEW STATES =====
#    Each box below was already on the chart, but the code used to do it on the arrow.
#    Now every box is done by a state, so the state alone decides the outputs.
#    These states do their job once on entry, then move on in the next loop pass.
#    In all four files, new or changed code sits between "/* NEW ===" or "/* CHANGED: ... */" and "/* END ===".
#
#    State                  Box on the chart               Comes from                         Goes to
#    Heartbeat Lost         Disable Charging, discharge    ANY STATE, heartbeat stops         Start BKBM interrupt
#    Shell Off              Shell Off                      ANY STATE, shell comes off         Start BKBM interrupt
#    Set Idle Mode          Set Idle Mode                  MODE_IDLE, or first heartbeat      Wait for Message
#    Set Charge Mode        de-arm kick / stop PWM         MODE_CHG                           Enable Charging
#    Enable Charging        Enable Charging                Set Charge Mode, kick or damp end  Wait for Message
#    Set Autokick Mode      (message handling, element 7)  MODE_AUTOKICK                      AUTOKICK Enable Charging
#    Arm Kick               Arm Kick                       Autokick Enable Charging           wait for kick
#    Renew Kick             Renew kick timeout with new PW MODE_AUTOKICK while armed          wait for kick
#    Kick Timed Out         De-arm kick                    wait for kick, no ball             Wait for Message
#    Kick with PW Assigned  Kick with PW Assigned          Charge Hold, or damp Wait          Enable Charging
#    Set Damp Mode          (message handling, element 7)  MODE_DAMP                          Damp Enable Charging
#    Start Damping PWM      Start Damping PWM              Initial Kick                       damp Wait
#    HV Adjustment          HV Adjustment                  damp Wait, every 25 ms             Set Duty
#    Set Duty               Set Duty                       HV Adjustment                      damp Wait
#    Renew Damp             Renew Damp start variable      MODE_DAMP while the PWM runs       damp Wait
#    Arm Kick in Damp       Arm Kick (in the damp part)    MODE_AUTOKICK while the PWM runs   damp Wait
#    Damp Done              de-arm kick / stop PWM         damp Wait, timeout                 Enable Charging
#    Recharge for Kick      Enable Charging (after Stop PWM) Stop PWM, bank too low to kick     wait for kick
# ===== END ===== */

from micropython import const

# ---------------------------------------------------------------------------------------- states
WAIT_FOR_BAT = const(0)               # "Wait for Bat"
START_BKBM = const(1)                 # "Start BKBM interrupt": waits for the first heartbeat
WAIT_FOR_MESSAGE = const(2)           # "Wait for Message" (idle or charging, nothing armed)
LOCKED = const(3)                     # "Locked. Message pi4 to substitute" (end state)
AUTOKICK_ENABLE_CHARGING = const(4)   # AUTOKICK "Enable Charging": waits for "last kick >= 500ms"
WAIT_FOR_KICK = const(5)              # "wait for kick" (after the "Arm Kick" action): waits for
                                      # "HV >= 100V && kick assigned", or the 2 s arm timeout
CHARGE_HOLD = const(6)                # "Charge Hold" -> GUARD -> "Kick with PW Assigned"
DAMP_ENABLE_CHARGING = const(7)       # DAMP "Enable Charging": waits for "last kick >= 500ms && HV >= 180"
DAMP_CHARGE_HOLD = const(8)           # DAMP "Charge Hold": waits for done == 0
INITIAL_KICK = const(9)               # "Initial Kick", then "wait for 5 x PW = 4ms"
DAMP_WAIT = const(10)                 # damp loop "Wait" (with HV Adjustment / Set Duty every 25 ms)
DAMP_STOP_PWM = const(11)             # low-bank kick: "Stop PWM", then "wait 50ms"

# /* NEW: one state per chart box, see the table at the top
#    Numbered after the old ones, so the state numbers the Pi already knows stay the same. */
SET_IDLE_MODE = const(12)
SET_CHARGE_MODE = const(13)
SET_AUTOKICK_MODE = const(14)
SET_DAMP_MODE = const(15)
ENABLE_CHARGING = const(16)
ARM_KICK = const(17)
RENEW_KICK = const(18)
KICK_TIMED_OUT = const(19)
KICK_WITH_PW_ASSIGNED = const(20)
RECHARGE_FOR_KICK = const(21)
START_DAMPING_PWM = const(22)
RENEW_DAMP = const(23)
ARM_KICK_IN_DAMP = const(24)
DAMP_DONE = const(25)
HEARTBEAT_LOST = const(26)
HV_ADJUSTMENT = const(27)
SET_DUTY = const(28)
SHELL_OFF = const(29)
# /* END ========================== */

NAMES = ("WaitForBat", "StartBKBM", "WaitForMessage", "Locked", "AutokickEnableCharging", "WaitForKick",
         "ChargeHold", "DampEnableCharging", "DampChargeHold", "InitialKick", "DampWait", "DampStopPWM",
         # /* NEW: same order as the numbers above */
         "SetIdleMode", "SetChargeMode", "SetAutokickMode", "SetDampMode", "EnableCharging",
         "ArmKick", "RenewKick", "KickTimedOut", "KickWithPWAssigned", "RechargeForKick",
         "StartDampingPWM", "RenewDamp", "ArmKickInDamp", "DampDone", "HeartbeatLost",
         "HVAdjustment", "SetDuty", "ShellOff")
         # /* END ========================== */

# /* NEW: an AUTOKICK in one of these renews the kick if it is armed (element 23) */
ON_KICK_PATH = (ARM_KICK, WAIT_FOR_KICK, RENEW_KICK, RECHARGE_FOR_KICK, CHARGE_HOLD)
# /* END ========================== */

# States where commands are not acted on (mode element 7: before the board is ready, and Locked)
NOT_ACCEPTING_COMMANDS = (WAIT_FOR_BAT, START_BKBM, LOCKED, HEARTBEAT_LOST, SHELL_OFF)

# Kicker actions handed to app.py (run right after update_state())
ACT_ABORT = const(1)              # (ACT_ABORT,)                 pin low now, even mid-pulse (battery lost)
ACT_STOP_PWM = const(2)           # (ACT_STOP_PWM,)              stop a damping hold; a single kick pulse finishes
ACT_FIRE = const(3)               # (ACT_FIRE, width_us)
ACT_FIRE_REPLACING_PWM = const(4) # (ACT_FIRE_REPLACING_PWM, width_us)   kick out of a damping hold
ACT_PWM_START = const(5)          # (ACT_PWM_START, freq_hz, duty_pct, duration_us)
ACT_PWM_RENEW = const(6)          # (ACT_PWM_RENEW, duration_us)
ACT_PWM_DUTY = const(7)           # (ACT_PWM_DUTY, duty_pct)


class ModeInputs:
    """Everything the mode machine reads, filled by app.py every loop pass."""
    # /* CHANGED: removed charge_pin_low, kicker_idle: done and the timers guard */
    __slots__ = ("chg_ok", "chg_disable_chip_level", "heartbeat_ok", "shell_off", "command", "HV_voltage",
                 "done_state", "pwm_running", "now_us")
    # /* END ========================== */

    def __init__(self):
        self.chg_ok = 0                  # 1 = battery present
        self.chg_disable_chip_level = 0  # 1 = the charge machine is Disabled
        self.heartbeat_ok = False        # a frame from the Pi within HEARTBEAT_TIMEOUT_MS
        self.shell_off = 0               # 1 = the shell is off (always 0 while the check is off)
        self.command = None              # the next good command (protocol.Command), or None
        self.HV_voltage = 0.0            # bank voltage (V)
        self.done_state = 0              # LT3750 DONE pin, 0 = the charger is not running
        # /* CHANGED: removed charge_pin_low, kicker_idle: done and the timers guard */
        self.pwm_running = False         # "PWM running": a damping hold is on (kicker driver)
        # /* END ========================== */
        self.now_us = 0                  # ticks_us at the start of this pass (the 4 ms wait)
