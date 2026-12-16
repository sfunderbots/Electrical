# Chicker firmware v2 - every constant in one place. No logic lives in this file.
#
# Provenance tags:
#   [SCH]   KiCad schematic            [DS]    component datasheet
#   [RC26]  tuned at RoboCup 2026 (robocup2026damping_henry)
#   [RF]    measured by Steven on the bench (origin/rust-firmware, Jul 2026)
#   [NEW]   chosen for v2              [BENCH] must be (re)measured on the bench

FW_VERSION = "2.0.0-dev"
FW_VERSION_CODE = 200    # sent in the BOOT event, major * 100 + minor

# ---------------------------------------------------------------------------
# Pins [SCH]
# ---------------------------------------------------------------------------
# /* CHANGED: pin names end in _PIN, like KICK_PIN */
CHIP_PIN = 2            # chip IGBT gate driver - never fired, held low
KICK_PIN = 3            # kick IGBT gate driver
DONE_PIN = 4            # LT3750 DONE (open collector: high = charging)
CHARGE_PIN = 5          # LT3750 CHARGE (rising edge starts a cycle)
CAN_LED_PIN = 6
NOT_DISCHARGE_PIN = 8   # ~DISCHARGE: low = dump bank into the 1k resistors
SHELL_OFF_PIN = 9       # [SCH] shell reed switch, not read: digital can't tell the three levels apart
CAN_INT_PIN = 20
BREAKBEAM_PIN = 23
ADC_BATT_PIN = 26
ADC_5V_PIN = 27
ADC_SHELL_PIN = 28      # shell reed switch, flywire from the SHELL_OFF net
ADC_HV_PIN = 29

# Not a real pin: a setting for which pin the kick PIO drives.
# KICK_PIN normally; CAN_LED_PIN for an LED dry run, KICK_PIN then held low.
KICK_OUTPUT_PIN = KICK_PIN
# /* END ========================== */
KICK_PIO_SM = 0          # PIO0 state machine 0

# ---------------------------------------------------------------------------
# CPU
# ---------------------------------------------------------------------------
# /* NEW: 1.6x faster loop and garbage collection, Raspberry Pi rates the RP2040 for 200 MHz */
CPU_FREQ_HZ = 200_000_000
# /* END ========================== */

# ---------------------------------------------------------------------------
# ADC scaling
# ---------------------------------------------------------------------------
ADC_VREF = 3.3
ADC_FULL_SCALE = 65535.0                 # read_u16() at ADC_VREF
HV_DIVIDER = (13.0 + 990.0) / 13.0       # [SCH] 3x330k over 13k, buffered by MCP6231
BATT_DIVIDER = (200.0 + 940.0) / 200.0   # [SCH]
V5_DIVIDER = (30.0 + 51.0) / 51.0        # [SCH per RF] disputed vs old firmware, telemetry only
HV_OVERSAMPLE = 4
HV_GAIN_TRIM = 1.0                       # [BENCH] multimeter calibration
HV_OFFSET_TRIM_V = 0.0                   # [BENCH]
# /* NEW: one multiply a pass instead of four */
HV_VOLTS_PER_COUNT = ADC_VREF / ADC_FULL_SCALE * HV_DIVIDER * HV_GAIN_TRIM
# /* END ========================== */
BATT_GAIN_TRIM = 1.0                     # [BENCH]

# ---------------------------------------------------------------------------
# Battery (4S pack)
# ---------------------------------------------------------------------------
BATT_SAMPLE_MS = 500          # [Henry] battery_ok: battery read every 500 ms (charge element 1)
# /* CHANGED: were 14.7 / 14.3 V, lowered 2026-12-13 */
BATT_ON_MIN_V = 14.4          # [Henry] charging allowed above this (3.6 V/cell)...
BATT_OFF_MIN_V = 14.0         # [Henry] ...and down to this (3.5 V/cell, hysteresis)
# /* END ========================== */
BATT_MAX_V = 17.0             # [RC26]
BATT_DEBOUNCE_SAMPLES = 3     # [NEW] consecutive samples before the state flips

# ---------------------------------------------------------------------------
# Power stage interlock (CHARGE / ~DISCHARGE)
# ---------------------------------------------------------------------------
CHG_DISCHARGE_DEADTIME_MS = 50   # [NEW] dead time in both directions

# ---------------------------------------------------------------------------
# Charge state machine (Henry's charge chart; docs/reviews/CHARGE-STATE-MACHINE-REVIEW.md)
# Every charge decision is made on timers and the DONE pin, never on the HV reading (review note N-0).
# "time since last chg" = time since CHARGE last went high (the start of the current charge cycle).
# ---------------------------------------------------------------------------
BATT_SETTLE_MS = 2000            # [RC26] "New Charge from Bat: Wait for 2s"
NEW_CHARGE_WAIT_MS = 50          # [RC26] "New Charge: Wait for 50ms" (CHARGE held low)
CHARGE_SPACING_MS = 500          # [Henry] GUARD "time since last chg >= 500ms" before every new cycle
CHARGE_START_CHECK_MS = 50       # [RC26] "Charge Toggle Wait: wait for 50ms", then check the DONE edge latch
# /* NEW: no power-stage wait reaches this state, so 1 s is a stuck flag */
CHARGE_GRANT_TIMEOUT_MS = 1000   # [Henry] "charge_on == 0 && time in state >= 1000ms": Charge not granted fault
# /* END ========================== */
CHARGE_TIMEOUT_MS = 4500         # [Henry] GUARD "time since last chg >= 4500ms": done still 1 = too slow
TOPOFF_PERIOD_MS = 5000          # [Henry] GUARD "time since last chg >= 5000ms": toggle CHARGE to top off
# /* CHANGED: CHARGE_TOGGLE_LOW_MS (50 ms) removed, Charge Toggle is one pass as in the old firmware */
# /* END ========================== */
SAFE_CHARGE = 0                 # [Henry] safe_chg branch: 1 = charge to ~50 V once, then Disabled (bench)
SAFE_CHARGE_MS = 236             # [Henry] GUARD "time since last chg >= 236ms" (~50 V)
SAFE_CHARGE_WAIT_MS = 5000       # [Henry] "Charged to ~50V: wait 5s"
OVERVOLT_V = 225.0               # [Henry] X-1: ANY STATE HV >= 225 V -> Disabled (10 V above Steven's 214.9 V)
OVERVOLT_SAMPLES = 3             # [Henry] X-1 trips after this many readings in a row at or above OVERVOLT_V

# ---------------------------------------------------------------------------
# Kick
# ---------------------------------------------------------------------------
KICK_MIN_US = 100                # [Henry] kick GUARD "PW >= 100 us"
KICK_MAX_US = 5000               # [Henry] kick GUARD "PW <= 5000 us"
KICK_MIN_HV = 100.0              # [Henry] Wait for Kick: "HV >= 100V && kick_assigned" (Kick sheet, the damp's kick too)
KICK_ARM_TIMEOUT_MS = 2000       # [RC26] AUTOKICK_EXPIRE_THRESH_MS: an armed kick with no ball expires after this
                                 #        (Henry: "definitely include the 2s timeout, it's dangerous otherwise")
KICK_MIN_INTERVAL_MS = 500       # [Henry] "last kick >= 500ms": two pulses closer than this combine into one
                                 #         oversized kick. Starting guess, tune on the field (mode KCK-2)
# /* NEW: Kick sheet's EVERY PASS box, "PW/1000 + 25" */
KICK_HV_SETTLE_MS = 25           # [Henry] EV_KICK_FIRED's HV after is read this long after the pulse ends.
                                 #         Keep well under NEW_CHARGE_WAIT_MS, or the charger's refill shows
# /* END ========================== */
KICK_TAIL_LOW_US = 1             # low time appended after a single pulse
BEAM_ACTIVE_LOW = True           # [RC26] pin level 0 = beam broken = "Breakbeam == ON" (confirm on the bench)

# ---------------------------------------------------------------------------
# Damping
# ---------------------------------------------------------------------------
# /* CHANGED: was DAMP_START_V, same pattern as KICK_MIN_HV */
DAMP_MIN_HV = 180.0              # [Henry] damp "HV >= 180" before Charge Hold (mode element 14)
# /* END ========================== */
DAMP_INITIAL_KICK_US = 800       # [RC26] Initial Kick pulse width (mode note DMP-2)
# /* CHANGED: was DAMP_SETTLE_US = 4000, now scales with the Initial Kick PW */
DAMP_SETTLE_PW_MULTIPLE = 5      # [RC26] Wait for Settle: "5 x PW" after the Initial Kick ends (800 us -> 4 ms).
                                 #        Placeholder for coarse tuning
# /* END ========================== */
DAMP_HOLD_MS_DEFAULT = 3000      # [RC26] damp timeout when the DAMP command doesn't give one
DAMP_HOLD_MS_MAX = 5000          # largest timeout a DAMP command may ask for
# /* CHANGED: DAMP_MAX_TOTAL_MS (6 s max hold) removed, Wait ends on HV <= DAMP_MIN_HOLD_HV instead */
# /* END ========================== */
# /* CHANGED: was DAMP_LOW_HV_STOP_WAIT_MS, now every kick in a damp waits it (Coil Off Wait) */
DAMP_COIL_OFF_WAIT_MS = 50       # [Henry] Coil Off Wait: "time since last pulse >= 50 ms" for the solenoid
                                 #         current to die down before the fire. Tune on the bench
                                 #         The ball isn't held during it: may cut to 0 or remove
# /* END ========================== */
# /* NEW ========================== */
DAMP_MIN_HOLD_HV = 30.0          # [BENCH] Wait: "HV <= 30 V" ends the damp, the hold doesn't work below it
DAMP_BEAM_BLANK_MS = 100         # [BENCH] Wait: "kick_timer >= 100 ms" before Stop PWM, plunger bounce
# /* END ========================== */
DAMP_FREQ_DEFAULT = 30000        # [RC26]
DAMP_FREQ_MIN = 1000
DAMP_FREQ_MAX = 40000            # [RC26] ">37 kHz is pushing it"
DAMP_DUTY_DEFAULT = 12.0         # [RC26] percent
DAMP_DUTY_MIN = 0.5              # percent
DAMP_DUTY_MAX = 95.0             # [RC26]
DAMP_MAX_ON_US = 200             # [NEW] per-period on-time cap
DAMP_ADJUST_PERIOD_MS = 25       # [RC26] Wait: "hv_adjust_timer >= DAMP_ADJUST_PERIOD_MS"
DAMP_SEGMENT_MS = DAMP_ADJUST_PERIOD_MS   # PIO segment length: a new duty lands on the next segment
DAMP_MIN_V = 60.0                # [RC26] lower clamp on HV inside the duty formula (not a stop, see DAMP_MIN_HOLD_HV)
# HV compensation: 0 = off, 1 = hold force (D0 * V_start / V), 2 = RoboCup 2026 formula (agreed, DMP-3:
# kept exactly as RoboCup ran it, whole-% rounding included; validate the real duty / power on the bench)
DAMP_COMP_MODE = 2
DAMP_COMP_MAX_GAIN = 2.0         # [NEW] hold-force gain cap
DAMP_LEGACY_NOMINAL_V = 210.0    # [RC26] mode 2 only
DAMP_LEGACY_EXP = 0.1            # [RC26] mode 2 only
DAMP_CATCH_MS = 0                # [RC26] 120 ms catch boost, unused there -> off
DAMP_CATCH_BOOST = 2.0           # [RC26] percent
# Power limit: predicted bank power P = (D*V)^2 / R_eff. Duty is clamped so P stays under the limit.
DAMP_R_EFF_OHM = 1.72            # [BENCH] fitted to the kick-drop table; re-fit after the 1 cm solenoid move
DAMP_MAX_HOLD_POWER_W = 500.0    # [BENCH] placeholder - set from the bench hold-power sweep

# ---------------------------------------------------------------------------
# CAN (MCP2515, 8 MHz crystal, 250 kbps shared robot bus)
# ---------------------------------------------------------------------------
CAN_ID_MODE = 0x2A0              # robot -> board  [mode]
CAN_ID_KICK = 0x2A1              # robot -> board  [trigger, width u16, arm_ms u16]
CAN_ID_DAMP = 0x2A2              # robot -> board  [freq u16, duty_0.01% u16, hold_ms u16, init_kick_us u16]
# /* CHANGED: was CAN_ID_SHELL_CHECK */
CAN_ID_SHELL_MONITOR = 0x2A3     # robot -> board  [1 = monitor the shell, 0 = ignore it]
# /* END ========================== */
CAN_ID_HEARTBEAT = 0x2A4         # robot -> board  [seq]
CAN_ID_STATUS = 0x2A8            # board -> robot  periodic status
CAN_ID_EVENT = 0x2A9             # board -> robot  events
CAN_ID_LEGACY = 0x2AA            # old [mode, value u16, duty] frame
CAN_ID_SELFTEST = 0x2AF          # loopback self-test only, never on the bus
LEGACY_PROTOCOL_ENABLED = True
CAN_HW_FILTER = True             # MCP2515 accepts only 0x2A0-0x2AF
CAN_FILTER_MASK = 0x7F0
CAN_FILTER_ID = 0x2A0
CAN_RX_MAX_PER_LOOP = 8
CAN_TX_ENABLED = True
CAN_LOOPBACK_SELFTEST = True
STATUS_PERIOD_MS = 50            # 20 Hz status to the Pi
STATUS_MIN_GAP_MS = 5            # extra status frames on changes, rate limited
# /* NEW ========================== */
# Code-only switch, not on the charts: team still deciding on reject events
# /* END ========================== */
CAN_SEND_REJECT_EVENTS = True    # [T-2, pending team] send a CMD_REJECTED event for a bad / unusable command
# /* NEW ========================== */
# the same reject (CAN id and reason) is sent at most once in this time
REJECT_EVENT_GAP_MS = 1000
# /* END ========================== */

# /* CHANGED: any valid frame counted; HEARTBEAT_LATE_MS (1 s STATUS warning) removed */
# Heartbeat (sensors page). The Pi sends one every 200 ms (5 Hz). Any recognised frame from the Pi counts
# (supervisor's CAN Receive). The board only acts on commands once a frame has arrived, and treats the link as
# lost after HEARTBEAT_TIMEOUT_MS without one (~25 missed frames). STATUS FL_HEARTBEAT_OK uses the same 5 s.
HEARTBEAT_TIMEOUT_MS = 5000      # [Henry]
# /* END ========================== */

# ---------------------------------------------------------------------------
# Shell reed switch: 100k pull-up on the board (R50), 100k across the reed
#   shell on (reed closed) 0 V, shell off (reed open) 1.65 V, reed disconnected 3.3 V
# ---------------------------------------------------------------------------
# /* CHANGED: was SHELL_CHECK_ENABLED */
SHELL_MONITOR_ON_AT_BOOT = True  # False = ignore the shell. The Pi can change it while running (0x2A3)
# /* END ========================== */
SHELL_ZERO_MAX_V = 0.3           # [BENCH] the average must get below this to count as properly zero
SHELL_ON_MAX_V = 1.2             # [BENCH] average above this = shell off (reed open ~73% of the time)
SHELL_DISCONNECTED_MIN_V = 2.5   # [BENCH] above this the reed is not plugged in
SHELL_SAMPLE_MS = 10             # the shell moves slowly, so don't read it every pass
SHELL_FILTER_MS = 500            # [BENCH] filter sensitivity: higher ignores more bouncing, lower reacts faster
SHELL_ON_WAIT_MS = 3000          # properly zero this long before the board may charge

# ---------------------------------------------------------------------------
# Watchdog
# ---------------------------------------------------------------------------
WATCHDOG_MS = 1000               # 0 disables
WATCHDOG_START_DELAY_MS = 3000   # window to stop main.py from Thonny before it starts
HV_STALE_MS = 50                 # loop is unhealthy if the HV reading is older than this

# /* NEW ========================== */
# ---------------------------------------------------------------------------
# Fault blink: the fault code on CAN_LED_PIN until a power cycle.
# Crashed (main.py): dark pause. Charger Disabled (loop.py), board still running: lit pause.
# ---------------------------------------------------------------------------
FAULT_BLINK_LONG_MS = 1500       # [Henry] one long blink per ten; 2 s felt too long on the board
FAULT_BLINK_SHORT_MS = 200       # [Henry] one short blink per unit
FAULT_BLINK_GAP_MS = 400         # dark between blinks
FAULT_BLINK_TENS_GAP_MS = 1500   # dark between the tens and the units
FAULT_BLINK_PAUSE_MS = 4000      # [Henry] before the code repeats: dark = crashed, lit = Disabled
FAULT_BLINK_LEAD_IN_MS = 1000    # dark before the first blink, so a lit pause can't swallow it
FAULT_BLINK_STEP_MS = 20         # the crash loop's step: LED edges this sharp, watchdog fed this often
# /* END ========================== */

# ---------------------------------------------------------------------------
# Garbage collection
# ---------------------------------------------------------------------------
# /* NEW: MicroPython pauses ~19 ms to collect, so never during a hold */
GC_QUIET_PERIOD_MS = 250         # collect this often while no kick or damp is under way
# /* END ========================== */

# ---------------------------------------------------------------------------
# USB console / telemetry
# ---------------------------------------------------------------------------
USB_CONSOLE_ENABLED = True
USB_CAN_INJECT_ENABLED = True    # "can <id> <bytes>" goes through the CAN decoder
USB_TELEMETRY_PERIOD_MS = 100    # 0 = off
USB_LINE_MAX = 120
USB_CHARS_PER_LOOP = 64          # a long paste must not hold up the main loop
DRY_FIRE_MAX_V = 5.0             # bench dry fire only allowed with the bank below this
DRY_FIRE_MARGIN_MS = 20          # a dry fire counts as running this long after its pulse
