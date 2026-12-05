# Mode control state machine: what the board is doing for the robot (idle, charging, auto-kick, damping).
#
# Source: Henry's chart flowcharts/chicker-mode-control-state-machine-v2.drawio, agreed element by element in
# docs/MODE-STATE-MACHINE-REVIEW.md ("element N" / note names below point there). State names are the chart's.
#
# How to read this file
#   step() is the lab-style switch (state), checked in this order every pass:
#     _any_state_rules()    the ANY STATE boxes (Locked, battery lost, heartbeat lost)
#     _command_received()   "Command Received": a good command, from any ready state
#     _state_arrows()       one branch per chart state, arrows checked top to bottom
#   The first true arrow wins. Its actions (the chart's boxes such as "Enable Charging" or
#   "de-arm kick / stop PWM") run right before the move.
#   TRANSITIONS lists every arrow; _go() refuses a move that is not in it.
#
# Authorship (coupled review): this machine only WRITES its own outputs
#   chg_stop_mode_ctrl   1 = charge machine stops charging AND dumps the caps
#   chg_hold_mode_ctrl   1 = charge machine stops charging, keeps the caps charged (a veto: never starts it)
#   actions              requests for the kicker driver (fire, start / renew / stop PWM, set duty)
#   events               messages for the Pi
# and only READS the charge machine through chg_disable_chip_level. It never touches a pin.
#
# Commands: app.py decodes CAN frames and hands this machine ONE good command per loop pass, in the order they
# arrived (ModeInputs.command). Bad frames and heartbeats never reach the state machine (mode element 7).

from micropython import const
import utime
from comms import protocol as P
from hardware.kicker import damp_duty
from state_machines.sm_base import StateMachine, ANY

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

NAMES = ("WaitForBat", "StartBKBM", "WaitForMessage", "Locked", "AutokickEnableCharging", "WaitForKick",
         "ChargeHold", "DampEnableCharging", "DampChargeHold", "InitialKick", "DampWait", "DampStopPWM")

# States where commands are not acted on (mode element 7: before the board is ready, and Locked)
NOT_ACCEPTING_COMMANDS = (WAIT_FOR_BAT, START_BKBM, LOCKED)

# Kicker actions handed to app.py (executed right after step())
ACT_ABORT = const(1)              # (ACT_ABORT,)                 pin low now, even mid-pulse (battery lost)
ACT_STOP_PWM = const(2)           # (ACT_STOP_PWM,)              stop a damping hold; a single kick pulse finishes
ACT_FIRE = const(3)               # (ACT_FIRE, width_us)
ACT_FIRE_REPLACING_PWM = const(4) # (ACT_FIRE_REPLACING_PWM, width_us)   kick out of a damping hold
ACT_PWM_START = const(5)          # (ACT_PWM_START, freq_hz, duty_pct, duration_us)
ACT_PWM_RENEW = const(6)          # (ACT_PWM_RENEW, duration_us)
ACT_PWM_DUTY = const(7)           # (ACT_PWM_DUTY, duty_pct)

# ---------------------------------------------------------------------------------------- arrows
# Every arrow on the chart: (from, to, why, chart label). ANY = from any state the rule applies to.
# The code that takes them is in _any_state_rules(), _command_received() and _state_arrows() below.
TRANSITIONS = (
    # ---- ANY STATE rules, in priority order ------------------------------------------------------------
    (ANY, LOCKED, "charge_disabled", "chg_disable_chip_level == 1"),
    (ANY, WAIT_FOR_BAT, "battery_lost", "chg_ok == 0"),
    (ANY, START_BKBM, "heartbeat_lost", "heartbeat == stops"),

    # ---- a good command arrived (element 7): de-arm kick -> Command Received -> one of these ---------------
    (ANY, WAIT_FOR_MESSAGE, "cmd_idle", "mode == MODE_IDLE"),
    (ANY, WAIT_FOR_MESSAGE, "cmd_chg", "mode == MODE_CHG"),
    (ANY, DAMP_WAIT, "cmd_autokick_in_damp", "mode == MODE_AUTOKICK && PWM running"),
    (ANY, WAIT_FOR_KICK, "cmd_autokick_renew", "mode == MODE_AUTOKICK && PWM not running && kick armed"),
    (ANY, AUTOKICK_ENABLE_CHARGING, "cmd_autokick", "mode == MODE_AUTOKICK && PWM not running && kick not armed"),
    (ANY, DAMP_WAIT, "cmd_damp_renew", "mode == MODE_DAMP && PWM running"),
    (ANY, DAMP_ENABLE_CHARGING, "cmd_damp", "mode == MODE_DAMP && PWM not running"),

    # ---- start-up (elements 2, 3, 6) ----------------------------------------------------------------------
    (WAIT_FOR_BAT, START_BKBM, "battery_ok", "chg_ok == 1"),
    (START_BKBM, WAIT_FOR_MESSAGE, "heartbeat_ok", "heartbeat == OK"),

    # ---- AUTOKICK (elements 9-12, 21) ---------------------------------------------------------------------
    (AUTOKICK_ENABLE_CHARGING, WAIT_FOR_KICK, "arm", "last kick >= KICK_MIN_INTERVAL_MS"),
    (WAIT_FOR_KICK, CHARGE_HOLD, "kick_assigned", "HV >= 100V && kick assigned"),
    (WAIT_FOR_KICK, WAIT_FOR_MESSAGE, "arm_expired", "time since AUTOKICK >= 2s && no ball"),
    (CHARGE_HOLD, WAIT_FOR_MESSAGE, "kicked", "done == 0, GUARD: PW >= 100 us && PW <= 5000 us -> Kick with PW Assigned"),

    # ---- DAMP (elements 14-16, 19, 20) --------------------------------------------------------------------
    (DAMP_ENABLE_CHARGING, DAMP_CHARGE_HOLD, "damp_ready", "last kick >= KICK_MIN_INTERVAL_MS && HV >= 180"),
    (DAMP_CHARGE_HOLD, INITIAL_KICK, "initial_kick", "done == 0"),
    (INITIAL_KICK, DAMP_WAIT, "start_pwm", "wait for 5 x PW = 4ms -> Start Damping PWM"),
    (DAMP_WAIT, WAIT_FOR_MESSAGE, "damp_kicked", "HV >= 100V && kick assigned -> GUARD"),
    (DAMP_WAIT, DAMP_STOP_PWM, "damp_kick_bank_low", "HV < 100V && kick assigned"),
    (DAMP_WAIT, WAIT_FOR_MESSAGE, "damp_done", "time since last DAMP >= timeout || max hold"),
    (DAMP_STOP_PWM, WAIT_FOR_KICK, "recharge_for_kick", "wait 50ms -> Enable Charging"),
)


class ModeInputs:
    """Read-only snapshot app.py fills every loop pass."""
    __slots__ = ("chg_ok", "chg_disable_chip_level", "heartbeat_ok", "command", "hv", "done",
                 "charge_pin_low", "pwm_running", "kicker_idle", "now_us")

    def __init__(self):
        self.chg_ok = 0                  # 1 = battery present
        self.chg_disable_chip_level = 0  # 1 = the charge machine is Disabled
        self.heartbeat_ok = False        # a frame from the Pi within HEARTBEAT_TIMEOUT_MS
        self.command = None              # the next good command (protocol.Command), or None
        self.hv = 0.0                    # bank voltage, V
        self.done = 0                    # LT3750 DONE pin: 0 = the charger is not running
        self.charge_pin_low = False      # the CHARGE pin is low right now (power stage)
        self.pwm_running = False         # "PWM running": a damping hold is on (kicker driver)
        self.kicker_idle = True          # nothing queued or running on the kick PIO
        self.now_us = 0                  # ticks_us at the start of this pass (the 4 ms wait)


class ModeSM(StateMachine):
    def __init__(self, cfg, now_ms):
        self.cfg = cfg
        StateMachine.__init__(self, NAMES, TRANSITIONS, WAIT_FOR_BAT, now_ms)
        # ---- outputs read by app.py
        self.chg_stop_mode_ctrl = 1      # boot: no charging, caps dumped
        self.chg_hold_mode_ctrl = 0
        self.actions = []
        self.events = []
        # ---- the chart's variables
        self.mode = P.MODE_IDLE          # last commanded mode ("mode == MODE_..." on the chart)
        self.armed = 0                   # "armed": the break-beam may assign a kick
        self.kick_assigned = 0           # "kick assigned": set by the break-beam mini machine, latched
        self.kick_width_us = 0           # "PW" of the armed kick
        # ---- kick spacing (KICK_MIN_INTERVAL_MS counts from the last pulse, Initial Kick included)
        self._t_last_kick = None
        # ---- arm timeout (KICK_ARM_TIMEOUT_MS counts from the AUTOKICK command)
        self._t_autokick = now_ms
        # ---- damp parameters (from the DAMP command) and timers
        self._damp_freq_hz = cfg.DAMP_FREQ_DEFAULT
        self._damp_duty_pct = cfg.DAMP_DUTY_DEFAULT
        self._damp_timeout_ms = cfg.DAMP_HOLD_MS_DEFAULT
        self._damp_initial_kick_us = cfg.DAMP_INITIAL_KICK_US
        self._t_initial_kick_ms = now_ms     # for "max hold"
        self._t_initial_kick_us = 0          # for the 4 ms wait
        self._t_last_damp = now_ms           # "time since last DAMP" (renew restarts it)
        self._t_last_adjust = now_ms         # "time since last HV adjustment"
        self._damp_v_start = 0.0
        self.duty_now = 0.0                  # current damping duty, for telemetry

    # ==================================================================== called by app.py
    def step(self, now, i):
        """One loop pass. Follows up to 3 arrows (pass-through boxes cost no extra pass)."""
        for _ in range(3):
            if self.state == DAMP_WAIT:
                self._hv_adjustment(now, i)
            moved = (self._any_state_rules(now, i) or self._command_received(now, i)
                     or self._state_arrows(now, i))
            if not moved:
                break

    def accepts_commands(self):
        return self.state not in NOT_ACCEPTING_COMMANDS

    def update_breakbeam(self, beam_on):
        """Breakbeam Mini State Machine (element 13): ball in the beam while armed -> Assign Kick.
        "kick assigned" stays latched until the kick is de-armed (note KCK-2)."""
        if beam_on and self.armed and (self.mode == P.MODE_AUTOKICK or self.mode == P.MODE_DAMP):
            self.kick_assigned = 1

    def idle_like(self):
        """True when nothing may fire: before Idle, Locked, or idle / charging with nothing armed."""
        return self.state in NOT_ACCEPTING_COMMANDS or (self.state == WAIT_FOR_MESSAGE and not self.armed)

    # ==================================================================== ANY STATE rules
    def _any_state_rules(self, now, i):
        """ANY STATE boxes, checked first so they beat every other arrow."""
        s = self.state
        if s == LOCKED:
            return False                                # end state, no arrows out

        # element 5: the charge machine disabled itself, Locked beats everything
        if i.chg_disable_chip_level == 1:
            # Stop the kicker side too (state x event matrix: a running damp kept going).
            # No charge flags, the charge machine already stopped and dumped.
            # The Pi gets the reason from the charge machine's FAULT event.
            self.actions.append((ACT_ABORT,))
            self._de_arm_kick()
            return self._go(LOCKED, "charge_disabled", now, i)

        # element 1: battery gone, abort everything, even a kick in flight
        if i.chg_ok == 0 and s != WAIT_FOR_BAT:
            self.actions.append((ACT_ABORT,))
            self._de_arm_kick()
            self._disable_charging_and_discharge()
            return self._go(WAIT_FOR_BAT, "battery_lost", now, i)

        # element 4: no frame from the Pi for 5 s
        if not i.heartbeat_ok and s != WAIT_FOR_BAT and s != START_BKBM:
            self._disable_charging_and_discharge()      # "Disable Charging, discharge"
            self._de_arm_kick()                         # "De-arm kick and stop PWM"
            self._stop_pwm()
            self.events.append((P.EV_COMMS_LOST, 0, 0, 0))
            return self._go(START_BKBM, "heartbeat_lost", now, i)

        return False

    # ==================================================================== Command Received (element 7)
    def _command_received(self, now, i):
        """A good command from any ready state. Every command de-arms first, except the renews."""
        cmd = i.command
        if cmd is None or self.state in NOT_ACCEPTING_COMMANDS:
            return False

        if cmd.mode == P.MODE_IDLE:
            self._de_arm_kick()                         # "de-arm kick / stop PWM"
            self._stop_pwm()
            self._disable_charging_and_discharge()      # "Set Idle Mode (chg inhibited, discharging)"
            self.mode = P.MODE_IDLE
            return self._take_command(WAIT_FOR_MESSAGE, "cmd_idle", now, i)

        if cmd.mode == P.MODE_CHG:
            # CHG is also the "don't kick" command, charging keeps running
            self._de_arm_kick()                         # "de-arm kick / stop PWM"
            self._stop_pwm()
            self._enable_charging()                     # "Enable Charging"
            self.mode = P.MODE_CHG
            return self._take_command(WAIT_FOR_MESSAGE, "cmd_chg", now, i)

        if cmd.mode == P.MODE_AUTOKICK:
            # "kick armed" = waiting for the ball or in Charge Hold (not the damp's low-bank recharge)
            kick_armed = self.armed == 1 and (self.state == WAIT_FOR_KICK or self.state == CHARGE_HOLD)

            if i.pwm_running:
                # element 18: arm inside the damp, the hold stays on, mode back to MODE_DAMP.
                # CAUTION (note DMP-5): the held-out plunger may block the beam during a damp.
                self.armed = 1
                self.kick_assigned = 0
                self.kick_width_us = cmd.width_us
                # no 2 s arm timeout in a damp (Henry), the damp's own timeout ends it
                self.mode = P.MODE_DAMP
                return self._take_command(DAMP_WAIT, "cmd_autokick_in_damp", now, i)

            if kick_armed:
                # element 23: "Renew kick timer (+ new PW)", nothing de-armed (team item T-5)
                self._t_autokick = now
                self.kick_width_us = cmd.width_us
                return self._take_command(WAIT_FOR_KICK, "cmd_autokick_renew", now, i)

            self._de_arm_kick()
            self._enable_charging()                     # AUTOKICK "Enable Charging"
            self.kick_width_us = cmd.width_us
            self._t_autokick = now                      # the 2 s arm timeout starts now (element 21)
            self.mode = P.MODE_AUTOKICK
            return self._take_command(AUTOKICK_ENABLE_CHARGING, "cmd_autokick", now, i)

        if cmd.mode == P.MODE_DAMP:
            if i.pwm_running:
                # element 17: "Renew Damp start variable", no new Initial Kick, a queued kick stays armed
                self._t_last_damp = now
                self.actions.append((ACT_PWM_RENEW, self._pwm_duration_us()))
                self.mode = P.MODE_DAMP
                return self._take_command(DAMP_WAIT, "cmd_damp_renew", now, i)

            self._de_arm_kick()
            self._enable_charging()                     # DAMP "Enable Charging"
            self._damp_freq_hz = cmd.freq_hz
            self._damp_duty_pct = cmd.duty
            self._damp_timeout_ms = cmd.hold_ms
            self._damp_initial_kick_us = cmd.init_kick_us
            self.mode = P.MODE_DAMP
            return self._take_command(DAMP_ENABLE_CHARGING, "cmd_damp", now, i)

        return False

    def _take_command(self, to, why, now, i):
        i.command = None                                # each command is acted on exactly once
        return self._go(to, why, now, i)

    # ==================================================================== each state's own arrows
    def _state_arrows(self, now, i):
        """switch (state): one branch per chart state. Returns True if an arrow was taken."""
        s = self.state
        c = self.cfg

        # ---- start-up (elements 2, 3, 6)
        if s == WAIT_FOR_BAT:
            if i.chg_ok == 1:
                return self._go(START_BKBM, "battery_ok", now, i)

        elif s == START_BKBM:
            if i.heartbeat_ok:
                # "Set Idle Mode (chg inhibited, discharging)" on the way to Wait for Message
                self._disable_charging_and_discharge()
                self.mode = P.MODE_IDLE
                return self._go(WAIT_FOR_MESSAGE, "heartbeat_ok", now, i)

        # ---- AUTOKICK (elements 9-12)
        elif s == AUTOKICK_ENABLE_CHARGING:
            if self._kick_spacing_ok(now):
                self.armed = 1                          # "Arm Kick"
                return self._go(WAIT_FOR_KICK, "arm", now, i)

        elif s == WAIT_FOR_KICK:
            if i.hv >= c.KICK_MIN_HV and self.kick_assigned == 1:
                self._charge_hold()                     # "Charge Hold"
                return self._go(CHARGE_HOLD, "kick_assigned", now, i)

            # element 21: no ball within 2 s of AUTOKICK (only on the Arm Kick path, no ball seen yet)
            ms_since_autokick = utime.ticks_diff(now, self._t_autokick)
            if self.armed == 1 and self.kick_assigned == 0 and ms_since_autokick >= c.KICK_ARM_TIMEOUT_MS:
                self.events.append((P.EV_ARM_EXPIRED, self.kick_width_us, 0, 0))
                self._de_arm_kick()
                self.mode = P.MODE_CHG                  # keep charging, nothing armed
                return self._go(WAIT_FOR_MESSAGE, "arm_expired", now, i)

        elif s == CHARGE_HOLD:
            if self._kick_guard_ok(i):
                self._fire(now, self.kick_width_us)     # "Kick with PW Assigned"
                self.events.append((P.EV_KICK_FIRED, self.kick_width_us, int(i.hv * 10), 0))
                self._de_arm_kick()                     # "de-arm kick / stop PWM"
                self._stop_pwm()
                self._enable_charging()                 # "Enable Charging" -> Wait for Message
                return self._go(WAIT_FOR_MESSAGE, "kicked", now, i)

        # ---- DAMP (elements 14-20)
        elif s == DAMP_ENABLE_CHARGING:
            if self._kick_spacing_ok(now) and i.hv >= c.DAMP_START_V:
                self._charge_hold()                     # DAMP "Charge Hold"
                return self._go(DAMP_CHARGE_HOLD, "damp_ready", now, i)

        elif s == DAMP_CHARGE_HOLD:
            if self._kick_guard_ok(i):
                self._fire(now, self._damp_initial_kick_us)     # "Initial Kick"
                self._t_initial_kick_ms = now
                self._t_initial_kick_us = i.now_us
                return self._go(INITIAL_KICK, "initial_kick", now, i)

        elif s == INITIAL_KICK:
            # "wait for 5 x PW = 4ms", and the kick pulse must be finished
            us_since_initial_kick = utime.ticks_diff(i.now_us, self._t_initial_kick_us)
            if us_since_initial_kick >= c.DAMP_SETTLE_US and i.kicker_idle:
                self._start_damping_pwm(now, i)
                return self._go(DAMP_WAIT, "start_pwm", now, i)

        elif s == DAMP_WAIT:
            # kick checked before the timeout, the ball is there
            if self.kick_assigned == 1:
                if i.hv >= c.KICK_MIN_HV and i.done == 0 and i.charge_pin_low:
                    # element 19: stop the PWM and fire in one PIO step, plunger held until the kick
                    self._fire(now, self.kick_width_us, replacing_pwm=True)
                    self.events.append((P.EV_KICK_FIRED, self.kick_width_us, int(i.hv * 10), 0))
                    self._end_damp_event(now, i)
                    self._de_arm_kick()
                    self._enable_charging()
                    return self._go(WAIT_FOR_MESSAGE, "damp_kicked", now, i)
                if i.hv < c.KICK_MIN_HV:
                    # element 20: bank too low, the damp ends here, the kick stays assigned
                    self._stop_pwm()                    # "Stop PWM"
                    self._end_damp_event(now, i)
                    return self._go(DAMP_STOP_PWM, "damp_kick_bank_low", now, i)

            ms_since_last_damp = utime.ticks_diff(now, self._t_last_damp)
            ms_since_initial_kick = utime.ticks_diff(now, self._t_initial_kick_ms)
            if ms_since_last_damp >= self._damp_timeout_ms or ms_since_initial_kick >= c.DAMP_MAX_TOTAL_MS:
                self._end_damp_event(now, i)
                self._de_arm_kick()                     # "de-arm kick / stop PWM", unused kick ends with the damp
                self._stop_pwm()
                self._enable_charging()                 # "Enable Charging" -> Wait for Message
                return self._go(WAIT_FOR_MESSAGE, "damp_done", now, i)

        elif s == DAMP_STOP_PWM:
            # "wait 50ms" -> "Enable Charging", Arm Kick then waits for HV >= 100 V
            if self.in_state_ms(now) >= c.DAMP_LOW_HV_STOP_WAIT_MS:
                self._enable_charging()
                return self._go(WAIT_FOR_KICK, "recharge_for_kick", now, i)

        # WAIT_FOR_MESSAGE only leaves on a command or an ANY STATE rule
        return False

    # ==================================================================== guards used by two states
    def _kick_spacing_ok(self, now):
        # KICK_MIN_INTERVAL_MS from the last pulse, Initial Kick included
        if self._t_last_kick is None:
            return True
        return utime.ticks_diff(now, self._t_last_kick) >= self.cfg.KICK_MIN_INTERVAL_MS

    def _kick_guard_ok(self, i):
        # done == 0, CHARGE low, PIO free. PW range already checked at decode and in the driver
        return i.done == 0 and i.charge_pin_low and i.kicker_idle

    # ==================================================================== the chart's action boxes
    # Small helpers named after the boxes, used by the arrows above.
    def _de_arm_kick(self):
        self.armed = 0
        self.kick_assigned = 0

    def _stop_pwm(self):
        self.actions.append((ACT_STOP_PWM,))

    def _enable_charging(self):
        self.chg_stop_mode_ctrl = 0
        self.chg_hold_mode_ctrl = 0

    def _charge_hold(self):
        self.chg_hold_mode_ctrl = 1

    def _disable_charging_and_discharge(self):
        self.chg_stop_mode_ctrl = 1
        self.chg_hold_mode_ctrl = 0

    def _fire(self, now, width_us, replacing_pwm=False):
        self.actions.append((ACT_FIRE_REPLACING_PWM if replacing_pwm else ACT_FIRE, width_us))
        self._t_last_kick = now

    def _start_damping_pwm(self, now, i):
        """"Start Damping PWM": duty from the command, adjusted for HV every DAMP_ADJUST_PERIOD_MS."""
        self._t_last_damp = now
        self._t_last_adjust = now
        self._damp_v_start = i.hv
        d, _ = damp_duty(self.cfg, self._damp_duty_pct, self._damp_v_start, i.hv, 0)
        self.duty_now = d
        self.actions.append((ACT_PWM_START, self._damp_freq_hz, d, self._pwm_duration_us()))

    # ==================================================================== damp loop bookkeeping
    def _hv_adjustment(self, now, i):
        """While in the damp loop's Wait: every DAMP_ADJUST_PERIOD_MS, "HV Adjustment" -> "Set Duty"."""
        if utime.ticks_diff(now, self._t_last_adjust) < self.cfg.DAMP_ADJUST_PERIOD_MS:
            return
        self._t_last_adjust = now
        held_ms = utime.ticks_diff(now, self._t_initial_kick_ms)
        d, _ = damp_duty(self.cfg, self._damp_duty_pct, self._damp_v_start, i.hv, held_ms)
        if d != self.duty_now:
            self.duty_now = d
            self.actions.append((ACT_PWM_DUTY, d))

    def _pwm_duration_us(self):
        # The kicker runs the PWM a little past the timeout (two segments) so that the state machine's own
        # timeout exit, not the driver, ends a normal damp. The driver still caps it at DAMP_MAX_TOTAL_MS.
        return (self._damp_timeout_ms + 2 * self.cfg.DAMP_ADJUST_PERIOD_MS) * 1000

    def _end_damp_event(self, now, i):
        self.events.append((P.EV_DAMP_DONE, utime.ticks_diff(now, self._t_initial_kick_ms),
                            int(self._damp_v_start * 10), int(i.hv * 10)))
