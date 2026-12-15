# /* NEW ========================== */
# Damp machine, chart page 4 (docs/archive/flowcharts-v2-split/damp-sm.drawio, docs/archive/chart-checklists/4-damp.md).

from micropython import const
from comms import protocol as P
from hardware.kicker import NO_KICKER_ACTION
from state_machines.sm_base import StateMachine, capped

# ---------------------------------------------------------------------------------------- states
# ---- enable and disable
DE_ARM_DAMP = const(0)               # "De-arm Damp" (start): waits here while disabled
ABORT_DAMP = const(1)                # "Abort Damp": disabled, pin low now (one pass)

# ---- starting a damp
READY = const(2)                     # "Ready": waits for a DAMP
WAIT_FOR_SPACING_AND_HV = const(3)   # "Wait for Spacing and HV": 500 ms since the last pulse, HV >= 180 V
CHARGE_HOLD = const(4)               # "Charge Hold": waits for done == 0
INITIAL_KICK = const(5)              # "Initial Kick": throws the plunger out to meet the ball (one pass)
# /* CHANGED: was a fixed 4 ms */
WAIT_FOR_SETTLE = const(6)           # "Wait for Settle": 5 x PW after the Initial Kick ends
# /* END ========================== */
START_DAMPING_PWM = const(7)         # "Start Damping PWM" (one pass)

# ---- the damp loop
WAIT = const(8)                      # "Wait": the PWM holds the ball
RENEW_DAMP = const(9)                # "Renew Damp": a repeat DAMP, renew the PWM (one pass)
ARM_KICK = const(10)                 # "Arm Kick": the beam may assign a kick from now (one pass)
HV_DUTY_ADJUSTMENT = const(11)       # "HV Duty Adjustment": duty corrected for HV, every 25 ms (one pass)

# ---- the kick (the ball is assigned)
STOP_PWM = const(12)                 # "Stop PWM" (one pass)
COIL_OFF_WAIT = const(13)            # "Coil Off Wait": 50 ms for the solenoid current to die down
RECHARGE_FOR_KICK = const(14)        # "Recharge for Kick": HV under 100 V, charge first
KICK_CHARGE_HOLD = const(15)         # "Kick Charge Hold": waits for done == 0
KICK_WITH_PW_ASSIGNED = const(16)    # "Kick with PW Assigned": fires (one pass)

# ---- the damp ends
DAMP_DONE = const(17)                # "Damp Done": timeout or HV <= 30 V (one pass)
ARM_EXPIRED = const(18)              # "Arm Expired": a kick asked for was never assigned (one pass)

NAMES = ("DeArmDamp", "AbortDamp", "Ready", "WaitForSpacingAndHV", "ChargeHold", "InitialKick", "WaitForSettle",
         "StartDampingPWM", "Wait", "RenewDamp", "ArmKick", "HVDutyAdjustment", "StopPWM", "CoilOffWait",
         "RechargeForKick", "KickChargeHold", "KickWithPWAssigned", "DampDone", "ArmExpired")


class DampInputs:
    """Everything the damp machine reads, filled by app.py every loop pass."""
    __slots__ = ("damp_enable", "command", "HV_voltage", "done_state", "time_since_last_pulse_ms",
                 "time_since_last_pulse_us")

    def __init__(self):
        # mode machine: 1 = run, and take a DAMP or AUTOKICK
        self.damp_enable = 0

        # mode machine, passed through: one per pass, None otherwise
        self.command = None

        # cap voltage (V)
        self.HV_voltage = 0.0

        # LT3750 DONE pin: 0 = the charger is not running
        self.done_state = 0

        # kicker driver: any pulse, kick or damp (the PWM's last pulse is when it stopped)
        self.time_since_last_pulse_ms = 0
        # /* CHANGED: settle is 5 x PW now */
        # the same in us, for Wait for Settle
        # /* END ========================== */

        self.time_since_last_pulse_us = 0


# Imported after the states on purpose: the two logic files read the states from this file
from state_machines.damp_sm.damp_next_state_logic import DampNextStateLogic
from state_machines.damp_sm.damp_output_logic import DampOutputLogic


class DampSM(StateMachine, DampNextStateLogic, DampOutputLogic):
    """
    Damp machine: holds the ball with the PWM, and kicks it out on the beam if asked.

    Functions:
      1. update_state: once per main loop pass, Renew Command, next state, outputs
      2. assign_kick: the Assign Kick flowchart, run by the beam interrupt
    """
    def __init__(self, constants, now_ms):
        self.constants = constants
        StateMachine.__init__(self, NAMES, DE_ARM_DAMP, now_ms)

        # Outputs, De-arm Damp's values
        # to the mode machine: 1 = please hold the charger
        self.damp_wants_chg_hold = 0

        # to FL_ARMED and Assign Kick: 1 = the beam may assign a kick
        self.armed = 0

        # to the kicker driver: none / fire PW / start PWM / set duty / renew PWM / stop PWM / abort
        self.kicker_action = NO_KICKER_ACTION

        # EV_KICK_FIRED / EV_DAMP_DONE / EV_ARM_EXPIRED for CAN Send, None otherwise
        self.event = None

        # The chart's variables, each keeps its value until a state or a flowchart sets it
        # ---- the damp: a DAMP is waiting for Ready or Wait (latched, command is only there for one pass)
        self.new_damp_request = 0

        # "damp_settings", capped when taken
        self.damp_freq = constants.DAMP_FREQ_DEFAULT
        self.damp_duty_percent = constants.DAMP_DUTY_DEFAULT
        self.damp_timeout_ms = constants.DAMP_HOLD_MS_DEFAULT
        self.damp_initial_kick_PW = constants.DAMP_INITIAL_KICK_US

        # /* CHANGED: also restarted by Start Damping PWM */
        # "damp_timer" counts from here, restarted by every DAMP and by Start Damping PWM
        self._damp_timer_start_ms = now_ms
        # /* END ========================== */

        # "hv_adjust_timer" counts from here, restarted by HV Duty Adjustment
        self._hv_adjust_timer_start_ms = now_ms

        # ---- a kick during the damp
        # an AUTOKICK is waiting for Arm Kick
        self.new_kick_request = 0

        # "kick_PW", capped to 100-5000 us when taken
        self.kick_PW = constants.KICK_MIN_US

        # "kick_blank_timer" counts from here, restarted by the AUTOKICK
        self._kick_blank_timer_start_ms = now_ms

        # Arm Kick happened, latched until De-arm Damp
        self.kick_armed = 0

        # the beam saw the ball while armed, latched until De-arm Damp
        self.kick_assigned = 0

        # Code-only, not on the chart: for the duty formula and the EV_DAMP_DONE payload
        self._pwm_start_HV_voltage = 0.0
        self._pwm_start_time_ms = now_ms

        # current damping duty (%), also in the telemetry
        self.adjusted_duty = 0.0

    # ==================================================================== called by app.py
    def update_state(self, now_ms, inputs):
        """Runs once per main loop pass, after Kick. Takes one arrow at most."""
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
        """Assign Kick: the ball in the beam while armed. Latched until De-arm Damp. Same as Kick's."""
        if beam_on and self.armed == 1:
            self.kick_assigned = 1

    # ==================================================================== Renew Command flowchart
    def _renew_command(self, now_ms, inputs):
        """A DAMP or AUTOKICK while enabled is taken straight away, in every state."""
        constants = self.constants
        command = inputs.command

        if inputs.damp_enable == 0 or command is None:
            # disabled, or no command this pass: ignore
            pass

        elif command.mode == P.MODE_DAMP:
            # Ready starts the damp, anywhere else this is the renew
            self.new_damp_request = 1

            # capped, not rejected, so the damp still runs
            self.damp_freq = capped(command.freq_hz, constants.DAMP_FREQ_MIN, constants.DAMP_FREQ_MAX)
            self.damp_duty_percent = capped(command.duty, constants.DAMP_DUTY_MIN, constants.DAMP_DUTY_MAX)
            self.damp_timeout_ms = capped(command.hold_ms, 0, constants.DAMP_HOLD_MS_MAX)
            self.damp_initial_kick_PW = capped(command.init_kick_us, constants.KICK_MIN_US, constants.KICK_MAX_US)
            self._damp_timer_start_ms = now_ms

        elif command.mode == P.MODE_AUTOKICK:
            # only while the PWM holds the ball, otherwise the mode machine is in Autokick Mode
            self.new_kick_request = 1

            # the GUARD's cap: out of range still fires, at the nearest limit
            self.kick_PW = capped(command.width_us, constants.KICK_MIN_US, constants.KICK_MAX_US)

            # Arm Kick waits out the plunger bounce from here
            self._kick_blank_timer_start_ms = now_ms

        else:
            # IDLE or CHARGE: the mode machine decides who takes it with damp_enable
            pass
# /* END ========================== */
