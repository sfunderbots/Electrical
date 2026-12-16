# /* CHANGED: Mode, Kick and Damp were three machines, now one on three sheets */
# Mode machine (flowcharts/mode-sm.drawio, kick-sheet.drawio, damp-sheet.drawio; docs/plans/MODE-MERGE-PLAN.md).
# STATUS byte 0 is status_mode(): which sheet the machine is on, so the Pi sees its command took effect.

from micropython import const
from comms import protocol as P
from hardware.kicker import NO_KICKER_ACTION
from state_machines.sm_base import StateMachine, capped

# ---------------------------------------------------------------------------------------- states
# Numbered by sheet, so status_mode() and the sheet functions can test a range
# ---- Mode sheet
NOT_READY = const(0)                 # "Not Ready" (start): the supervisor's ready == 0
IDLE_MODE = const(1)                 # "Idle Mode": no charging, caps dumped
CHARGE_MODE = const(2)               # "Charge Mode": charging, nothing armed

# ---- Kick sheet
DE_ARM_KICK = const(3)               # "De-arm Kick": the kick sheet starts and ends here (one pass)
KICK_READY = const(4)                # "Kick Ready": waits for an AUTOKICK
WAIT_FOR_SPACING = const(5)          # "Wait for Spacing": 500 ms since the last pulse
ARM_KICK = const(6)                  # "Arm Kick": the beam may assign from now (one pass)
WAIT_FOR_KICK = const(7)             # "Wait for Kick": the ball, or the 2 s timeout
KICK_CHARGE_HOLD = const(8)          # "Kick Charge Hold": waits for done == 0
KICK_WITH_PW_ASSIGNED = const(9)     # "Kick with PW Assigned": fires (one pass)
TIMEOUT = const(10)                  # "Timeout": no ball in 2 s (one pass)

# ---- Damp sheet
DE_ARM_DAMP = const(11)              # "De-arm Damp": the damp sheet starts here (one pass)
DAMP_READY = const(12)               # "Damp Ready": waits for a DAMP
WAIT_FOR_SPACING_AND_HV = const(13)  # "Wait for Spacing and HV": 500 ms since the last pulse, HV >= 180 V
DAMP_CHARGE_HOLD = const(14)         # "Damp Charge Hold": waits for done == 0
INITIAL_KICK = const(15)             # "Initial Kick": throws the plunger out to meet the ball (one pass)
WAIT_FOR_SETTLE = const(16)          # "Wait for Settle": 5 x PW after the Initial Kick ends
START_DAMPING_PWM = const(17)        # "Start Damping PWM" (one pass)
WAIT = const(18)                     # "Wait": the PWM holds the ball
RENEW_DAMP = const(19)               # "Renew Damp": a repeat DAMP, renew the PWM (one pass)
HV_DUTY_ADJUSTMENT = const(20)       # "HV Duty Adjustment": duty corrected for HV, every 25 ms (one pass)
STOP_PWM = const(21)                 # "Stop PWM": an AUTOKICK during the damp lets the ball go (one pass)
COIL_OFF_WAIT = const(22)            # "Coil Off Wait": 50 ms for the solenoid current, then Wait for Kick
DAMP_DONE = const(23)                # "Damp Done": timeout or HV <= 30 V (one pass)
ARM_EXPIRED = const(24)              # "Arm Expired": an AUTOKICK inside the 100 ms blank, the damp ended (one pass)

NAMES = ("NotReady", "IdleMode", "ChargeMode",
         "DeArmKick", "KickReady", "WaitForSpacing", "ArmKick", "WaitForKick", "KickChargeHold",
         "KickWithPWAssigned", "Timeout",
         "DeArmDamp", "DampReady", "WaitForSpacingAndHV", "DampChargeHold", "InitialKick", "WaitForSettle",
         "StartDampingPWM", "Wait", "RenewDamp", "HVDutyAdjustment", "StopPWM", "CoilOffWait",
         "DampDone", "ArmExpired")

# STATUS byte 0: the Pi only needs which sheet, not the state
STATUS_AUTOKICK = const(3)
STATUS_DAMP = const(4)


class ModeInputs:
    """Everything the mode machine reads, filled by loop.py every loop pass."""
    __slots__ = ("ready", "command", "HV_voltage", "done_state", "time_since_last_pulse_ms",
                 "time_since_last_pulse_us")

    def __init__(self):
        # supervisor: 1 = board safe, commands accepted, charging allowed
        self.ready = 0

        # supervisor: one Pi command per pass, None otherwise
        self.command = None

        # cap voltage (V)
        self.HV_voltage = 0.0

        # LT3750 DONE pin: 0 = the charger is not running
        self.done_state = 0

        # kicker driver: any pulse, kick or damp (the PWM's last pulse is when it stopped)
        self.time_since_last_pulse_ms = 0

        # the same in us, for Wait for Settle
        self.time_since_last_pulse_us = 0


# Imported after the states on purpose: the two logic files read the states from this file
from state_machines.mode_sm.mode_next_state_logic import ModeNextStateLogic
from state_machines.mode_sm.mode_output_logic import ModeOutputLogic


class ModeSM(StateMachine, ModeNextStateLogic, ModeOutputLogic):
    """
    Mode machine: the Pi's mode, the kick and the damp, on three sheets.

    Functions:
      1. update_state: once per main loop pass, Renew Command, next state, outputs
      2. assign_kick: the Assign Kick flowchart, run by the beam interrupt
      3. status_mode: STATUS byte 0, which sheet the machine is on
    """
    def __init__(self, constants, now_ms):
        self.constants = constants
        StateMachine.__init__(self, NAMES, NOT_READY, now_ms)

        # Outputs, Not Ready's values
        # to Charge: 1 = stop charging and dump; 1 = stop charging, keep the caps
        self.chg_stop_mode_ctrl = 1
        self.chg_hold_mode_ctrl = 0

        # to FL_ARMED and Assign Kick: 1 = the beam may assign the kick
        self.armed = 0

        # to the kicker driver: none / fire PW / start PWM / set duty / renew PWM / stop PWM
        self.kicker_action = NO_KICKER_ACTION

        # EV_KICK_FIRED / EV_DAMP_DONE / EV_ARM_EXPIRED for CAN Send, None otherwise
        self.event = None

        # The chart's variables, each keeps its value until a state or a flowchart sets it
        # ---- the mode the machine is in (MODE_IDLE / CHARGE / AUTOKICK / DAMP), None in Not Ready
        self.mode = None

        # ---- the kick: an AUTOKICK is waiting (latched, command is only there for one pass)
        self.new_kick_request = 0

        # "PW", capped to 100-5000 us when taken
        self.kick_PW = constants.KICK_MIN_US

        # "kick_timer" counts from here, restarted by every AUTOKICK
        self._kick_timer_start_ms = now_ms

        # the beam saw the ball while armed, latched until a De-arm state
        self.kick_assigned = 0

        # Initial Kick until the damp ends: an AUTOKICK is a real kick, not a switch
        self.damp_active = 0

        # /* NEW: EV_KICK_FIRED waits for the HV after the kick (Kick sheet's EVERY PASS box) */
        # a kick fired and its EV_KICK_FIRED isn't sent yet
        self.kick_fired_pending = 0

        # HV in the pass the kick was asked for
        self.hv_before_kick = 0.0

        # "kick_fire_time": the pass the kick was asked for; the driver's pulse time is a pass late
        self.kick_fire_time_ms = 0
        # /* END ========================== */

        # ---- the damp: a DAMP is waiting for Damp Ready or Wait
        self.new_damp_request = 0

        # "settings", capped when taken
        self.damp_freq = constants.DAMP_FREQ_DEFAULT
        self.damp_duty_percent = constants.DAMP_DUTY_DEFAULT
        self.damp_timeout_ms = constants.DAMP_HOLD_MS_DEFAULT
        self.damp_initial_kick_PW = constants.DAMP_INITIAL_KICK_US

        # "damp_timer" counts from here, restarted by every DAMP and by Start Damping PWM
        self._damp_timer_start_ms = now_ms

        # "hv_adjust_timer" counts from here, restarted by HV Duty Adjustment
        self._hv_adjust_timer_start_ms = now_ms

        # /* NEW: EV_DAMP_DONE's start HV, from before the Initial Kick */
        # HV in the pass the Initial Kick was asked for
        self.hv_before_damp = 0.0
        # /* END ========================== */

        # /* CHANGED: start HV no longer in EV_DAMP_DONE, hv_before_damp is */
        # Code-only, not on the chart: start HV for the duty formula, start time for EV_DAMP_DONE's hold ms
        # /* END ========================== */
        self._pwm_start_HV_voltage = 0.0
        self._pwm_start_time_ms = now_ms

        # current damping duty (%), also in the telemetry
        self.adjusted_duty = 0.0

    # ==================================================================== called by loop.py
    def update_state(self, now_ms, inputs):
        """Runs once per main loop pass. Takes one arrow at most."""
        # 1. Renew Command, before the state's arrows
        self._renew_command(now_ms, inputs)

        # 2. Next state logic
        next_state = self._next_state_logic(now_ms, inputs)

        # 3. Change state
        if next_state is not None:
            self._change_state(next_state, now_ms)

        # 4. Output logic, every pass: outputs hold for the whole state
        self._output_logic(now_ms, inputs)

    def assign_kick(self, beam_on):
        """Assign Kick: the ball in the beam while armed. Latched until a De-arm state."""
        if beam_on and self.armed == 1:
            self.kick_assigned = 1

    def status_mode(self):
        """STATUS byte 0: 0 Not Ready, 1 Idle, 2 Charge, 3 Kick sheet, 4 Damp sheet."""
        if self.state <= CHARGE_MODE:
            # the Mode sheet's states are numbered as STATUS numbers them
            status_mode = self.state
        elif self.state <= TIMEOUT:
            status_mode = STATUS_AUTOKICK
        else:
            status_mode = STATUS_DAMP

        return status_mode

    # ==================================================================== Renew Command flowchart
    def _renew_command(self, now_ms, inputs):
        """A DAMP or AUTOKICK is latched in every state; Which Mode? decides if it also switches."""
        constants = self.constants
        command = inputs.command

        if command is None:
            # no command this pass
            pass

        elif command.mode == P.MODE_DAMP:
            # Damp Ready starts the damp, Wait takes it as the renew
            self.new_damp_request = 1

            # capped, not rejected, so the damp still runs
            self.damp_freq = capped(command.freq_hz, constants.DAMP_FREQ_MIN, constants.DAMP_FREQ_MAX)
            self.damp_duty_percent = capped(command.duty, constants.DAMP_DUTY_MIN, constants.DAMP_DUTY_MAX)
            self.damp_timeout_ms = capped(command.hold_ms, 0, constants.DAMP_HOLD_MS_MAX)
            self.damp_initial_kick_PW = capped(command.init_kick_us, constants.KICK_MIN_US, constants.KICK_MAX_US)
            self._damp_timer_start_ms = now_ms

        elif command.mode == P.MODE_AUTOKICK:
            # Kick Ready starts the kick, the damp's Wait stops the PWM for it
            self.new_kick_request = 1

            # the GUARD's cap: out of range still fires, at the nearest limit
            self.kick_PW = capped(command.width_us, constants.KICK_MIN_US, constants.KICK_MAX_US)

            # the 2 s timeout and the damp's 100 ms beam blank both count from here
            self._kick_timer_start_ms = now_ms

        else:
            # IDLE or CHARGE: nothing to latch, Which Mode? switches
            pass
# /* END ========================== */
