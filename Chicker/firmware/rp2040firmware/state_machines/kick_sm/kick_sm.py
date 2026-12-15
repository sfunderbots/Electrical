# /* NEW ========================== */
# Kick machine, chart page 3 (docs/archive/flowcharts-v2-split/kick-sm.drawio, docs/archive/chart-checklists/3-kick.md).

from micropython import const
from comms import protocol as P
from hardware.kicker import NO_KICKER_ACTION
from state_machines.sm_base import StateMachine, capped

# ---------------------------------------------------------------------------------------- states
DE_ARM_KICK = const(0)              # "De-arm Kick" (start): waits here while disabled
READY = const(1)                    # "Ready": waits for a request
WAIT_FOR_SPACING = const(2)         # "Wait for Spacing": 500 ms since the last pulse
ARM_KICK = const(3)                 # "Arm Kick": the beam may assign from now (one pass)
WAIT_FOR_KICK = const(4)            # "Wait for Kick": the ball, or the 2 s timeout
CHARGE_HOLD = const(5)              # "Charge Hold": waits for done == 0
KICK_WITH_PW_ASSIGNED = const(6)    # "Kick with PW Assigned": fires (one pass)
TIMEOUT = const(7)                  # "Timeout": no ball in 2 s (one pass)
ABORT_KICK = const(8)               # "Abort Kick": disabled, pin low now (one pass)

NAMES = ("DeArmKick", "Ready", "WaitForSpacing", "ArmKick", "WaitForKick", "ChargeHold",
         "KickWithPWAssigned", "Timeout", "AbortKick")


class KickInputs:
    """Everything the kick machine reads, filled by app.py every loop pass."""
    __slots__ = ("kick_enable", "command", "HV_voltage", "done_state", "time_since_last_pulse_ms")

    def __init__(self):
        # mode machine: 1 = run, and take an AUTOKICK
        self.kick_enable = 0

        # mode machine, passed through: one per pass, None otherwise
        self.command = None

        # cap voltage (V)
        self.HV_voltage = 0.0

        # LT3750 DONE pin: 0 = the charger is not running
        self.done_state = 0

        # kicker driver: any pulse, kick or damp
        self.time_since_last_pulse_ms = 0


# Imported after the states on purpose: the two logic files read the states from this file
from state_machines.kick_sm.kick_next_state_logic import KickNextStateLogic
from state_machines.kick_sm.kick_output_logic import KickOutputLogic


class KickSM(StateMachine, KickNextStateLogic, KickOutputLogic):
    """
    Kick machine: arms on an AUTOKICK, fires when the beam assigns the ball.

    Functions:
      1. update_state: once per main loop pass, Renew Command, next state, outputs
      2. assign_kick: the Assign Kick flowchart, run by the beam interrupt
    """
    def __init__(self, constants, now_ms):
        self.constants = constants
        StateMachine.__init__(self, NAMES, DE_ARM_KICK, now_ms)

        # Outputs, De-arm Kick's values
        # to the mode machine: 1 = please hold the charger
        self.kick_wants_chg_hold = 0

        # to FL_ARMED and Assign Kick: 1 = the beam may assign the kick
        self.armed = 0

        # to the kicker driver: none / fire PW / abort
        self.kicker_action = NO_KICKER_ACTION

        # EV_KICK_FIRED / EV_ARM_EXPIRED for CAN Send, None otherwise
        self.event = None

        # The chart's variables, each keeps its value until a state or a flowchart sets it
        # an AUTOKICK is waiting for Ready (latched, command is only there for one pass)
        self.new_request = 0

        # "PW" on the chart, capped to 100-5000 us when taken
        self.kick_PW = constants.KICK_MIN_US

        # "kick_timeout" counts from here, restarted by every AUTOKICK
        self._kick_timeout_start_ms = now_ms

        # the beam saw the ball while armed, latched until De-arm Kick
        self.kick_assigned = 0

    # ==================================================================== called by app.py
    def update_state(self, now_ms, inputs):
        """Runs once per main loop pass, after the mode machine. Takes one arrow at most."""
        # 1. Renew Command, before the state's arrows
        self._renew_command(now_ms, inputs)

        # 2. Next state logic
        next_state = self._next_state_logic(now_ms, inputs)

        # 3. Change state
        if next_state is not None:
            self._change_state(next_state, now_ms)

        # 4. Output logic, every pass: outputs hold for the whole state
        self._output_logic(inputs)

    def assign_kick(self, beam_on):
        """Assign Kick: the ball in the beam while armed. Latched until De-arm Kick (KCK-2)."""
        if beam_on and self.armed == 1:
            self.kick_assigned = 1

    # ==================================================================== Renew Command flowchart
    def _renew_command(self, now_ms, inputs):
        """An AUTOKICK while enabled: the newest PW and a fresh 2 s, in every state."""
        command = inputs.command
        kick_command = command is not None and command.mode == P.MODE_AUTOKICK
        if inputs.kick_enable == 1 and kick_command:
            # Ready starts the kick, anywhere else this is the renew
            self.new_request = 1

            # the GUARD's cap: out of range still fires, at the nearest limit
            self.kick_PW = capped(command.width_us, self.constants.KICK_MIN_US, self.constants.KICK_MAX_US)
            self._kick_timeout_start_ms = now_ms
        else:
            # disabled, or not an AUTOKICK: ignore
            pass
# /* END ========================== */
