# Mode control state machine: what the board is doing for the robot (idle, charging, auto-kick, damping).
#
# Source: Henry's chart flowcharts/chicker-mode-control-state-machine-v2.drawio, agreed element by element in
# docs/reviews/MODE-STATE-MACHINE-REVIEW.md ("element N" / note names there). State names are the chart's.
#
# The mode machine is split like hardware state machines are:
#   mode_states.py             the states, their names and the inputs, plus a table of which state goes where
#   mode_next_state_logic.py   next state logic: looks at the state and the inputs, picks next_state
#   mode_output_logic.py       output logic: what each state does
#   mode_sm.py                 this file: the variables, and update_state() which ties the two together
# The simulator checks every move against the chart (sim/chart_arrows.py).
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

from comms import protocol as P
from state_machines.sm_base import StateMachine
from state_machines.mode_sm.mode_output_logic import ModeOutputLogic
from state_machines.mode_sm.mode_next_state_logic import ModeNextStateLogic
from state_machines.mode_sm.mode_states import NAMES, NOT_ACCEPTING_COMMANDS, WAIT_FOR_BAT, WAIT_FOR_MESSAGE


class ModeSM(StateMachine, ModeNextStateLogic, ModeOutputLogic):
    """
    Mode control state machine: decides when to charge, kick and damp.

    Functions:
      1. update_state: once per main loop pass, picks the next state and sets the outputs
      2. update_breakbeam: assigns the kick when the ball breaks the beam
      3. accepts_commands: is the board ready for a command from the Pi?
      4. idle_like: is it certain that nothing will fire?
    """
    def __init__(self, constants, now_ms):
        self.constants = constants
        StateMachine.__init__(self, NAMES, WAIT_FOR_BAT, now_ms)

        # Outputs read by app.py. Boots with no charging and the caps dumped.
        self.chg_stop_mode_ctrl = 1
        self.chg_hold_mode_ctrl = 0
        self.actions = []
        self.events = []

        # The chart's variables
        self.mode = P.MODE_IDLE          # last commanded mode ("mode == MODE_..." on the chart)
        self.armed = 0                   # "armed": the break-beam may assign a kick
        self.kick_assigned = 0           # "kick assigned": the ball broke the beam, stays set until de-armed
        self.kick_pulse_width_us = 0     # "PW" of the armed kick
        self._command = None             # the command being acted on

        # Kick timers
        self._prev_kick_time = None      # "last kick", Initial Kick included, None = never
        self._autokick_time = now_ms     # "kick_timeout" counts from the last AUTOKICK

        # Damp settings, from the DAMP command
        self._damp_freq = constants.DAMP_FREQ_DEFAULT
        self._damp_duty_percent = constants.DAMP_DUTY_DEFAULT
        self._damp_timeout_ms = constants.DAMP_HOLD_MS_DEFAULT
        self._damp_initial_kick_us = constants.DAMP_INITIAL_KICK_US

        # Damp timers and readings
        self._initial_kick_time_ms = now_ms     # for "max hold"
        self._initial_kick_time_us = 0          # for the 4 ms wait
        self._last_damp_time = now_ms           # "time since last DAMP", a renew restarts it
        self._prev_adjust_time = now_ms         # "time since last HV adjustment"
        self._damp_start_HV_voltage = 0.0       # bank voltage when the PWM started (V)
        self.adjusted_duty = 0.0                # current damping duty (%)

    # ==================================================================== called by app.py
    def update_state(self, now_ms, inputs):
        """Runs once per main loop pass. Takes one arrow at most."""
        # 1. Next state logic
        next_state = self._next_state_logic(now_ms, inputs)

        # 2. Change state, then output logic once on entry so a kick only fires once
        if next_state is not None:
            self._change_state(next_state, now_ms)
            self._output_logic(now_ms, inputs)

    def accepts_commands(self):
        """False before the board is ready, and when Locked."""
        return self.state not in NOT_ACCEPTING_COMMANDS

    def update_breakbeam(self, beam_on):
        """Breakbeam Mini State Machine (element 13): ball in the beam while armed -> Assign Kick.
        "kick assigned" stays latched until the kick is de-armed (note KCK-2)."""
        if beam_on and self.armed and (self.mode == P.MODE_AUTOKICK or self.mode == P.MODE_DAMP):
            self.kick_assigned = 1

    def idle_like(self):
        """True when nothing may fire: before Idle, Locked, or idle / charging with nothing armed."""
        return self.state in NOT_ACCEPTING_COMMANDS or (self.state == WAIT_FOR_MESSAGE and not self.armed)
