# /* CHANGED: rebuilt from chart page 2, was the old 30-state mode machine in mode_sm/ */
# Mode machine, chart page 2 (docs/archive/flowcharts-v2-split/mode-sm.drawio, docs/archive/chart-checklists/2-mode.md).
# The state number is STATUS byte 0, so the Pi sees its command took effect.

from micropython import const
from comms import protocol as P
from state_machines.sm_base import StateMachine

# ---------------------------------------------------------------------------------------- states
NOT_READY = const(0)          # "Not Ready" (start): the supervisor's ready == 0
IDLE_MODE = const(1)          # "Idle Mode": no charging, caps dumped
CHARGE_MODE = const(2)        # "Charge Mode": charging, nothing armed
AUTOKICK_MODE = const(3)      # "Autokick Mode": Kick runs
DAMP_MODE = const(4)          # "Damp Mode": Damp runs

NAMES = ("NotReady", "IdleMode", "ChargeMode", "AutokickMode", "DampMode")


class ModeInputs:
    """Everything the mode machine reads, filled by app.py every loop pass."""
    __slots__ = ("ready", "command", "pwm_running", "kick_wants_chg_hold", "damp_wants_chg_hold")

    def __init__(self):
        self.ready = 0

        # one Pi command per pass, None otherwise
        self.command = None

        # kicker driver: a damp holds the ball
        self.pwm_running = False

        # from Kick's and Damp's last pass
        self.kick_wants_chg_hold = 0
        self.damp_wants_chg_hold = 0


class ModeSM(StateMachine):
    """
    Mode machine: turns the Pi's commands into enables for Kick and Damp and flags for Charge.

    Functions:
      1. update_state: once per main loop pass, picks the next state and sets the outputs
    """
    def __init__(self, constants, now_ms):
        self.constants = constants
        StateMachine.__init__(self, NAMES, NOT_READY, now_ms)

        # Outputs, Not Ready's values
        # to Charge: 1 = stop charging and dump; 1 = stop charging, keep the caps
        self.chg_stop_mode_ctrl = 1
        self.chg_hold_mode_ctrl = 0

        # to Kick / Damp: 1 = run, 0 = abort
        self.kick_enable = 0
        self.damp_enable = 0

        # to Kick and Damp: the Pi's command, passed through in Autokick / Damp Mode
        self.command = None

    # ==================================================================== called by app.py
    def update_state(self, now_ms, inputs):
        """Runs once per main loop pass, before Kick and Damp. Takes one arrow at most."""
        # 1. Next state logic
        next_state = self._next_state_logic(inputs)

        # 2. Change state
        if next_state is not None:
            self._change_state(next_state, now_ms)

        # 3. Output logic, every pass: outputs hold for the whole state
        self._output_logic(inputs)

    # ==================================================================== next state logic
    def _next_state_logic(self, inputs):
        """Pick the next state, highest priority first. None means stay in this state."""
        next_state = self._next_state_from_any_state(inputs)
        if next_state is None:
            next_state = self._next_state_from_current_state(inputs)

        return next_state

    def _next_state_from_any_state(self, inputs):
        """ANY STATE 1 and 2, both except Not Ready. Box 1 first, so a command never beats a fault."""
        command = inputs.command
        next_state = None

        if self.state == NOT_READY:
            # both boxes skip Not Ready
            next_state = None

        elif inputs.ready == 0:
            # ANY STATE 1: the supervisor's stop reaches Charge, Kick and Damp from Not Ready
            next_state = NOT_READY

        elif command is not None:
            # ANY STATE 2 -> Which Mode?
            if command.mode == P.MODE_IDLE:
                next_state = IDLE_MODE

            elif command.mode == P.MODE_CHARGE:
                next_state = CHARGE_MODE

            elif command.mode == P.MODE_AUTOKICK:
                # pwm_running? A damp holding the ball takes the kick itself
                if inputs.pwm_running:
                    next_state = DAMP_MODE
                else:
                    next_state = AUTOKICK_MODE

            elif command.mode == P.MODE_DAMP:
                next_state = DAMP_MODE

            else:
                # can't happen, the supervisor only passes these four: stay
                next_state = None

        else:
            # no ANY STATE box applies, check the next function
            next_state = None

        return next_state

    def _next_state_from_current_state(self, inputs):
        """switch (state): one branch per chart state. Only picks the next state."""
        next_state = None

        if self.state == NOT_READY:
            if inputs.ready == 1:
                next_state = IDLE_MODE

        elif self.state == IDLE_MODE:
            # only leaves on a command or ready == 0
            next_state = None

        elif self.state == CHARGE_MODE:
            # only leaves on a command or ready == 0
            next_state = None

        elif self.state == AUTOKICK_MODE:
            # stays after a kick or the 2 s timeout too (decision 2)
            next_state = None

        elif self.state == DAMP_MODE:
            # stays after the damp ends too, Damp waits in De-arm Damp
            next_state = None

        else:
            # every state has a branch above, so never used
            next_state = None

        return next_state

    # ==================================================================== output logic
    def _output_logic(self, inputs):
        """switch (state): every output, held for as long as the machine is in the state."""
        if self.state == NOT_READY:
            # how the supervisor's stop reaches Charge, Kick and Damp
            self.chg_stop_mode_ctrl = 1
            self.chg_hold_mode_ctrl = 0
            self.kick_enable = 0
            self.damp_enable = 0
            self.command = None

        elif self.state == IDLE_MODE:
            self.chg_stop_mode_ctrl = 1
            self.chg_hold_mode_ctrl = 0
            self.kick_enable = 0
            self.damp_enable = 0
            self.command = None

        elif self.state == CHARGE_MODE:
            self.chg_stop_mode_ctrl = 0
            self.chg_hold_mode_ctrl = 0
            self.kick_enable = 0
            self.damp_enable = 0
            self.command = None

        elif self.state == AUTOKICK_MODE:
            self.chg_stop_mode_ctrl = 0

            # only the mode machine writes a charge flag, Kick only asks
            self.chg_hold_mode_ctrl = inputs.kick_wants_chg_hold
            self.kick_enable = 1
            self.damp_enable = 0

            # one pass only, so each AUTOKICK reaches Kick once
            self.command = inputs.command

        elif self.state == DAMP_MODE:
            self.chg_stop_mode_ctrl = 0

            # only the mode machine writes a charge flag, Damp only asks
            self.chg_hold_mode_ctrl = inputs.damp_wants_chg_hold
            self.kick_enable = 0
            self.damp_enable = 1

            # one pass only, so each DAMP or AUTOKICK reaches Damp once
            self.command = inputs.command
# /* END ========================== */
